from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from worklog_terminal.text import clean

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Sequence

BUCKETS = ("me", "blocked", "review", "running", "later")
AUTO_REVIEW = {"on": "on", "requested": "ask", "off": "off"}
NO_VALUE = "\u2013"
OTHERS = "Others"


class ParseError:
    def __init__(self, reason: str) -> None:
        self.reason = reason

    def __str__(self) -> str:
        return self.reason


class _InvalidError(Exception):
    pass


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
    profile: str = ""


@dataclass(frozen=True)
class Session:
    id: str
    title: str
    state: str
    profile: str
    created_at: str
    tool: str
    snoozed_until: str | None
    ignored_at: str | None


@dataclass(frozen=True)
class PullRequest:
    url: str
    title: str
    author: str
    committed_at: datetime
    opened: bool
    asked: bool


@dataclass(frozen=True)
class OwnPr:
    url: str
    title: str
    reason: str


@dataclass(frozen=True)
class Listing:
    repo: str
    project: str
    error: str | None
    prs: tuple[PullRequest, ...]
    stale: bool = False
    mine: tuple[OwnPr, ...] = ()
    auto_review: str | None = None
    paused: bool | None = None


@dataclass(frozen=True)
class OpenPr:
    url: str
    title: str
    repo: str
    draft: bool


@dataclass(frozen=True)
class OpenList:
    prs: tuple[OpenPr, ...]
    errors: tuple[str, ...]


Row = Task | tuple[str, PullRequest | OwnPr]


def _load_list(raw: str) -> list[object] | ParseError:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as error:
        return ParseError(f"not json: {error}")
    if not isinstance(data, list):
        return ParseError("reply is not a list")
    return data


def _field(item: dict[str, object], key: str, kind: type) -> object:
    value = item.get(key)
    if not isinstance(value, kind) or isinstance(value, bool):
        raise _InvalidError(f"{key} is missing or not a {kind.__name__}")
    return value


def _text(item: dict[str, object], key: str) -> str:
    return str(_field(item, key, str))


def _number(item: dict[str, object], key: str) -> int:
    return int(str(_field(item, key, int)))


def _optional_text(item: dict[str, object], key: str) -> str | None:
    if item.get(key) is None:
        return None
    return _text(item, key)


def _objects(item: dict[str, object], key: str) -> list[dict[str, object]]:
    value = item.get(key)
    if not isinstance(value, list) or not all(isinstance(entry, dict) for entry in value):
        raise _InvalidError(f"{key} is missing or not a list of objects")
    return value


def _task(item: dict[str, object]) -> Task:
    return Task(
        id=_number(item, "id"),
        project=_text(item, "project"),
        subproject=_optional_text(item, "subproject"),
        status=_text(item, "status"),
        title=_text(item, "title"),
        waiting=_optional_text(item, "waiting"),
        plan=_optional_text(item, "plan"),
        links=tuple(Link(_text(link, "url"), _optional_text(link, "label")) for link in _objects(item, "links")),
        blockers=tuple(
            Blocker(_number(b, "id"), _text(b, "who"), _text(b, "what"), _optional_text(b, "since"))
            for b in _objects(item, "blockers")
        ),
        followups=tuple(
            FollowUp(_number(f, "id"), _text(f, "when"), _text(f, "what")) for f in _objects(item, "followups")
        ),
    )


def _checked_task(item: object) -> Task | ParseError:
    try:
        return _task(_as_object(item))
    except _InvalidError as error:
        return ParseError(str(error))


def parse_task(raw: str) -> Task | ParseError:
    try:
        return _checked_task(json.loads(raw))
    except json.JSONDecodeError as error:
        return ParseError(f"not json: {error}")


def parse_tasks(raw: str) -> list[Task] | ParseError:
    items = _load_list(raw)
    if isinstance(items, ParseError):
        return items
    tasks: list[Task] = []
    for item in items:
        task = _checked_task(item)
        if isinstance(task, ParseError):
            return task
        tasks.append(task)
    return tasks


def _as_object(item: object) -> dict[str, object]:
    if not isinstance(item, dict):
        raise _InvalidError("entry is not an object")
    return item


def parse_projects(raw: str) -> list[Project] | ParseError:
    items = _load_list(raw)
    if isinstance(items, ParseError):
        return items
    try:
        entries = [_as_object(item) for item in items]
        return [
            Project(_text(entry, "project"), _text(entry, "subproject"), _optional_text(entry, "profile") or "")
            for entry in entries
        ]
    except _InvalidError as error:
        return ParseError(str(error))


