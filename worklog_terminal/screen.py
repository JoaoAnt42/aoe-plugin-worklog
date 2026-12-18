from __future__ import annotations

from datetime import datetime

from worklog_terminal.model import Task, ViewState


def frame(view: ViewState, tasks: list[Task], cols: int, rows: int, now: datetime) -> list[str]:
    raise NotImplementedError
