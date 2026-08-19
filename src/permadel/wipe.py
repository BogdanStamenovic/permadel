"""Core secure-delete primitives for permadel.

This module is pure library code: it never prints anything. Callers (such as
the CLI in :mod:`permadel.cli`) pass in optional ``progress``/``warn``
callbacks if they want to observe what is happening.

Nothing in here follows symlinks. A symlink is always treated as "just the
link" -- it gets unlinked, never dereferenced, and its target is never
touched.
"""

from __future__ import annotations

import contextlib
import os
import stat
import string
from collections.abc import Callable, Iterator

DEFAULT_PASSES = 3
_CHUNK_SIZE = 1 << 20  # 1 MiB
_RENAME_ROUNDS = 8
_NAME_ALPHABET = string.ascii_letters + string.digits

# (pass_index, bytes_done, total_bytes) -> None
ProgressCallback = Callable[[int, int, int], None]
# (message) -> None
WarnCallback = Callable[[str], None]


class PermadelError(Exception):
    """Raised for expected, handled failure conditions.

    Examples: path not found, path is protected, path can't be opened, path
    is a kind of file permadel refuses to touch. Anything unexpected (a
    genuine OS-level I/O failure mid-write, for instance) is left to
    propagate as a plain ``OSError`` instead of being masked by this class.
    """


def is_protected(path: str | os.PathLike[str]) -> str | None:
    """Return a human-readable reason if ``path`` is a catastrophic target.

    Catches filesystem roots ("/", a Windows drive root like "C:\\\\"), the
    user's home directory itself, and currently-mounted mount points.
    Returns ``None`` if the path looks safe to operate on.
    """
    resolved = os.path.realpath(os.fspath(path))

    if os.path.dirname(resolved) == resolved:
        return f"'{resolved}' is a filesystem root"

    if os.name == "nt":
        drive, tail = os.path.splitdrive(resolved)
        if drive and tail in ("\\", "/", ""):
            return f"'{resolved}' is a drive root"

    home = os.path.realpath(os.path.expanduser("~"))
    if resolved == home:
        return f"'{resolved}' is the user's home directory"

    try:
        if os.path.ismount(resolved):
            return f"'{resolved}' is a mount point"
    except OSError:
        pass

    return None


def _is_special(path: str) -> bool:
    """True for fifos, sockets, and device files (never regular data)."""
    st = os.lstat(path)
    return (
        stat.S_ISFIFO(st.st_mode)
        or stat.S_ISSOCK(st.st_mode)
        or stat.S_ISBLK(st.st_mode)
        or stat.S_ISCHR(st.st_mode)
    )


@contextlib.contextmanager
def _ensure_writable(path: str) -> Iterator[None]:
    """Temporarily add the owner-write bit if it's missing, then restore it."""
    try:
        original_mode = stat.S_IMODE(os.lstat(path).st_mode)
    except OSError:
        yield
        return

    needs_chmod = not (original_mode & stat.S_IWUSR)
    if needs_chmod:
        try:
            os.chmod(path, original_mode | stat.S_IWUSR)
        except OSError:
            needs_chmod = False

    try:
        yield
    finally:
        if needs_chmod:
            with contextlib.suppress(OSError):
                os.chmod(path, original_mode)


def _fsync_dir(directory: str) -> None:
    """Best-effort fsync of a directory fd so entry changes hit the device.

    Directory fsync isn't supported everywhere (notably Windows), so this
    never raises.
    """
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)


def _random_name(length: int) -> str:
    length = max(length, 1)
    raw = os.urandom(length)
    return "".join(_NAME_ALPHABET[b % len(_NAME_ALPHABET)] for b in raw)


def _rename_through_random_names(path: str, rounds: int = _RENAME_ROUNDS) -> str:
    """Rename ``path`` through several random same-length names in place.

    Scrubs the original filename from the parent directory entry before the
    final unlink/rmdir. Returns the final path.
    """
    directory = os.path.dirname(path) or "."
    current = path
    name_length = len(os.path.basename(path))
    for _ in range(rounds):
        candidate = os.path.join(directory, _random_name(name_length))
        if os.path.lexists(candidate):
            continue
        os.rename(current, candidate)
        current = candidate
    return current


def overwrite_file(
    path: str | os.PathLike[str],
    passes: int = DEFAULT_PASSES,
    *,
    zero_last: bool = False,
    chunk_size: int = _CHUNK_SIZE,
    progress: ProgressCallback | None = None,
    warn: WarnCallback | None = None,
) -> int:
    """Overwrite a regular file's contents in place, fsync-ing after every pass.

    Does not truncate or unlink -- see :func:`shred_file` for that. Returns
    the number of bytes wiped (the file's size).
    """
    fspath = os.fspath(path)
    if passes < 1:
        raise PermadelError("passes must be >= 1")

    if os.path.islink(fspath):
        raise PermadelError(f"refusing to overwrite a symlink: {fspath}")

    try:
        st = os.lstat(fspath)
    except FileNotFoundError as exc:
        raise PermadelError(f"not found: {fspath}") from exc
    except OSError as exc:
        raise PermadelError(f"cannot stat {fspath}: {exc}") from exc

    if stat.S_ISDIR(st.st_mode):
        raise PermadelError(f"{fspath} is a directory; use shred_tree/overwrite_tree")
    if not stat.S_ISREG(st.st_mode):
        raise PermadelError(f"refusing to overwrite special file: {fspath}")

    if st.st_nlink > 1 and warn is not None:
        warn(f"{fspath} has {st.st_nlink} hard links; overwriting affects all of them")

    size = st.st_size

    with _ensure_writable(fspath):
        try:
            f = open(fspath, "r+b")  # noqa: SIM115 - custom error message on failure, see below
        except OSError as exc:
            raise PermadelError(f"cannot open {fspath}: {exc}") from exc
        try:
            for pass_index in range(passes):
                zero_pass = zero_last and pass_index == passes - 1
                f.seek(0)
                remaining = size
                while remaining > 0:
                    block = min(chunk_size, remaining)
                    data = bytes(block) if zero_pass else os.urandom(block)
                    f.write(data)
                    remaining -= block
                    if progress is not None:
                        progress(pass_index, size - remaining, size)
                f.flush()
                os.fsync(f.fileno())
        finally:
            f.close()

    return size


