import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from worklog_terminal import tasks_cli


def install_fake_tasks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    script = bindir / "tasks"
    script.write_text(f"#!/bin/sh\n{body}\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")


@pytest.fixture
def stdin_that_never_closes() -> Iterator[None]:
    reader, writer = os.pipe()
    saved = os.dup(0)
    os.dup2(reader, 0)
    yield
    os.dup2(saved, 0)
    for fd in (saved, reader, writer):
        os.close(fd)


def test_run_returns_stdout_and_passes_args_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_tasks(tmp_path, monkeypatch, 'printf "%s\\n" "$@"')
    outcome = tasks_cli.run(["set", "7", "--waiting=-x $HOME; y"])
    assert outcome.ok is True
    assert outcome.stdout == "set\n7\n--waiting=-x $HOME; y\n"


def test_run_failure_reports_the_last_stderr_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_tasks(tmp_path, monkeypatch, "printf 'noise\\ntasks: no task matches 9\\n' >&2\nexit 1")
    outcome = tasks_cli.run(["show", "9", "--json"])
    assert outcome.ok is False
    assert outcome.error == "tasks: no task matches 9"


def test_run_failure_without_stderr_still_describes_the_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_tasks(tmp_path, monkeypatch, "exit 3")
    outcome = tasks_cli.run(["list"])
    assert outcome.ok is False
    assert outcome.error.strip()


def test_run_describes_a_missing_tasks_binary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    outcome = tasks_cli.run(["list", "--json"])
    assert outcome.ok is False
    assert outcome.error.strip()


def test_run_gives_up_after_the_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_tasks(tmp_path, monkeypatch, "exec sleep 5")
    started = time.monotonic()
    outcome = tasks_cli.run(["list", "--json"], timeout=0.5)
    assert time.monotonic() - started < 3
    assert outcome.ok is False
    assert outcome.error.strip()


@pytest.mark.usefixtures("stdin_that_never_closes")
def test_run_does_not_inherit_stdin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_tasks(tmp_path, monkeypatch, "cat >/dev/null\necho eof")
    outcome = tasks_cli.run(["list"], timeout=5)
    assert outcome.ok is True
    assert outcome.stdout == "eof\n"