def _pull_request(item: dict[str, object]) -> PullRequest:
    try:
        committed_at = datetime.fromisoformat(_text(item, "committed_at"))
    except ValueError as error:
        raise _InvalidError("committed_at is not a time") from error
    if committed_at.tzinfo is None:
        raise _InvalidError("committed_at has no time zone")
    opened = item.get("opened")
    if not isinstance(opened, bool):
        raise _InvalidError("opened is missing or not a bool")
    asked = item.get("asked", False)
    if not isinstance(asked, bool):
        raise _InvalidError("asked is not a bool")
    return PullRequest(_text(item, "url"), _text(item, "title"), _text(item, "author"), committed_at, opened, asked)


def _own_pr(item: dict[str, object]) -> OwnPr:
    return OwnPr(_text(item, "url"), _text(item, "title"), _text(item, "reason"))


def _auto_review(item: dict[str, object]) -> str | None:
    if "auto_review" not in item:
        return None
    value = item["auto_review"]
    if not isinstance(value, str) or value not in AUTO_REVIEW:
        raise _InvalidError("auto_review is not on, requested or off")
    return value


def _paused(item: dict[str, object]) -> bool | None:
    if "paused" not in item:
        return None
    value = item["paused"]
    if not isinstance(value, bool):
        raise _InvalidError("paused is not a bool")
    return value


def _listing(item: dict[str, object]) -> Listing:
    return Listing(
        _text(item, "repo"),
        _text(item, "project"),
        _optional_text(item, "error"),
        tuple(_pull_request(pr) for pr in _objects(item, "prs")),
        mine=tuple(_own_pr(pr) for pr in _objects(item, "mine")) if "mine" in item else (),
        auto_review=_auto_review(item),
        paused=_paused(item),
    )


def parse_to_review(raw: str) -> list[Listing] | ParseError:
    try:
        return [_listing(item) for item in _objects(_as_object(json.loads(raw)), "repos")]
    except json.JSONDecodeError as error:
        return ParseError(f"not json: {error}")
    except _InvalidError as error:
        return ParseError(str(error))


def _open_pr(item: dict[str, object]) -> OpenPr:
    draft = item.get("draft")
    if not isinstance(draft, bool):
        raise _InvalidError("draft is missing or not a bool")
    return OpenPr(_text(item, "url"), _text(item, "title"), _text(item, "repo"), draft)


def _open_list(value: object) -> OpenList:
    if not isinstance(value, dict):
        raise _InvalidError("open is not an object")
    errors = value.get("errors")
    if not isinstance(errors, list) or not all(isinstance(error, str) for error in errors):
        raise _InvalidError("errors is missing or not a list of texts")
    return OpenList(tuple(_open_pr(pr) for pr in _objects(value, "prs")), tuple(errors))


def parse_open(raw: str) -> OpenList | ParseError | None:
    try:
        data = _as_object(json.loads(raw))
        return _open_list(data["open"]) if "open" in data else None
    except json.JSONDecodeError as error:
        return ParseError(f"not json: {error}")
    except _InvalidError as error:
        return ParseError(str(error))


def auto_and_active(listings: Sequence[Listing], project: str) -> tuple[str, str]:
    own = [listing for listing in listings if listing.project == project]
    reviews = {AUTO_REVIEW[listing.auto_review] for listing in own if listing.auto_review is not None}
    paused = [listing.paused for listing in own if listing.paused is not None]
    auto = "part" if len(reviews) > 1 else next(iter(reviews), NO_VALUE)
    active = ("no" if all(paused) else "yes") if paused else NO_VALUE
    return auto, active


def waiting_prs(listings: Sequence[Listing], project: str) -> list[tuple[str, PullRequest]]:
    found: dict[str, tuple[str, PullRequest]] = {}
    for listing in listings:
        if listing.project == project:
            for pr in listing.prs:
                if pr.url not in found or (pr.asked and not found[pr.url][1].asked):
                    found[pr.url] = (listing.repo, pr)
    return sorted(found.values(), key=lambda pair: (pair[1].asked, pair[1].committed_at, pair[1].url), reverse=True)


def _url_key(url: str) -> str:
    return url.rstrip("/").casefold()


def _linked(tasks: Sequence[Task]) -> set[str]:
    return {_url_key(link.url) for task in tasks for link in task.links}


