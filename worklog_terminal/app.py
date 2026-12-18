from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from worklog_terminal.model import ViewState
from worklog_terminal.tasks_cli import Outcome


class App:
    def __init__(self, run: Callable[[list[str]], Outcome], now: Callable[[], datetime]) -> None:
        self.view = ViewState()

    def key(self, k: str) -> None:
        raise NotImplementedError

    def reload(self) -> None:
        raise NotImplementedError
