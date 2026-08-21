from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from permadel.wipe import (
    PermadelError,
    is_protected,
    overwrite_file,
    overwrite_tree,
    shred_file,
    shred_path,
    shred_tree,
)

MARKER = b"TOP-SECRET-MARKER-BYTES-0123456789"


def test_overwrite_file_destroys_content(tmp_path: Path) -> None:
    target = tmp_path / "secret.txt"
    target.write_bytes(MARKER * 100)

    overwrite_file(target, passes=1)

    data = target.read_bytes()
    assert MARKER not in data
    assert len(data) == len(MARKER) * 100
    # file must still exist -- overwrite_file never unlinks
    assert target.exists()


def test_overwrite_file_zero_last_pass_writes_zeros(tmp_path: Path) -> None:
    target = tmp_path / "secret.txt"
    target.write_bytes(MARKER * 10)

    overwrite_file(target, passes=2, zero_last=True)

    data = target.read_bytes()
    assert data == b"\x00" * len(MARKER) * 10


def test_overwrite_file_multi_pass_count(tmp_path: Path) -> None:
    target = tmp_path / "secret.txt"
    target.write_bytes(b"x" * 4096)

    seen_passes: set[int] = set()

    def progress(pass_index: int, done: int, total: int) -> None:
        seen_passes.add(pass_index)

    overwrite_file(target, passes=5, progress=progress)

    assert seen_passes == {0, 1, 2, 3, 4}


def test_overwrite_file_zero_length(tmp_path: Path) -> None:
    target = tmp_path / "empty.txt"
    target.write_bytes(b"")

    wiped = overwrite_file(target, passes=3)

    assert wiped == 0
    assert target.exists()
    assert target.read_bytes() == b""


def test_overwrite_file_refuses_directory(tmp_path: Path) -> None:
    with pytest.raises(PermadelError):
        overwrite_file(tmp_path)


def test_overwrite_file_refuses_symlink(tmp_path: Path) -> None:
    real = tmp_path / "real.txt"
    real.write_bytes(b"hello")
    link = tmp_path / "link.txt"
    link.symlink_to(real)

    with pytest.raises(PermadelError):
        overwrite_file(link)

    assert real.read_bytes() == b"hello"


def test_overwrite_file_hardlink_warns(tmp_path: Path) -> None:
    a = tmp_path / "a.txt"
    a.write_bytes(b"data" * 10)
    b = tmp_path / "b.txt"
    os.link(a, b)

    warnings: list[str] = []
    overwrite_file(a, passes=1, warn=warnings.append)

    assert warnings
    assert "hard link" in warnings[0]


def test_overwrite_file_readonly_is_wiped_and_restored(tmp_path: Path) -> None:
    target = tmp_path / "ro.txt"
    target.write_bytes(MARKER)
    target.chmod(0o444)

    try:
        overwrite_file(target, passes=1)
        mode = stat.S_IMODE(target.stat().st_mode)
        assert mode == 0o444
        assert MARKER not in target.read_bytes()
    finally:
        target.chmod(0o644)


def test_shred_file_removes_file(tmp_path: Path) -> None:
    target = tmp_path / "gone.txt"
    target.write_bytes(MARKER)

    wiped = shred_file(target, passes=2)

    assert wiped == len(MARKER)
    assert not target.exists()
    assert not os.path.lexists(target)


def test_shred_file_zero_length(tmp_path: Path) -> None:
    target = tmp_path / "empty.txt"
    target.write_bytes(b"")

    wiped = shred_file(target, passes=2)

    assert wiped == 0
    assert not target.exists()


def test_shred_file_readonly(tmp_path: Path) -> None:
    target = tmp_path / "ro.txt"
    target.write_bytes(MARKER)
    target.chmod(0o444)

    shred_file(target, passes=1)

    assert not target.exists()


def test_shred_symlink_unlinks_link_target_survives(tmp_path: Path) -> None:
    real = tmp_path / "real.txt"
    real.write_bytes(b"keep me safe")
    link = tmp_path / "link.txt"
    link.symlink_to(real)

    shred_path(link)

    assert not os.path.lexists(link)
    assert real.exists()
    assert real.read_bytes() == b"keep me safe"


def test_shred_path_directory_without_recursive_refused(tmp_path: Path) -> None:
    d = tmp_path / "adir"
    d.mkdir()
    (d / "f.txt").write_bytes(b"x")

    with pytest.raises(PermadelError):
        shred_path(d, recursive=False)

    assert d.exists()


def test_shred_tree_removes_everything(tmp_path: Path) -> None:
    d = tmp_path / "adir"
    d.mkdir()
    (d / "f1.txt").write_bytes(MARKER)
    sub = d / "sub"
    sub.mkdir()
    (sub / "f2.txt").write_bytes(MARKER * 2)

    wiped = shred_tree(d, passes=1)

    assert wiped == len(MARKER) + len(MARKER) * 2
    assert not d.exists()


def test_shred_tree_symlink_inside_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"do not touch")
    d = tmp_path / "adir"
    d.mkdir()
    (d / "link.txt").symlink_to(outside)

    shred_path(d, recursive=True)

    assert not d.exists()
    assert outside.exists()
    assert outside.read_bytes() == b"do not touch"


def test_shred_path_not_found(tmp_path: Path) -> None:
    with pytest.raises(PermadelError):
        shred_path(tmp_path / "nope.txt")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs on this platform")
def test_shred_path_refuses_fifo(tmp_path: Path) -> None:
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)

    with pytest.raises(PermadelError):
        shred_path(fifo)

    assert fifo.exists()


def test_overwrite_tree_does_not_unlink(tmp_path: Path) -> None:
    d = tmp_path / "adir"
    d.mkdir()
    f = d / "f.txt"
    f.write_bytes(MARKER)

    wiped = overwrite_tree(d, passes=1)

    assert wiped == len(MARKER)
    assert d.exists()
    assert f.exists()
    assert MARKER not in f.read_bytes()


def test_is_protected_root() -> None:
    assert is_protected("/") is not None


def test_is_protected_home() -> None:
    assert is_protected(os.path.expanduser("~")) is not None


def test_is_protected_tmp_path_is_none(tmp_path: Path) -> None:
    d = tmp_path / "safe"
    d.mkdir()
    assert is_protected(d) is None


def test_shred_path_refuses_protected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Simulate a protected target without ever touching a real protected path.
    import permadel.wipe as wipe_mod

    monkeypatch.setattr(wipe_mod, "is_protected", lambda path: "pretend protected")
    target = tmp_path / "f.txt"
    target.write_bytes(b"x")

    with pytest.raises(PermadelError):
        shred_path(target)

    assert target.exists()
