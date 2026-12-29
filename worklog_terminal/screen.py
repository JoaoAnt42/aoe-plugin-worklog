from __future__ import annotations

from typing import TYPE_CHECKING

from worklog_terminal import model
from worklog_terminal.text import cells, clean, fit, pad, tail, wrap

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from datetime import datetime

    from worklog_terminal.model import Listing, OpenList, OwnPr, PullRequest, Task, ViewState

SELECTED = ">"
UNSELECTED = " "
DETAIL_INDENT = "      "
URL_INDENT = "  "
LINK_PREFIX = "link: "
COLUMNS = (*model.BUCKETS, "asked", "prs", "open")
SHORT_COLUMNS = ("me", "blk", "rev", "run", "ltr", "ask", "prs", "opn")
SETTINGS = ("auto", "active")
SHORT_SETTINGS = ("auto", "act")
MIN_PROJECT_ROOM = 10

Body = tuple[list[str], list[str], tuple[int, int] | None]


def _needs_you_line(count: int) -> str:
    if count == 0:
        return "nothing needs you"
    return f"{count} needs you" if count == 1 else f"{count} need you"


def _counts(names: Sequence[str], values: Iterable[str]) -> str:
    return "".join(f" {value:>{len(name)}}" for name, value in zip(names, values, strict=True))


def _project_lines(arrow: str, name: str, settings: str, counts: str, *, stacked: bool) -> list[str]:
    if stacked:
        return [f"{arrow} {name}{settings}", f"{UNSELECTED} {counts}"]
    return [f"{arrow} {name}{settings}{counts}"]


def _count(number: int) -> str:
    return str(number) if number else "·"


def _overview(  # noqa: PLR0913, PLR0917
    view: ViewState,
    tasks: list[Task],
    cols: int,
    now: datetime,
    listings: Sequence[Listing],
    projects: Sequence[str],
    open_prs: OpenList | None,
) -> Body:
    by_project = model.open_by_project(open_prs, listings, tasks)
    groups = model.sections(tasks, now, listings, projects, by_project)
    if not groups:
        return [], ["no tasks"], None
    settings, names = SETTINGS, COLUMNS
    if cols - 2 - cells(_counts((*settings, *names), (*settings, *names))) < MIN_PROJECT_ROOM:
        settings, names = SHORT_SETTINGS, SHORT_COLUMNS
    setting_labels, labels = _counts(settings, settings), _counts(names, names)
    stacked = cols - 2 - cells(setting_labels + labels) < MIN_PROJECT_ROOM
    room = max(cols - 2 - cells(setting_labels if stacked else setting_labels + labels), 0)
    header = _project_lines(UNSELECTED, pad("project", room), setting_labels, labels, stacked=stacked)
    lines = []
    for project, found in groups.items():
        arrow = SELECTED if project == view.project else UNSELECTED
        values = _counts(settings, model.auto_and_active(listings, project))
        opened = model.NO_VALUE if open_prs is None else _count(len(by_project.get(project, ())))
        counts = _counts(names, [*(_count(len(rows)) for rows in found.values()), opened])
        lines.extend(_project_lines(arrow, pad(clean(project), room), values, counts, stacked=stacked))
    focus = next((index for index, project in enumerate(groups) if project == view.project), None)
    height = len(header)
    return header, lines, None if focus is None else (focus * height, height)


def _reason(pr: OwnPr) -> str:
    return f"PR #{clean(pr.url.rstrip('/').rsplit('/', 1)[-1])}: {clean(pr.reason)}"


def _task_lines(task: Task, cols: int, now: datetime, listings: Sequence[Listing]) -> list[str]:
    entries = [f"{clean(b.who)}: {clean(b.what)} · since {clean(b.since) or '?'}" for b in task.blockers]
    if task.waiting:
        entries.append(f"waiting: {clean(task.waiting)}")
    entries += [
        f"{clean(f.when)}: {clean(f.what)}" + (" [due]" if model.is_due(f, now) else "") for f in task.followups
    ]
    entries += [_reason(pr) for pr in model.linked_prs(task, listings)]
    return _indented(entries, cols)


def _indented(entries: Iterable[str], cols: int, indent: str = DETAIL_INDENT) -> list[str]:
    return [indent + row for entry in entries for row in wrap(entry, cols - len(indent))]


def _byline(repo: str, pr: PullRequest) -> str:
    mark = " · opened" if pr.opened else ""
    return f"{clean(repo)} · {clean(pr.author)}{mark}"


def _project_view(view: ViewState, tasks: list[Task], cols: int, now: datetime, listings: Sequence[Listing]) -> Body:
    project = view.project or ""
    lines: list[str] = []
    span: tuple[int, int] | None = None
    for name, found in model.sections(tasks, now, listings).get(project, {}).items():
        if not found:
            continue
        lines.append(f"  {name} ({len(found)})")
        for row in found:
            start = len(lines)
            selected = model.row_id(row) == view.selected
            arrow = SELECTED if selected else UNSELECTED
            if isinstance(row, model.Task):
                sub = f"[{clean(row.subproject)}] " if row.subproject else ""
                lines.append(f"{arrow}   #{row.id} {sub}{clean(row.title)}")
                lines.extend(_task_lines(row, cols, now, listings))
            else:
                repo, pr = row
                lines.append(f"{arrow}   {clean(pr.title)}")
                lines.extend(_indented([_reason(pr) if isinstance(pr, model.OwnPr) else _byline(repo, pr)], cols))
            if selected:
                span = (start, len(lines) - start)
    lines.extend(
        DETAIL_INDENT + fit(f"could not read {clean(r.repo)}: {clean(r.error)}", cols - len(DETAIL_INDENT))
        for r in listings
        if r.project == project and r.error is not None
    )
    return [clean(view.project)], lines or ["no tasks"], span


