import contextlib
import json
import os
import pty
import re
import select
import shutil
import signal
import termios
import time
import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from tests.builders import open_pr

ROOT = Path(__file__).resolve().parent.parent
PLUGIN_ID = "io.github.joaoant42.worklog"
CONFIG_FOLDERS = (".config/agent-of-empires", ".agent-of-empires")
SGR = re.compile(r"\x1b\[[0-9;]*m")
LEAVE_ALT_SCREEN = b"\x1b[?1049l"
SHOW_CURSOR = b"\x1b[?25h"
WAIT_SECONDS = 20
SLOW_MARKER = "slow-list"
RELOAD_SECONDS = 1.5

TODO_TITLE = "Review the quarterly numbers"
ONGOING_TITLE = "Write the migration"


def task(task_id: int, status: str, title: str) -> dict:
    return {
        "id": task_id,
        "project": "Acme",
        "subproject": None,
        "status": status,
        "title": title,
        "waiting": None,
        "plan": None,
        "links": [],
        "blockers": [],
        "followups": [],
    }


ONE_NEEDS_YOU = [task(1, "todo", TODO_TITLE)]
NOTHING_NEEDS_YOU = [task(2, "ongoing", ONGOING_TITLE)]


class Program:
    def __init__(self, pid: int, fd: int, log: Path) -> None:
        self.pid = pid
        self.fd = fd
        self.log = log

    def list_calls(self) -> int:
        if not self.log.exists():
            return 0
        return self.log.read_text().splitlines().count("list --json")

    def until(self, *wants: bytes, seen: bytes = b"", seconds: float = WAIT_SECONDS) -> bytes:
        out = seen
        end = time.monotonic() + seconds
        closed = False
        while not all(want in out for want in wants):
            if closed or time.monotonic() >= end:
                pytest.fail(f"never saw {wants!r}; got {out!r}")
            if select.select([self.fd], [], [], 0.2)[0]:
                try:
                    out += os.read(self.fd, 65536)
                except OSError:
                    closed = True
        return out

    def until_calls(self, count: int, seconds: float) -> float:
        start = time.monotonic()
        while self.list_calls() < count:
            if time.monotonic() - start >= seconds:
                pytest.fail(f"fewer than {count} list --json calls within {seconds}s: {self.list_calls()}")
            time.sleep(0.05)
        return time.monotonic() - start

    def until_frame(self, rows: int, cols: int, seconds: float = WAIT_SECONDS) -> list[str]:
        out = b""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if select.select([self.fd], [], [], 0.2)[0]:
                out += os.read(self.fd, 65536)
            if b"\x1b[H" in out:
                frame = last_frame_rows(out)
                if len(frame) == rows and all(len(row) == cols for row in frame):
                    return frame
        pytest.fail(f"never saw a {rows}x{cols} frame; got {out!r}")

    def resize(self, rows: int, cols: int) -> list[str]:
        termios.tcsetwinsize(self.fd, (rows, cols))
        os.kill(self.pid, signal.SIGWINCH)
        return self.until_frame(rows, cols)

    def drain_after(self, send: Callable[[], None]) -> bytes:
        send()
        return self.until(LEAVE_ALT_SCREEN, SHOW_CURSOR)


def agent_integration() -> dict:
    with (ROOT / "aoe-plugin.toml").open("rb") as fh:
        (agent,) = tomllib.load(fh)["agent_integrations"]
    return agent


def install_plugin_and_fake_tasks(tmp: Path, folder: str, reply: list[dict], projects: tuple[str, ...]) -> Path:
    plugin = tmp / folder / "plugins" / PLUGIN_ID
    plugin.mkdir(parents=True)
    shutil.copytree(
        ROOT / "worklog_terminal", plugin / "worklog_terminal", ignore=shutil.ignore_patterns("__pycache__")
    )
    bindir = tmp / "bin"
    bindir.mkdir()
    reply_file = tmp / "reply.json"
    reply_file.write_text(json.dumps(reply))
    projects_file = tmp / "projects.json"
    projects_file.write_text(json.dumps([{"project": name, "subproject": "", "profile": ""} for name in projects]))
    log = tmp / "tasks.log"
    fake = bindir / "tasks"
    fake.write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> {log}\n'
        'if [ "$*" = "list --json" ]; then\n'
        f"  if [ -e {tmp / SLOW_MARKER} ]; then sleep 1.5; fi\n"
        f"  cat {reply_file}\n"
        "  exit 0\n"
        "fi\n"
        'if [ "$*" = "projects --json" ]; then\n'
        f"  cat {projects_file}\n"
        "  exit 0\n"
        "fi\n"
        "echo 'tasks: unexpected call' >&2\n"
        "exit 1\n",
    )
    fake.chmod(0o755)
    return log


@contextlib.contextmanager
def running(tmp: Path, folder: str, reply: list[dict], projects: tuple[str, ...] = ()) -> Iterator[Program]:
    log = install_plugin_and_fake_tasks(tmp, folder, reply, projects)
    command = agent_integration()["command"]
    env = {"HOME": str(tmp), "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}", "LANG": "C.UTF-8"}
    pid, fd = pty.fork()
    if not pid:
        try:
            os.execve("/bin/sh", ["sh", "-c", command], env)
        finally:
            os._exit(127)
    termios.tcsetwinsize(fd, (24, 80))
    try:
        yield Program(pid, fd, log)
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        os.close(fd)


