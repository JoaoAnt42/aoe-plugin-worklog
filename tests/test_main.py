import termios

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
