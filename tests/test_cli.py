from __future__ import annotations

import io
import os
from pathlib import Path

import pytest

from permadel.cli import main

MARKER = b"TOP-SECRET-MARKER-BYTES-0123456789"


class _FakeTTYStdin:
    """A stand-in for sys.stdin that claims to be a TTY and feeds fixed input."""

    def __init__(self, text: str) -> None:
        self._buf = io.StringIO(text)

    def isatty(self) -> bool:
        return True

    def readline(self, *args: object, **kwargs: object) -> str:
        return self._buf.readline()


class _FakeNonTTYStdin:
    def isatty(self) -> bool:
        return False


def test_dry_run_leaves_files_on_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "f.txt"
    target.write_bytes(MARKER)
    monkeypatch.setattr("sys.stdin", _FakeNonTTYStdin())

    rc = main(["--dry-run", str(target)])

    assert rc == 0
    assert target.exists()
    assert target.read_bytes() == MARKER


def test_yes_flag_deletes_without_prompt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "f.txt"
    target.write_bytes(MARKER)
    monkeypatch.setattr("sys.stdin", _FakeNonTTYStdin())

    rc = main(["--yes", str(target)])

    assert rc == 0
    assert not target.exists()


def test_no_confirmation_non_tty_aborts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "f.txt"
    target.write_bytes(MARKER)
    monkeypatch.setattr("sys.stdin", _FakeNonTTYStdin())

    rc = main([str(target)])

    assert rc == 2
    assert target.exists()


def test_confirmation_prompt_aborts_on_no(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "f.txt"
    target.write_bytes(MARKER)
    monkeypatch.setattr("sys.stdin", _FakeTTYStdin("no\n"))

    rc = main([str(target)])

    assert rc == 2
    assert target.exists()


def test_confirmation_prompt_proceeds_on_yes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "f.txt"
    target.write_bytes(MARKER)
    monkeypatch.setattr("sys.stdin", _FakeTTYStdin("yes\n"))

    rc = main([str(target)])

    assert rc == 0
    assert not target.exists()


def test_directory_without_recursive_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    d = tmp_path / "adir"
    d.mkdir()
    (d / "f.txt").write_bytes(b"x")
    monkeypatch.setattr("sys.stdin", _FakeNonTTYStdin())

    rc = main(["--yes", str(d)])

    assert rc == 1
    assert d.exists()


def test_recursive_deletes_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    d = tmp_path / "adir"
    d.mkdir()
    (d / "f.txt").write_bytes(b"x")
    monkeypatch.setattr("sys.stdin", _FakeNonTTYStdin())

    rc = main(["--yes", "-r", str(d)])

    assert rc == 0
    assert not d.exists()


def test_missing_path_without_force_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin", _FakeNonTTYStdin())

    rc = main(["--yes", str(tmp_path / "nope.txt")])

    assert rc == 1


def test_missing_path_with_force_is_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin", _FakeNonTTYStdin())
    target = tmp_path / "f.txt"
    target.write_bytes(b"x")

    rc = main(["--force", str(tmp_path / "nope.txt"), str(target)])

    assert rc == 0
    assert not target.exists()


def test_only_missing_paths_with_force_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--force with nothing but missing paths leaves no targets, but is not an error."""
    monkeypatch.setattr("sys.stdin", _FakeNonTTYStdin())

    rc = main(["--force", str(tmp_path / "a.txt"), str(tmp_path / "b.txt")])

    assert rc == 0


def test_no_paths_is_usage_error() -> None:
    rc = main([])
    assert rc == 2


def test_keep_overwrites_but_does_not_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "f.txt"
    target.write_bytes(MARKER)
    monkeypatch.setattr("sys.stdin", _FakeNonTTYStdin())

    rc = main(["--yes", "--keep", str(target)])

    assert rc == 0
    assert target.exists()
    assert MARKER not in target.read_bytes()


def test_verify_reports_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "f.txt"
    target.write_bytes(MARKER)
    monkeypatch.setattr("sys.stdin", _FakeNonTTYStdin())

    rc = main(["--yes", "--verify", "-v", str(target)])

    assert rc == 0
    assert not target.exists()


def test_protected_path_refused_even_with_force(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import permadel.cli as cli_mod

    monkeypatch.setattr(cli_mod, "is_protected", lambda path: "pretend protected")
    target = tmp_path / "f.txt"
    target.write_bytes(b"x")
    monkeypatch.setattr("sys.stdin", _FakeNonTTYStdin())

    rc = main(["--force", "--yes", str(target)])

    assert rc == 1
    assert target.exists()


def test_symlink_target_survives(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = tmp_path / "real.txt"
    real.write_bytes(b"keep me safe")
    link = tmp_path / "link.txt"
    link.symlink_to(real)
    monkeypatch.setattr("sys.stdin", _FakeNonTTYStdin())

    rc = main(["--yes", str(link)])

    assert rc == 0
    assert not os.path.lexists(link)
    assert real.read_bytes() == b"keep me safe"


def test_version_flag_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "permadel" in out


def test_passes_must_be_positive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "f.txt"
    target.write_bytes(b"x")
    monkeypatch.setattr("sys.stdin", _FakeNonTTYStdin())

    rc = main(["--yes", "-n", "0", str(target)])

    assert rc == 2
    assert target.exists()