def last_frame_rows(out: bytes) -> list[str]:
    return SGR.sub("", out.decode(errors="replace").rsplit("\x1b[H", 1)[1]).split("\r\n")


def first_row_of_last_frame(out: bytes) -> str:
    return last_frame_rows(out)[0]


@pytest.mark.parametrize("folder", CONFIG_FOLDERS)
def test_manifest_command_shows_a_first_row_the_pane_rule_matches_when_something_needs_you(
    tmp_path: Path,
    folder: str,
) -> None:
    with running(tmp_path, folder, ONE_NEEDS_YOU) as program:
        out = program.until(b"Acme")
    first = first_row_of_last_frame(out)
    assert first.startswith("1 needs you")
    assert re.search(agent_integration()["detection"]["pane"][0]["regex"], first)


@pytest.mark.parametrize("folder", CONFIG_FOLDERS)
def test_manifest_command_shows_nothing_needs_you_which_the_pane_rule_misses(
    tmp_path: Path,
    folder: str,
) -> None:
    with running(tmp_path, folder, NOTHING_NEEDS_YOU) as program:
        out = program.until(b"Acme")
    first = first_row_of_last_frame(out)
    assert first.startswith("nothing needs you")
    assert not re.search(agent_integration()["detection"]["pane"][0]["regex"], first)


@pytest.mark.parametrize("how", ["SIGTERM", "SIGHUP", "ctrl-c"])
def test_terminal_is_restored_when_the_program_is_stopped(tmp_path: Path, how: str) -> None:
    with running(tmp_path, CONFIG_FOLDERS[0], ONE_NEEDS_YOU) as program:
        program.until(b"Acme")
        senders = {
            "SIGTERM": lambda: os.killpg(program.pid, signal.SIGTERM),
            "SIGHUP": lambda: os.killpg(program.pid, signal.SIGHUP),
            "ctrl-c": lambda: os.write(program.fd, b"\x03"),
        }
        after = program.drain_after(senders[how])
    assert LEAVE_ALT_SCREEN in after
    assert SHOW_CURSOR in after


def test_r_key_rereads_the_list_without_waiting_for_the_refresh(tmp_path: Path) -> None:
    with running(tmp_path, CONFIG_FOLDERS[0], ONE_NEEDS_YOU) as program:
        program.until(b"Acme")
        before = program.list_calls()
        assert before >= 1
        os.write(program.fd, b"r")
        program.until_calls(before + 1, seconds=4)


def test_list_is_reread_about_every_five_seconds_with_no_keys(tmp_path: Path) -> None:
    with running(tmp_path, CONFIG_FOLDERS[0], ONE_NEEDS_YOU) as program:
        program.until(b"Acme")
        before = program.list_calls()
        assert before >= 1
        waited = program.until_calls(before + 1, seconds=7)
    assert waited >= 3


def test_keys_typed_while_a_tasks_call_runs_are_discarded(tmp_path: Path) -> None:
    with running(tmp_path, CONFIG_FOLDERS[0], ONE_NEEDS_YOU, projects=("Acme",)) as program:
        program.until(b"Acme")
        before = program.list_calls()
        (tmp_path / SLOW_MARKER).touch()
        os.write(program.fd, b"r")
        program.until_calls(before + 1, seconds=4)
        os.write(program.fd, b"a")
        time.sleep(RELOAD_SECONDS + 1)
        frame = program.resize(30, 100)
    assert not frame[-1].startswith("project: ")


def test_a_project_with_no_tasks_and_my_open_prs_show_in_the_running_program(tmp_path: Path) -> None:
    state = tmp_path / ".local" / "state" / "aoe-pr-sweep"
    state.mkdir(parents=True)
    open_prs = {"prs": [open_pr("https://github.com/org/loose/pull/1", in_repo="org/loose")], "errors": []}
    (state / "to-review.json").write_text(json.dumps({"repos": [], "open": open_prs}))
    with running(tmp_path, CONFIG_FOLDERS[0], ONE_NEEDS_YOU, projects=("Acme", "Idle")) as program:
        frame = program.until_frame(24, 80)
    counts = [(words[0], words[-1]) for row in frame[2:-1] if (words := row[1:].split())]
    assert counts == [("Acme", "·"), ("Idle", "·"), ("Others", "1")]


def test_the_frame_is_redrawn_at_the_new_size_after_a_resize(tmp_path: Path) -> None:
    with running(tmp_path, CONFIG_FOLDERS[0], ONE_NEEDS_YOU) as program:
        program.until(b"Acme")
        frame = program.resize(30, 100)
    assert frame[0].startswith("1 needs you")


def test_a_lone_esc_closes_the_detail_without_waiting_for_another_key(tmp_path: Path) -> None:
    with running(tmp_path, CONFIG_FOLDERS[0], ONE_NEEDS_YOU) as program:
        program.until(b"Acme")
        os.write(program.fd, b"\r")
        program.until(TODO_TITLE.encode())
        os.write(program.fd, b"\r")
        program.until(b"Acme  todo")
        os.write(program.fd, b"\x1b")
        program.until(b">   #1", seconds=1.5)