def overwrite_tree(
    path: str | os.PathLike[str],
    passes: int = DEFAULT_PASSES,
    *,
    zero_last: bool = False,
    progress: ProgressCallback | None = None,
    warn: WarnCallback | None = None,
) -> int:
    """Recursively overwrite file contents under ``path`` without removing anything.

    Symlinks are skipped entirely (never followed, never unlinked). Used for
    ``--keep``. Returns the total number of bytes wiped.
    """
    fspath = os.fspath(path)

    if os.path.islink(fspath):
        return 0

    if os.path.isdir(fspath):
        total = 0
        for name in sorted(os.listdir(fspath)):
            total += overwrite_tree(
                os.path.join(fspath, name), passes, zero_last=zero_last, progress=progress, warn=warn
            )
        return total

    if _is_special(fspath):
        raise PermadelError(f"refusing to overwrite special file: {fspath}")

    return overwrite_file(fspath, passes, zero_last=zero_last, progress=progress, warn=warn)


def shred_file(
    path: str | os.PathLike[str],
    passes: int = DEFAULT_PASSES,
    *,
    zero_last: bool = False,
    progress: ProgressCallback | None = None,
    warn: WarnCallback | None = None,
) -> int:
    """Overwrite, truncate, rename-scrub, and unlink a single file.

    If ``path`` is a symlink, only the link itself is unlinked -- its target
    is never touched. Returns the number of bytes wiped (0 for symlinks and
    zero-length files).
    """
    fspath = os.fspath(path)
    directory = os.path.dirname(os.path.abspath(fspath)) or "."

    if os.path.islink(fspath):
        os.unlink(fspath)
        _fsync_dir(directory)
        return 0

    size = overwrite_file(fspath, passes, zero_last=zero_last, progress=progress, warn=warn)

    with _ensure_writable(fspath):
        with open(fspath, "r+b") as f:
            f.truncate(0)
            f.flush()
            os.fsync(f.fileno())

        final_path = _rename_through_random_names(fspath)

    os.unlink(final_path)
    _fsync_dir(directory)
    return size


def shred_tree(
    path: str | os.PathLike[str],
    passes: int = DEFAULT_PASSES,
    *,
    zero_last: bool = False,
    progress: ProgressCallback | None = None,
    warn: WarnCallback | None = None,
) -> int:
    """Recursively shred every file bottom-up, then remove the emptied directories.

    If ``path`` itself is a symlink, only the link is unlinked. Directories
    are also renamed to a random name before ``rmdir`` to scrub their name
    from their parent's directory entry. Returns the total bytes wiped.
    """
    fspath = os.fspath(path)

    if os.path.islink(fspath):
        directory = os.path.dirname(os.path.abspath(fspath)) or "."
        os.unlink(fspath)
        _fsync_dir(directory)
        return 0

    if not os.path.isdir(fspath):
        raise PermadelError(f"not a directory: {fspath}")

    total = 0
    for name in sorted(os.listdir(fspath)):
        child = os.path.join(fspath, name)
        if os.path.islink(child):
            os.unlink(child)
        elif os.path.isdir(child):
            total += shred_tree(child, passes, zero_last=zero_last, progress=progress, warn=warn)
        else:
            total += shred_file(child, passes, zero_last=zero_last, progress=progress, warn=warn)

    parent = os.path.dirname(os.path.abspath(fspath)) or "."
    final_path = _rename_through_random_names(fspath)
    os.rmdir(final_path)
    _fsync_dir(parent)
    return total


def shred_path(
    path: str | os.PathLike[str],
    passes: int = DEFAULT_PASSES,
    *,
    recursive: bool = False,
    zero_last: bool = False,
    progress: ProgressCallback | None = None,
    warn: WarnCallback | None = None,
) -> int:
    """Dispatch to :func:`shred_file` or :func:`shred_tree` as appropriate.

    Refuses protected paths (see :func:`is_protected`), refuses directories
    unless ``recursive=True``, and refuses special files (fifo/device/socket).
    """
    fspath = os.fspath(path)

    reason = is_protected(fspath)
    if reason is not None:
        raise PermadelError(f"refusing to delete protected path: {reason}")

    if os.path.islink(fspath):
        return shred_file(fspath, passes, zero_last=zero_last, progress=progress, warn=warn)

    if not os.path.exists(fspath):
        raise PermadelError(f"not found: {fspath}")

    if os.path.isdir(fspath):
        if not recursive:
            raise PermadelError(f"{fspath} is a directory (pass recursive=True / -r)")
        return shred_tree(fspath, passes, zero_last=zero_last, progress=progress, warn=warn)

    if _is_special(fspath):
        raise PermadelError(f"refusing to delete special file: {fspath}")

    return shred_file(fspath, passes, zero_last=zero_last, progress=progress, warn=warn)
