import contextlib
import os
import signal
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from worklog_terminal import tasks_cli


def install_fake_program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str, program: str = "tasks") -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    script = bindir / program
    script.write_text(f"#!/bin/sh\n{body}\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")


@pytest.fixture
def started_pids() -> Iterator[list[int]]:
    pids: list[int] = []
    yield pids
    for pid in pids:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)


def script_argv(tmp_path: Path, body: str) -> list[str]:
    script = tmp_path / "child.sh"
    script.write_text(f"#!/bin/sh\necho $$ > {tmp_path / 'pid'}\n{body}\n")
    script.chmod(0o755)
    return [str(script)]


def started_pid(tmp_path: Path, started_pids: list[int]) -> int:
    pid_file = tmp_path / "pid"
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if pid_file.exists() and pid_file.read_text().endswith("\n"):
            started_pids.append(int(pid_file.read_text()))
            return started_pids[-1]
        time.sleep(0.01)
    raise AssertionError("the child never started")


def finished(child) -> int:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        code = child.poll()
        if code is not None:
            return code
        time.sleep(0.01)
    raise AssertionError("the child never finished")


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
    install_fake_program(tmp_path, monkeypatch, 'printf "%s\\n" "$@"')
    outcome = tasks_cli.run(["set", "7", "--waiting=-x $HOME; y"])
    assert outcome.ok is True
    assert outcome.stdout == "set\n7\n--waiting=-x $HOME; y\n"


def test_run_failure_reports_the_last_stderr_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_program(tmp_path, monkeypatch, "printf 'noise\\ntasks: no task matches 9\\n' >&2\nexit 1")
    outcome = tasks_cli.run(["show", "9", "--json"])
    assert outcome.ok is False
    assert outcome.error == "tasks: no task matches 9"


def test_run_failure_without_stderr_still_describes_the_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_program(tmp_path, monkeypatch, "exit 3")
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
    install_fake_program(tmp_path, monkeypatch, "exec sleep 5")
    started = time.monotonic()
    outcome = tasks_cli.run(["list", "--json"], timeout=0.5)
    assert time.monotonic() - started < 3
    assert outcome.ok is False
    assert outcome.error.strip()


@pytest.mark.usefixtures("stdin_that_never_closes")
def test_run_does_not_inherit_stdin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_program(tmp_path, monkeypatch, "cat >/dev/null\necho eof")
    outcome = tasks_cli.run(["list"], timeout=5)
    assert outcome.ok is True
    assert outcome.stdout == "eof\n"


def test_run_can_run_another_program_with_the_args_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_program(tmp_path, monkeypatch, 'printf "%s\\n" "$@"', program="aoe")
    outcome = tasks_cli.run(["list", "--json", "-p", "acme"], program="aoe")
    assert outcome.ok is True
    assert outcome.stdout == "list\n--json\n-p\nacme\n"


def test_run_names_the_other_program_when_it_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    outcome = tasks_cli.run(["list"], program="aoe")
    assert outcome.ok is False
    assert outcome.error == "aoe: command not found"


def test_run_names_the_other_program_when_it_fails_without_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_program(tmp_path, monkeypatch, "exit 3", program="aoe")
    outcome = tasks_cli.run(["list"], program="aoe")
    assert outcome.ok is False
    assert outcome.error == "aoe: exited with 3"


def test_spawn_returns_at_once_and_starts_the_child_in_its_own_session(tmp_path: Path, started_pids: list[int]) -> None:
    argv = script_argv(tmp_path, "exec sleep 5")
    started = time.monotonic()
    child = tasks_cli.spawn(argv)
    assert time.monotonic() - started < 1
    pid = started_pid(tmp_path, started_pids)
    assert child.poll() is None
    assert os.getsid(pid) == pid
    assert os.getsid(pid) != os.getsid(0)


@pytest.mark.parametrize(
    ("body", "code", "error"),
    [
        pytest.param("printf 'noise\\nboom: bad\\n\\n' >&2\nexit 4", 4, "boom: bad", id="last-stderr-line"),
        pytest.param("exit 3", 3, "", id="failure-without-stderr"),
        pytest.param("exit 0", 0, "", id="success"),
    ],
)
def test_spawn_reports_the_exit_code_and_the_last_stderr_line_once_finished(
    tmp_path: Path, started_pids: list[int], body: str, code: int, error: str
) -> None:
    child = tasks_cli.spawn(script_argv(tmp_path, body))
    started_pid(tmp_path, started_pids)
    assert finished(child) == code
    assert child.poll() == code
    assert child.last_error() == error


@pytest.mark.skipif(sys.platform != "linux", reason="reads the child's descriptors from /proc")
@pytest.mark.usefixtures("stdin_that_never_closes")
def test_spawn_gives_the_child_dev_null_for_stdin_and_stdout_and_a_file_for_stderr(
    tmp_path: Path, started_pids: list[int]
) -> None:
    fds = tmp_path / "fds"
    body = (
        f'links=$(readlink /proc/$$/fd/0 /proc/$$/fd/1 /proc/$$/fd/2)\nprintf "%s\\n" "$links" > {fds}\ncat >/dev/null'
    )
    child = tasks_cli.spawn(script_argv(tmp_path, body))
    started_pid(tmp_path, started_pids)
    assert finished(child) == 0
    stdin, stdout, stderr = fds.read_text().splitlines()
    assert (stdin, stdout) == ("/dev/null", "/dev/null")
    assert stderr != "/dev/null"
    assert not stderr.startswith("pipe:")


def test_spawn_raises_os_error_and_closes_its_stderr_file_when_the_program_cannot_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    files = []
    real = tempfile.TemporaryFile

    def record() -> object:
        files.append(real())
        return files[-1]

    monkeypatch.setattr(tasks_cli.tempfile, "TemporaryFile", record)
    with pytest.raises(FileNotFoundError):
        tasks_cli.spawn(["/nonexistent/prog"])
    assert len(files) == 1
    assert files[0].closed
