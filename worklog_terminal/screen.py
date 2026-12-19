from __future__ import annotations

from typing import TYPE_CHECKING

from worklog_terminal import model
from worklog_terminal.text import cells, clean, fit, pad, tail, wrap

if TYPE_CHECKING:
    from datetime import datetime

    from worklog_terminal.model import Task, ViewState

SELECTED = ">"
UNSELECTED = " "
DETAIL_INDENT = "      "
LINK_PREFIX = "link: "

Body = tuple[list[str], list[str], tuple[int, int] | None]


def _needs_you_line(count: int) -> str:
    if count == 0:
        return "nothing needs you"
    return f"{count} needs you" if count == 1 else f"{count} need you"


def _counts(values: list[str]) -> str:
    return "".join(f" {value:>{len(name)}}" for name, value in zip(model.BUCKETS, values, strict=True))


def _overview(view: ViewState, tasks: list[Task], cols: int, now: datetime) -> Body:
    groups = model.grouped(tasks, now)
    if not groups:
        return [], ["no tasks"], None
    room = max(cols - 2 - cells(_counts(list(model.BUCKETS))), 0)
    header = f"{UNSELECTED} {pad('project', room)}{_counts(list(model.BUCKETS))}"
    lines = [
        f"{SELECTED if project == view.project else UNSELECTED} {pad(clean(project), room)}"
        f"{_counts([str(len(found)) if found else '·' for found in buckets.values()])}"
        for project, buckets in groups.items()
    ]
    focus = next((index for index, project in enumerate(groups) if project == view.project), None)
    return [header], lines, None if focus is None else (focus, 1)


def _task_lines(task: Task, cols: int, now: datetime) -> list[str]:
    entries = [f"{clean(b.who)}: {clean(b.what)} · since {clean(b.since) or '?'}" for b in task.blockers]
    if task.waiting:
        entries.append(f"waiting: {clean(task.waiting)}")
    entries += [
        f"{clean(f.when)}: {clean(f.what)}" + (" [due]" if model.is_due(f, now) else "") for f in task.followups
    ]
    return [DETAIL_INDENT + row for entry in entries for row in wrap(entry, cols - len(DETAIL_INDENT))]


def _project_view(view: ViewState, tasks: list[Task], cols: int, now: datetime) -> Body:
    buckets = model.grouped(tasks, now).get(view.project or "", {})
    lines: list[str] = []
    span: tuple[int, int] | None = None
    for name in model.BUCKETS:
        found = buckets.get(name, [])
        if not found:
            continue
        lines.append(f"  {name} ({len(found)})")
        for task in found:
            start = len(lines)
            sub = f"[{clean(task.subproject)}] " if task.subproject else ""
            arrow = SELECTED if task.id == view.selected else UNSELECTED
            lines.append(f"{arrow}   #{task.id} {sub}{clean(task.title)}")
            lines.extend(_task_lines(task, cols, now))
            if task.id == view.selected:
                span = (start, len(lines) - start)
    return [clean(view.project)], lines or ["no tasks"], span


def _entry(index: int, chosen: int, text: str) -> str:
    return f"{SELECTED if index == chosen else UNSELECTED}   {text}"


def _detail_lines(view: ViewState, task: Task, cols: int, now: datetime) -> tuple[list[str], int | None]:
    lines = [f"#{task.id} {clean(task.title)}", f"{model.project_label(task)}  {clean(task.status)}"]
    if task.waiting:
        lines.append(f"waiting: {clean(task.waiting)}")
    if task.plan:
        lines.append(f"plan: {clean(task.plan)}")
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
    return lines, focus


def _detail(view: ViewState, task: Task, cols: int, now: datetime) -> Body:
    lines, focus = _detail_lines(view, task, cols, now)
    return [], lines, None if focus is None else (focus, 1)


def _focus(span: tuple[int, int] | None, height: int) -> int | None:
    if span is None:
        return None
    start, length = span
    return start + length // 2 if length <= height else start


def _window(lines: list[str], focus: int | None, height: int) -> list[str]:
    if height <= 0:
        return []
    start = 0
    if focus is not None and len(lines) > height:
        start = max(0, min(focus - height // 2, len(lines) - height))
    return lines[start : start + height]


def _last_row(view: ViewState, cols: int) -> str:
    if view.prompt is None:
        return clean(view.status)
    prompt = fit(clean(view.prompt), cols)
    room = cols - cells(prompt)
    return prompt + tail(clean(view.prompt_text), room)


def frame(view: ViewState, tasks: list[Task], cols: int, rows: int, now: datetime) -> list[str]:
    needs = _needs_you_line(model.count(tasks, now))
    task = next((t for t in tasks if t.id == view.selected), None) if view.project_open and view.detail else None
    if task:
        fixed, lines, span = _detail(view, task, cols, now)
    elif view.project_open:
        fixed, lines, span = _project_view(view, tasks, cols, now)
    else:
        fixed, lines, span = _overview(view, tasks, cols, now)
    height = max(rows - 2, 0)
    room = max(height - len(fixed), 0)
    body = [*fixed, *_window(lines, _focus(span, room), room)][:height]
    out = [needs, *body, *[""] * (height - len(body)), _last_row(view, cols)]
    return [pad(row, cols) for row in out[:rows]]