def _own(listings: Iterable[Listing]) -> dict[str, tuple[str, OwnPr]]:
    found: dict[str, tuple[str, OwnPr]] = {}
    for listing in listings:
        for pr in listing.mine:
            found.setdefault(_url_key(pr.url), (listing.repo, pr))
    return found


def _own_in(listings: Sequence[Listing], project: str) -> dict[str, tuple[str, OwnPr]]:
    return _own(listing for listing in listings if listing.project == project)


def _unlinked(own: dict[str, tuple[str, OwnPr]], linked: set[str]) -> list[tuple[str, OwnPr]]:
    return [pair for key, pair in own.items() if key not in linked]


def _in_order(names: Iterable[str], open_projects: Collection[str]) -> list[str]:
    return sorted(names, key=lambda p: (p == OTHERS and p in open_projects, p.casefold(), p))


def open_by_project(
    open_list: OpenList | None, listings: Sequence[Listing], tasks: Sequence[Task]
) -> dict[str, list[OpenPr]]:
    if open_list is None:
        return {}
    repos = {listing.repo.casefold(): listing.project for listing in listings}
    linked: dict[str, str] = {}
    for task in sorted(tasks, key=lambda t: t.id):
        for link in task.links:
            linked.setdefault(_url_key(link.url), task.project)
    found: dict[str, list[OpenPr]] = {}
    for pr in {pr.url: pr for pr in open_list.prs}.values():
        project = repos.get(pr.repo.casefold()) or linked.get(_url_key(pr.url), OTHERS)
        found.setdefault(project, []).append(pr)
    return {project: found[project] for project in _in_order(found, found)}


def links_for(by_project: dict[str, list[OpenPr]], project: str | None) -> dict[str, list[OpenPr]]:
    return {name: prs for name, prs in by_project.items() if project in (None, name)}


def linked_prs(task: Task, listings: Sequence[Listing]) -> list[OwnPr]:
    linked = _linked([task])
    return [pr for key, (_, pr) in _own(listings).items() if key in linked]


def find_pr(
    listings: Sequence[Listing], project: str | None, url: int | str | None
) -> tuple[str, PullRequest | OwnPr] | None:
    found: list[tuple[str, PullRequest | OwnPr]] = [*waiting_prs(listings, project or "")]
    found += _own_in(listings, project or "").values()
    return next((pair for pair in found if pair[1].url == url), None)


def profile_of(project: str, subproject: str | None, projects: list[Project]) -> str | None:
    subproject = subproject or ""
    rows = [p for p in projects if p.project == project]
    row = next((p for p in rows if p.subproject == subproject), None)
    row = row or next((p for p in rows if not p.subproject), None)
    return (row.profile or None) if row else None


def _session(item: dict[str, object]) -> Session:
    session = Session(
        _text(item, "id"),
        _text(item, "title"),
        _text(item, "state"),
        _text(item, "profile"),
        _text(item, "created_at"),
        _text(item, "tool"),
        _optional_text(item, "snoozed_until"),
        _optional_text(item, "ignored_at"),
    )
    try:
        datetime.fromisoformat(session.created_at)
    except ValueError as error:
        raise _InvalidError("created_at is not a time") from error
    return session


def parse_sessions(raw: str) -> list[Session] | ParseError:
    items = _load_list(raw)
    if isinstance(items, ParseError):
        return items
    try:
        return [_session(_as_object(item)) for item in items]
    except _InvalidError as error:
        return ParseError(str(error))


def _newest(sessions: list[Session]) -> Session | None:
    return max(sessions, key=lambda s: datetime.fromisoformat(s.created_at), default=None)


def live_session(sessions: list[Session], profile: str, title: str) -> str | None:
    newest = _newest([s for s in sessions if s.profile == profile and s.state == "live" and s.title == title])
    return newest.id if newest else None


def worklog_to_open(sessions: list[Session]) -> Session | Literal["create"] | None:
    worklogs = [s for s in sessions if s.tool == "worklog"]
    if not worklogs:
        return "create"
    return _newest([s for s in worklogs if s.state == "live" and not s.snoozed_until and not s.ignored_at])


