import os
import termios
from datetime import UTC, datetime
from pathlib import Path

import pytest

from worklog_terminal import __main__ as entry
from worklog_terminal.tasks_cli import Outcome


def test_discarding_typeahead_runs_the_program_with_the_args_and_flushes_stdin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[object] = []
    outcome = Outcome(ok=True, stdout="out", error="")

    def run(args: list[str], program: str) -> Outcome:
        events.append(("run", args, program))
        return outcome

    def flush(fd: int, queue: int) -> None:
        events.append(("flush", fd, queue))

    monkeypatch.setattr(entry.tasks_cli, "run", run)
    monkeypatch.setattr(entry.termios, "tcflush", flush)
    assert entry._discarding_typeahead("aoe")(["list", "--json"]) is outcome  # noqa: SLF001
    assert events == [("run", ["list", "--json"], "aoe"), ("flush", entry.STDIN, termios.TCIFLUSH)]


WRITTEN_AT = datetime(2026, 12, 18, 9, 30, tzinfo=UTC)


def write_list(state: Path, content: str) -> None:
    path = state / "aoe-pr-sweep" / "to-review.json"
    path.parent.mkdir(parents=True)
    path.write_text(content, encoding="utf-8")
    os.utime(path, (WRITTEN_AT.timestamp(), WRITTEN_AT.timestamp()))


def test_read_to_review_reads_the_text_and_mtime_under_xdg_state_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    write_list(tmp_path / "state", "from xdg é")
    write_list(tmp_path / "home" / ".local" / "state", "from home")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    assert entry._read_to_review() == ("from xdg é", WRITTEN_AT)  # noqa: SLF001


@pytest.mark.parametrize("xdg", [None, ""], ids=["unset", "empty"])
def test_read_to_review_falls_back_to_the_state_folder_in_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, xdg: str | None
) -> None:
    write_list(tmp_path / ".local" / "state", "from home")
    monkeypatch.setenv("HOME", str(tmp_path))
    if xdg is None:
        monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    else:
        monkeypatch.setenv("XDG_STATE_HOME", xdg)
    assert entry._read_to_review() == ("from home", WRITTEN_AT)  # noqa: SLF001


def test_read_to_review_gives_nothing_when_there_is_no_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert entry._read_to_review() is None  # noqa: SLF001
