from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING

from worklog_terminal import model, screen
from worklog_terminal.model import ParseError, Project, Task, ViewState

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from worklog_terminal.tasks_cli import Outcome

LIST = ["list", "--json"]
GATES = {"d": ("todo",), "w": ("todo", "followup")}
MOVES = {"j": 1, "down": 1, "k": -1, "up": -1}


def _refusal(key: str, status: str) -> str | None:
    return None if status in GATES[key] else f"{key} doesn't apply to {status} tasks"


def _label(project: Project) -> str:
    return f"{project.project}/{project.subproject}" if project.subproject else project.project


def _entries(task: Task) -> list[tuple[str, int]]:
    return [("blocker", b.id) for b in task.blockers] + [("followup", f.id) for f in task.followups]


def _unreadable(reason: object) -> str:
    return f"worklog unreadable: {reason}"


class App:
    def __init__(self, run: Callable[[list[str]], Outcome], now: Callable[[], datetime]) -> None:
        self.view = ViewState()
        self._run = run
        self._now = now
        self._tasks: list[Task] = []
        self._handler: Callable[[str], None] | None = None
        self._read_error = ""
        self._commands: dict[str, Callable[[], None]] = {
            "enter": self._open,
            "esc": self._close,
            "n": self._toggle_needs_you,
            "r": self.reload,
            "d": self._ask_done,
            "w": self._ask_waiting,
            "f": self._ask_follow_done,
            "u": self._ask_unblock,
            "a": self._ask_project,
        }

    @property
    def tasks(self) -> list[Task]:
        return self._tasks

    def key(self, k: str) -> None:
        if self._handler is not None:
            self._handler(k)
        elif k in MOVES:
            self._move(MOVES[k])
        elif k in self._commands:
            self._commands[k]()

    def reload(self) -> None:
        self._load()

    def _set(self, **changes: object) -> None:
        self.view = replace(self.view, **changes)  # type: ignore[arg-type]

    def _load(self) -> bool:
        outcome = self._run(LIST)
        parsed = model.parse_tasks(outcome.stdout) if outcome.ok else None
        if not outcome.ok:
            self._fail_read(outcome.error)
        elif isinstance(parsed, ParseError):
            self._fail_read(_unreadable(parsed))
        elif parsed is not None:
            self._accept(parsed)
        return outcome.ok and parsed is not None and not isinstance(parsed, ParseError)

    def _fail_read(self, message: str) -> None:
        self._read_error = message
        self._set(status=message)

    def _accept(self, tasks: list[Task]) -> None:
        ids = self._ids()
        position = ids.index(self.view.selected) if self.view.selected in ids else 0
        self._tasks = tasks
        if self.view.status == self._read_error:
            self._set(status="")
        self._read_error = ""
        task = self._selected_task()
        if self.view.detail and task is not None:
            last = max(len(_entries(task)) - 1, 0)
            self._set(detail_index=min(self.view.detail_index, last))
            return
        self._set(detail=False)
        self._reselect(position)

    def _ids(self) -> list[int]:
        return [task.id for task in screen.ordered(self.view, self._tasks, self._now())]

    def _reselect(self, position: int = 0) -> None:
        ids = self._ids()
        if self.view.selected in ids:
            return
        self._set(selected=ids[min(position, len(ids) - 1)] if ids else None)

    def _selected_task(self) -> Task | None:
        return next((task for task in self._tasks if task.id == self.view.selected), None)

    def _move(self, delta: int) -> None:
        if self.view.detail:
            task = self._selected_task()
            last = max(len(_entries(task)) - 1, 0) if task else 0
            self._set(detail_index=min(max(self.view.detail_index + delta, 0), last))
            return
        ids = self._ids()
        if ids:
            at = ids.index(self.view.selected) if self.view.selected in ids else -1
            self._set(selected=ids[min(max(at + delta, 0), len(ids) - 1)])

    def _open(self) -> None:
        if self._selected_task() is not None:
            self._set(detail=True, detail_index=0)

    def _close(self) -> None:
        self._set(detail=False)

    def _toggle_needs_you(self) -> None:
        if not self.view.detail:
            self._set(needs_you_only=not self.view.needs_you_only)
            self._reselect()

    def _close_prompt(self) -> None:
        self._handler = None
        self._set(prompt=None, prompt_text="")

    def _confirm(self, label: str, action: Callable[[], None]) -> None:
        self._set(prompt=label, prompt_text="")
        self._handler = lambda k: self._answer(k, action)

    def _answer(self, k: str, action: Callable[[], None]) -> None:
        self._close_prompt()
        if k == "y":
            action()

    def _text_prompt(self, label: str, initial: str, submit: Callable[[str], None]) -> None:
        self._set(prompt=label, prompt_text=initial)
        self._handler = lambda k: self._edit(k, submit)

    def _edit(self, k: str, submit: Callable[[str], None]) -> None:
        text = self.view.prompt_text
        if k == "esc":
            self._close_prompt()
        elif k == "enter":
            self._close_prompt()
            submit(text)
        elif k == "backspace":
            self._set(prompt_text=text[:-1])
        elif len(k) == 1:
            self._set(prompt_text=text + k)

    def _gated(self, key: str) -> Task | None:
        task = self._selected_task()
        refusal = _refusal(key, task.status) if task else None
        if refusal:
            self._set(status=refusal)
            return None
        return task

    def _recheck(self, key: str, task_id: int) -> bool:
        outcome = self._run(["show", str(task_id), "--json"])
        if not outcome.ok:
            self._set(status=outcome.error)
            return False
        try:
            parsed = model.parse_tasks(json.dumps([json.loads(outcome.stdout)]))
        except json.JSONDecodeError as error:
            parsed = ParseError(f"not json: {error}")
        if isinstance(parsed, ParseError) or not parsed:
            self._set(status=_unreadable(parsed if isinstance(parsed, ParseError) else "empty reply"))
            return False
        refusal = _refusal(key, parsed[0].status)
        if refusal:
            self._set(status=refusal)
        return refusal is None

    def _write(self, argv: list[str]) -> bool:
        outcome = self._run(argv)
        if not outcome.ok:
            self._set(status=outcome.error)
        return outcome.ok

    def _finish(self, task_id: int) -> None:
        if not self._load():
            return
        found = next((task for task in self._tasks if task.id == task_id), None)
        if found is None:
            self._set(status=f"#{task_id} removed", detail=False)
        else:
            self._set(status=f"#{task_id} is now {found.status}")

    def _ask_done(self) -> None:
        task = self._gated("d")
        if task is not None:
            self._confirm(f"done #{task.id}? y/n", lambda: self._done(task.id))

    def _done(self, task_id: int) -> None:
        if self._recheck("d", task_id) and self._write(["done", str(task_id)]):
            self._finish(task_id)

    def _ask_waiting(self) -> None:
        task = self._gated("w")
        if task is not None:
            self._text_prompt(
                f"waiting #{task.id}: ", task.waiting or "", lambda text: self._set_waiting(task.id, text)
            )

    def _set_waiting(self, task_id: int, text: str) -> None:
        if self._recheck("w", task_id) and self._write(["set", str(task_id), f"--waiting={text}"]):
            self._finish(task_id)

    def _picked(self, kind: str) -> tuple[Task, int] | None:
        task = self._selected_task()
        entries = _entries(task) if task and self.view.detail else []
        if task is None or not entries:
            self._set(status=f"open a task with a {kind} first")
            return None
        found_kind, entry_id = entries[min(self.view.detail_index, len(entries) - 1)]
        if found_kind != kind:
            self._set(status=f"select a {kind} first")
            return None
        return task, entry_id

    def _ask_follow_done(self) -> None:
        picked = self._picked("followup")
        if picked is None:
            return
        task, followup_id = picked
        last = task.status == "followup" and len(task.followups) == 1
        label = f"follow-done #{followup_id}? y/n" + (" (deletes the task)" if last else "")
        self._confirm(label, lambda: self._remove(["follow-done", str(followup_id)], task.id))

    def _ask_unblock(self) -> None:
        picked = self._picked("blocker")
        if picked is not None:
            task, blocker_id = picked
            self._confirm(f"unblock #{blocker_id}? y/n", lambda: self._remove(["unblock", str(blocker_id)], task.id))

    def _remove(self, argv: list[str], task_id: int) -> None:
        if self._write(argv):
            self._finish(task_id)

    def _ask_project(self) -> None:
        outcome = self._run(["projects", "--json"])
        if not outcome.ok:
            self._set(status=outcome.error)
            return
        projects = model.parse_projects(outcome.stdout)
        if isinstance(projects, ParseError):
            self._set(status=_unreadable(projects))
        elif not projects:
            self._set(status="no projects")
        else:
            self._pick_project(projects, 0)

    def _pick_project(self, projects: list[Project], index: int) -> None:
        self._set(prompt="project: ", prompt_text=_label(projects[index]))
        self._handler = lambda k: self._pick(k, projects, index)

    def _pick(self, k: str, projects: list[Project], index: int) -> None:
        if k == "esc":
            self._close_prompt()
        elif k in ("up", "down"):
            self._pick_project(projects, (index + (1 if k == "down" else -1)) % len(projects))
        elif k == "enter":
            project = projects[index]
            self._text_prompt(f"title in {_label(project)}: ", "", lambda title: self._add(project, title))

    def _add(self, project: Project, text: str) -> None:
        title = text.strip()
        if not title:
            self._set(status="title is empty")
        elif any(t.project == project.project and t.title == title for t in self._tasks):
            self._set(status=f"{title} already exists in {project.project}")
        else:
            argv = ["add", f"--project={project.project}"]
            if project.subproject:
                argv.append(f"--subproject={project.subproject}")
            if self._write([*argv, "--status=todo", f"--title={title}"]) and self._load():
                self._set(status=f"added {title}")