def _links(
    view: ViewState, tasks: list[Task], cols: int, listings: Sequence[Listing], open_prs: OpenList | None
) -> Body:
    listed = model.links_for(model.open_by_project(open_prs, listings, tasks), view.links_project)
    errors = [
        URL_INDENT + fit(f"could not read {clean(error)}", cols - len(URL_INDENT))
        for error in (open_prs.errors if open_prs else ())
    ]
    lines = [*errors]
    span: tuple[int, int] | None = None
    for project, prs in listed.items():
        lines.append(f"  {clean(project)} ({len(prs)})")
        for pr in prs:
            start = len(lines)
            selected = pr.url == view.links_url
            lines.append(f"{SELECTED if selected else UNSELECTED}   {clean(pr.title)}")
            lines.extend(_indented([clean(pr.repo) + (" · draft" if pr.draft else "")], cols))
            lines.extend(_indented([clean(pr.url)], cols, URL_INDENT))
            if selected:
                top = 0 if start == len(errors) + 1 else start
                span = (top, len(lines) - top)
    if not listed:
        lines.append("no list from PR Sweep" if open_prs is None else "no open pull requests")
    return [], lines, span


def _entry(index: int, chosen: int, text: str) -> str:
    return f"{SELECTED if index == chosen else UNSELECTED}   {text}"


def _detail(view: ViewState, task: Task, cols: int, now: datetime, listings: Sequence[Listing]) -> Body:
    lines = [f"#{task.id} {clean(task.title)}", f"{model.project_label(task)}  {clean(task.status)}"]
    if task.waiting:
        lines.append(f"waiting: {clean(task.waiting)}")
    if task.plan:
        lines.append(f"plan: {clean(task.plan)}")
    lines.extend(_indented([_reason(pr) for pr in model.linked_prs(task, listings)], cols))
    for link in task.links:
        label = f"  {clean(link.label)}" if link.label else ""
        target = f"{clean(link.url)}{label}"
        first = wrap(target, cols - len(LINK_PREFIX))[0]
        lines.append(LINK_PREFIX + first)
        if target[len(first) :].strip():
            lines.extend(wrap(target[len(first) :].lstrip(), cols))
    entries = [f"{b.id}  {clean(b.who)}: {clean(b.what)}  since {clean(b.since) or '?'}" for b in task.blockers]
    entries += [
        f"{f.id}  {clean(f.when)}  {clean(f.what)}" + ("  [due]" if model.is_due(f, now) else "")
        for f in task.followups
    ]
    chosen = min(view.detail_index, len(entries) - 1)
    focus = len(lines) + chosen if entries else None
    lines.extend(_entry(index, chosen, text) for index, text in enumerate(entries))
    return [], lines, None if focus is None else (focus, 1)


def _pr_detail(repo: str, pr: PullRequest | OwnPr, cols: int, now: datetime) -> Body:
    if isinstance(pr, model.OwnPr):
        about = [clean(repo), _reason(pr)]
    else:
        days = max((now - pr.committed_at).days, 0)
        about = [_byline(repo, pr), f"newest commit {days} day{'' if days == 1 else 's'} ago"]
    return [], _indented([clean(pr.title), *about, clean(pr.url)], cols), None


def _focus(span: tuple[int, int] | None, height: int) -> int | None:
    if span is None:
        return None
    start, length = span
    return start + length // 2 if length <= height else start


def _window(lines: list[str], focus: int | None, height: int, step: int) -> list[str]:
    if height <= 0:
        return []
    start = 0
    if focus is not None and len(lines) > height:
        start = max(0, min(focus - height // 2, len(lines) - height))
        start += -start % step
    return lines[start : start + height]


def _last_row(view: ViewState, cols: int) -> str:
    if view.prompt is None:
        return clean(view.status)
    prompt = fit(clean(view.prompt), cols)
    room = cols - cells(prompt)
    return prompt + tail(clean(view.prompt_text), room)


def frame(  # noqa: PLR0913, PLR0917
    view: ViewState,
    tasks: list[Task],
    cols: int,
    rows: int,
    now: datetime,
    listings: Sequence[Listing] = (),
    projects: Sequence[str] = (),
    open_prs: OpenList | None = None,
) -> list[str]:
    needs = _needs_you_line(model.count(tasks, now, listings))
    opened = view.project_open and view.detail
    task = next((t for t in tasks if t.id == view.selected), None) if opened else None
    found = model.find_pr(listings, view.project, view.selected) if opened else None
    step = 1
    if view.links:
        fixed, lines, span = _links(view, tasks, cols, listings, open_prs)
    elif task:
        fixed, lines, span = _detail(view, task, cols, now, listings)
    elif found:
        fixed, lines, span = _pr_detail(*found, cols, now)
    elif view.project_open:
        fixed, lines, span = _project_view(view, tasks, cols, now, listings)
    else:
        fixed, lines, span = _overview(view, tasks, cols, now, listings, projects, open_prs)
        step = span[1] if span else 1
    height = max(rows - 2, 0)
    room = max(height - len(fixed), 0)
    body = [*fixed, *_window(lines, _focus(span, room), room, step)][:height]
    out = [needs, *body, *[""] * (height - len(body)), _last_row(view, cols)]
    return [pad(row, cols) for row in out[:rows]]