def is_due(followup: FollowUp, now: datetime) -> bool:
    when = followup.when.strip()
    if re.match(r"now\b", when, re.IGNORECASE):
        return True
    timed = re.match(r"(\d{4}-\d{2}-\d{2}) (?:after )?(\d{2}:\d{2}) UTC(?!\w)", when, re.IGNORECASE)
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", when):
            return datetime.strptime(when, "%Y-%m-%d").astimezone() <= now
        if timed:
            moment = datetime.strptime(f"{timed[1]} {timed[2]}", "%Y-%m-%d %H:%M")  # noqa: DTZ007
            return moment.replace(tzinfo=UTC) <= now
    except ValueError:
        return False
    return False


def needs_you(task: Task, now: datetime) -> bool:
    return bool(task.status == "todo" or task.waiting or any(is_due(f, now) for f in task.followups))


def count(tasks: list[Task], now: datetime, listings: Sequence[Listing] = ()) -> int:
    fresh = [listing for listing in listings if not listing.stale]
    asked = {pr.url for listing in fresh for pr in listing.prs if pr.asked}
    unlinked = _unlinked(_own(fresh), _linked(tasks))
    return sum(bucket(task, now, fresh) == "me" for task in tasks) + len(asked) + len(unlinked)


@dataclass(frozen=True)
class ViewState:
    selected: int | str | None = None
    detail: bool = False
    detail_index: int = 0
    prompt: str | None = None
    prompt_text: str = ""
    status: str = ""
    project: str | None = None
    project_open: bool = False
    links: bool = False
    links_project: str | None = None
    links_url: str | None = None


def project_label(task: Task) -> str:
    project = clean(task.project)
    return f"{project}/{clean(task.subproject)}" if task.subproject else project


def bucket(task: Task, now: datetime, listings: Sequence[Listing] = ()) -> str:
    if needs_you(task, now) or linked_prs(task, listings):
        return "me"
    if task.blockers:
        return "blocked"
    return {"pending": "review", "ongoing": "running"}.get(task.status, "later")


def _followup_rank(followup: FollowUp) -> tuple[int, str]:
    when = followup.when.strip()
    if when.lower().startswith("now"):
        return (0, "")
    if re.match(r"\d{4}-\d{2}-\d{2}", when):
        return (1, when[:10])
    return (2, "")


def _by_followup(task: Task) -> tuple[tuple[int, str], int]:
    best = min((_followup_rank(f) for f in task.followups), default=(3, ""))
    return (best, task.id)


def _by_oldest_blocker(task: Task) -> tuple[bool, str, int]:
    dated = [b.since for b in task.blockers if b.since]
    return (not dated, min(dated, default=""), task.id)


def _order(name: str, tasks: list[Task]) -> list[Task]:
    if name == "blocked":
        return sorted(tasks, key=_by_oldest_blocker)
    if name in ("me", "later"):
        return sorted(tasks, key=_by_followup)
    return sorted(tasks, key=lambda t: t.id)


def grouped(
    tasks: list[Task],
    now: datetime,
    listings: Sequence[Listing] = (),
    projects: Sequence[str] = (),
    open_projects: Collection[str] = (),
) -> dict[str, dict[str, list[Task]]]:
    linked = _linked(tasks)
    listed = {
        listing.project
        for listing in listings
        if listing.prs or listing.error is not None or _unlinked(_own([listing]), linked)
    }
    groups: dict[str, dict[str, list[Task]]] = {
        project: {name: [] for name in BUCKETS}
        for project in _in_order(listed.union(projects, open_projects, (t.project for t in tasks)), open_projects)
    }
    for task in tasks:
        groups[task.project][bucket(task, now, listings)].append(task)
    return {
        project: {name: _order(name, found) for name, found in buckets.items()} for project, buckets in groups.items()
    }


def sections(
    tasks: list[Task],
    now: datetime,
    listings: Sequence[Listing] = (),
    projects: Sequence[str] = (),
    open_projects: Collection[str] = (),
) -> dict[str, dict[str, list[Row]]]:
    linked = _linked(tasks)
    found: dict[str, dict[str, list[Row]]] = {}
    for project, buckets in grouped(tasks, now, listings, projects, open_projects).items():
        waiting = waiting_prs(listings, project)
        rows: dict[str, list[Row]] = {name: [*bucketed] for name, bucketed in buckets.items()}
        rows["me"] += _unlinked(_own_in(listings, project), linked)
        rows["asked"] = [(repo, pr) for repo, pr in waiting if pr.asked]
        rows["prs"] = [(repo, pr) for repo, pr in waiting if not pr.asked]
        found[project] = rows
    return found


def row_id(row: Row) -> int | str:
    return row.id if isinstance(row, Task) else row[1].url
