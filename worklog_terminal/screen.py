from __future__ import annotations

from typing import TYPE_CHECKING

from worklog_terminal import model
from worklog_terminal.text import cells, clean, fit, pad, tail

if TYPE_CHECKING:
    from datetime import datetime

    from worklog_terminal.model import Task, ViewState

STATUS_ORDER = ("todo", "ongoing", "pending", "followup")
SELECTED = ">"
UNSELECTED = " "


def _needs_you_line(count: int) -> str:
    if count == 0:
        return "nothing needs you"
    return f"{count} needs you" if count == 1 else f"{count} need you"


def _status_rank(status: str) -> tuple[int, str]:
    return (STATUS_ORDER.index(status), "") if status in STATUS_ORDER else (len(STATUS_ORDER), status)


def _project_label(task: Task) -> str:
    project = clean(task.project)
    return f"{project}/{clean(task.subproject)}" if task.subproject else project


def _markers(task: Task, now: datetime) -> str:
    found = []
    if task.blockers:
        found.append("blocked")
    if task.waiting:
        found.append("waiting")
    if any(model.is_due(followup, now) for followup in task.followups):
        found.append("due")
    return "".join(f"[{name}] " for name in found)


def _task_row(task: Task, arrow: str, now: datetime) -> str:
    return f"{arrow}   #{task.id} {_markers(task, now)}{clean(task.title)}"


def ordered(view: ViewState, tasks: list[Task], now: datetime) -> list[Task]:
    shown = [task for task in tasks if model.needs_you(task, now)] if view.needs_you_only else tasks
    return sorted(shown, key=lambda t: (_project_label(t).casefold(), _status_rank(t.status), t.id))


def _list_lines(view: ViewState, tasks: list[Task], now: datetime) -> tuple[list[str], int | None]:
    shown = ordered(view, tasks, now)
    if not shown:
        return ["no tasks"], None
    lines: list[str] = []
    focus: int | None = None
    last_project: str | None = None
    last_status: str | None = None
    for task in shown:
        label = _project_label(task)
        if label != last_project:
            lines.append(label)
            last_project, last_status = label, None
        if task.status != last_status:
            lines.append(f"  {clean(task.status)}")
            last_status = task.status
        if task.id == view.selected:
            focus = len(lines)
        lines.append(_task_row(task, SELECTED if task.id == view.selected else UNSELECTED, now))
    return lines, focus


def _entry(index: int, chosen: int, text: str) -> str:
    return f"{SELECTED if index == chosen else UNSELECTED}   {text}"


def _detail_lines(view: ViewState, task: Task, now: datetime) -> tuple[list[str], int | None]:
    lines = [f"#{task.id} {clean(task.title)}", f"{_project_label(task)}  {clean(task.status)}"]
    if task.waiting:
        lines.append(f"waiting: {clean(task.waiting)}")
    if task.plan:
        lines.append(f"plan: {clean(task.plan)}")
    for link in task.links:
        label = f"  {clean(link.label)}" if link.label else ""
        lines.append(f"link: {clean(link.url)}{label}")
    entries = [f"{b.id}  {clean(b.who)}: {clean(b.what)}  since {clean(b.since) or '?'}" for b in task.blockers]
    entries += [
        f"{f.id}  {clean(f.when)}  {clean(f.what)}" + ("  [due]" if model.is_due(f, now) else "")
        for f in task.followups
    ]
    chosen = min(view.detail_index, len(entries) - 1)
    focus = len(lines) + chosen if entries else None
    lines.extend(_entry(index, chosen, text) for index, text in enumerate(entries))
    return lines, focus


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
    if view.needs_you_only and not view.detail:
        needs += "  (only these)"
    task = next((t for t in tasks if t.id == view.selected), None) if view.detail else None
    lines, focus = _detail_lines(view, task, now) if task else _list_lines(view, tasks, now)
    body = _window(lines, focus, rows - 2)
    out = [needs, *body, *[""] * (rows - 2 - len(body)), _last_row(view, cols)]
    return [pad(row, cols) for row in out[:rows]]
