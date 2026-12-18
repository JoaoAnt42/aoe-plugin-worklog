from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


class ParseError:
    def __init__(self, reason: str) -> None:
        self.reason = reason

    def __str__(self) -> str:
        return self.reason


@dataclass(frozen=True)
class Link:
    url: str
    label: str | None


@dataclass(frozen=True)
class Blocker:
    id: int
    who: str
    what: str
    since: str | None


@dataclass(frozen=True)
class FollowUp:
    id: int
    when: str
    what: str


@dataclass(frozen=True)
class Task:
    id: int
    project: str
    subproject: str | None
    status: str
    title: str
    waiting: str | None
    plan: str | None
    links: tuple[Link, ...]
    blockers: tuple[Blocker, ...]
    followups: tuple[FollowUp, ...]


@dataclass(frozen=True)
class Project:
    project: str
    subproject: str


def parse_tasks(raw: str) -> list[Task] | ParseError:
    raise NotImplementedError


def parse_projects(raw: str) -> list[Project] | ParseError:
    raise NotImplementedError


def is_due(followup: FollowUp, now: datetime) -> bool:
    raise NotImplementedError


def needs_you(task: Task, now: datetime) -> bool:
    raise NotImplementedError


def count(tasks: list[Task], now: datetime) -> int:
    raise NotImplementedError


@dataclass(frozen=True)
class ViewState:
    selected: int | None = None
    detail: bool = False
    detail_index: int = 0
    prompt: str | None = None
    prompt_text: str = ""
    status: str = ""
    needs_you_only: bool = False
