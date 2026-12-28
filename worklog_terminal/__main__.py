from __future__ import annotations

import contextlib
import os
import select
import signal
import sys
import termios
import time
import tty
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from worklog_terminal import keys, screen, tasks_cli
from worklog_terminal.app import App

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import FrameType

    from worklog_terminal.tasks_cli import Outcome

REFRESH_SECONDS = 5.0
LONE_ESC_SECONDS = 0.05
ENTER_SCREEN = "\x1b[?1049h\x1b[?25l"
LEAVE_SCREEN = "\x1b[0m\x1b[?1049l\x1b[?25h"
STDIN = 0


def _write(text: str) -> None:
    sys.stdout.buffer.write(text.encode())
    sys.stdout.buffer.flush()


def _discarding_typeahead(program: str) -> Callable[[list[str]], Outcome]:
    def run(args: list[str]) -> Outcome:
        outcome = tasks_cli.run(args, program=program)
        termios.tcflush(STDIN, termios.TCIFLUSH)
        return outcome

    return run


def _now() -> datetime:
    return datetime.now().astimezone()


def _read_to_review() -> tuple[str, datetime] | None:
    base = os.environ.get("XDG_STATE_HOME")
    state = Path(base) if base else Path.home() / ".local" / "state"
    try:
        with (state / "aoe-pr-sweep" / "to-review.json").open(encoding="utf-8") as file:
            return file.read(), datetime.fromtimestamp(os.fstat(file.fileno()).st_mtime, UTC)
    except FileNotFoundError:
        return None


def _stop(_signum: int, _frame: FrameType | None) -> None:
    raise SystemExit(0)


def _loop(app: App, wake: int) -> None:
    held = b""
    last: tuple[tuple[int, int], list[str]] | None = None
    app.reload()
    refresh_at = time.monotonic() + REFRESH_SECONDS
    while True:
        size = os.get_terminal_size()
        rows = screen.frame(
            app.view, app.tasks, size.columns, size.lines, _now(), app.listings, app.projects, app.open_prs
        )
        if last != ((size.columns, size.lines), rows):
            last = (size.columns, size.lines), rows
            _write("\x1b[H" + "\r\n".join(rows))
        wait = LONE_ESC_SECONDS if held == b"\x1b" else max(refresh_at - time.monotonic(), 0)
        ready = select.select([STDIN, wake], [], [], wait)[0]
        if wake in ready:
            os.read(wake, 4096)
        names: list[str] = []
        if STDIN in ready:
            data = os.read(STDIN, 1024)
            if not data:
                return
            names, held = keys.parse(held + data)
        elif not ready and held == b"\x1b":
            names, held = keys.parse(held, final=True)
        for name in names:
            if name == "ctrl-c":
                return
            app.key(name)
        if time.monotonic() >= refresh_at:
            app.refresh()
            refresh_at = time.monotonic() + REFRESH_SECONDS


def main() -> int:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        sys.stderr.write("worklog needs a terminal: start it as a session in aoe\n")
        return 1
    wake, poke = os.pipe()
    os.set_blocking(poke, False)

    def on_resize(_signum: int, _frame: FrameType | None) -> None:
        with contextlib.suppress(BlockingIOError):
            os.write(poke, b".")

    saved = termios.tcgetattr(STDIN)
    try:
        tty.setraw(STDIN)
        _write(ENTER_SCREEN)
        signal.signal(signal.SIGWINCH, on_resize)
        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGHUP, _stop)
        app = App(
            run=_discarding_typeahead("tasks"),
            now=_now,
            run_aoe=_discarding_typeahead("aoe"),
            spawn=tasks_cli.spawn,
            read_to_review=_read_to_review,
        )
        _loop(app, wake)
    finally:
        for signum in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(signum, signal.SIG_IGN)
        _write(LEAVE_SCREEN)
        termios.tcsetattr(STDIN, termios.TCSADRAIN, saved)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
