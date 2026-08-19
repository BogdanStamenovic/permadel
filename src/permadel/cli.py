"""Command-line interface for permadel.

Keeps stdout clean; all progress, warnings, and results go to stderr.
Exit codes: 0 success, 1 one or more targets failed, 2 usage error / user
aborted.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from typing import NoReturn

from . import __version__
from .wipe import (
    DEFAULT_PASSES,
    PermadelError,
    is_protected,
    overwrite_file,
    overwrite_tree,
    shred_path,
)


class _UsageError(Exception):
    pass


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)


def _build_parser() -> argparse.ArgumentParser:
    parser = _ArgumentParser(
        prog="permadel",
        description="Permanently delete files and folders by overwriting them on disk before unlinking.",
    )
    parser.add_argument("paths", metavar="PATH", nargs="+", help="file(s) or folder(s) to destroy")
    parser.add_argument(
        "-n",
        "--passes",
        type=int,
        default=DEFAULT_PASSES,
        metavar="N",
        help=f"number of overwrite passes (default: {DEFAULT_PASSES})",
    )
    parser.add_argument(
        "-r", "--recursive", action="store_true", help="allow deleting directories recursively"
    )
    parser.add_argument(
        "-f",
        "--force",
        action="store_true",
        help="ignore missing paths and skip the confirmation prompt",
    )
    parser.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report what would be destroyed without touching anything",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="print detailed progress")
    parser.add_argument("-q", "--quiet", action="store_true", help="suppress all non-error output")
    parser.add_argument(
        "--zero",
        action="store_true",
        help="make the final overwrite pass all zero bytes instead of random",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="overwrite contents in place but do not unlink the file/folder",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="after deletion, confirm the path no longer exists and report it",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _target_size(path: str, recursive: bool) -> int:
    """Best-effort byte count for a target, for reporting purposes only."""
    if os.path.islink(path):
        return 0
    if os.path.isdir(path):
        if not recursive:
            return 0
        total = 0
        for root, _dirs, files in os.walk(path, followlinks=False):
            for name in files:
                fp = os.path.join(root, name)
                if os.path.islink(fp):
                    continue
                try:
                    total += os.lstat(fp).st_size
                except OSError:
                    pass
        return total
    try:
        return os.lstat(path).st_size
    except OSError:
        return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except _UsageError as exc:
        print(f"permadel: error: {exc}", file=sys.stderr)
        return 2

    if args.passes < 1:
        print("permadel: error: --passes must be >= 1", file=sys.stderr)
        return 2

    def log(message: str) -> None:
        if not args.quiet:
            print(message, file=sys.stderr)

    def vlog(message: str) -> None:
        if args.verbose and not args.quiet:
            print(message, file=sys.stderr)

    targets: list[str] = []
    seen: set[str] = set()
    had_errors = False

    for raw in args.paths:
        if raw in seen:
            continue
        seen.add(raw)

        exists = os.path.exists(raw) or os.path.islink(raw)
        if not exists:
            if args.force:
                vlog(f"skip (missing): {raw}")
            else:
                log(f"permadel: error: not found: {raw}")
                had_errors = True
            continue

        reason = is_protected(raw)
        if reason is not None:
            log(f"permadel: refusing protected path: {raw} ({reason})")
            had_errors = True
            continue

        if os.path.isdir(raw) and not os.path.islink(raw) and not args.recursive:
            log(f"permadel: error: {raw} is a directory (use -r/--recursive)")
            had_errors = True
            continue

        targets.append(raw)

    if not targets:
        # Nothing left to do. With --force, missing paths are skipped rather than
        # treated as failures, so an empty target list is a success (cf. `rm -f`).
        return 1 if had_errors else 0

    total_bytes = sum(_target_size(t, args.recursive) for t in targets)

    action = "overwrite in place" if args.keep else "permanently delete"
    log(f"About to {action} {len(targets)} target(s), ~{total_bytes} byte(s):")
    for t in targets:
        log(f"  {t}")

    if args.dry_run:
        log("(dry run: nothing was touched)")
        return 1 if had_errors else 0

    if not args.yes and not args.force:
        if not sys.stdin.isatty():
            log("permadel: error: refusing to proceed without --yes (stdin is not a TTY)")
            return 2
        log("Type 'yes' to confirm: ")
        try:
            reply = input()
        except EOFError:
            reply = ""
        if reply.strip().lower() != "yes":
            log("Aborted.")
            return 2

    passes = args.passes

    def progress(pass_index: int, done: int, total: int) -> None:
        if args.verbose and not args.quiet and total:
            pct = int(done * 100 / total)
            print(f"  pass {pass_index + 1}/{passes}: {pct}%", end="\r", file=sys.stderr)

    def warn(message: str) -> None:
        log(f"permadel: warning: {message}")

    failures = 0
    for t in targets:
        try:
            if args.keep:
                if os.path.islink(t):
                    vlog(f"skip (symlink, nothing to overwrite): {t}")
                    continue
                if os.path.isdir(t):
                    n = overwrite_tree(t, passes, zero_last=args.zero, progress=progress, warn=warn)
                else:
                    n = overwrite_file(t, passes, zero_last=args.zero, progress=progress, warn=warn)
                vlog(f"overwrote {t} ({n} bytes)")
            else:
                n = shred_path(
                    t,
                    passes,
                    recursive=args.recursive,
                    zero_last=args.zero,
                    progress=progress,
                    warn=warn,
                )
                vlog(f"destroyed {t} ({n} bytes)")

                if args.verify:
                    if os.path.exists(t) or os.path.islink(t):
                        log(f"permadel: verify FAILED: {t} still exists")
                        failures += 1
                        continue
                    vlog(f"verify OK: {t} no longer exists")
        except PermadelError as exc:
            log(f"permadel: error: {t}: {exc}")
            failures += 1
        except OSError as exc:
            log(f"permadel: error: {t}: {exc}")
            failures += 1

    if args.verbose and not args.quiet:
        print(file=sys.stderr)

    if failures or had_errors:
        return 1
    return 0
