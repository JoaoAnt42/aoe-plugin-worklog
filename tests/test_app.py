import copy
import itertools
import json
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tests.builders import DASH, column_values, draw, open_pr, own_pr, repo
from worklog_terminal import model, screen
from worklog_terminal.app import App
from worklog_terminal.tasks_cli import Outcome

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
READS = ("list", "show", "projects")
LIST = ["list", "--json"]
PROJECTS_CALL = ["projects", "--json"]
OPENING = [LIST, PROJECTS_CALL]


def make_task(task_id: int, project: str, status: str, **overrides: object) -> dict:
    fields: dict = {
        "id": task_id,
        "project": project,
        "subproject": None,
        "status": status,
        "title": f"title {task_id}",
        "waiting": None,
        "plan": None,
        "links": [],
        "blockers": [],
        "followups": [],
    }
    fields.update(overrides)
    return fields


def followup(followup_id: int) -> dict:
    return {"id": followup_id, "when": "2026-12-30", "what": f"check {followup_id}"}


TASKS = [
    make_task(1, "Acme", "todo"),
    make_task(
        2,
        "Acme",
        "ongoing",
        blockers=[{"id": 21, "who": "Ana", "what": "review", "since": "2026-12-01"}],
        followups=[followup(22)],
    ),
    make_task(3, "Acme", "pending"),
    make_task(4, "Acme", "followup", waiting="Ana", followups=[followup(41)]),
    make_task(5, "Zeta", "todo", followups=[followup(50)]),
    make_task(6, "Zeta", "followup", followups=[followup(61), followup(62)]),
]

PROJECTS = [
    {"project": "Acme", "subproject": "", "profile": "acme"},
    {"project": "Acme", "subproject": "web", "profile": "acme"},
    {"project": "Zeta", "subproject": "", "profile": "zeta"},
]


class FakeTasks:
    def __init__(self) -> None:
        self.tasks = {t["id"]: copy.deepcopy(t) for t in TASKS}
        self.projects = copy.deepcopy(PROJECTS)
        self.calls: list[list[str]] = []
        self.failing: dict[str, str] = {}
        self.raw: dict[str, str] = {}

    @property
    def writes(self) -> list[list[str]]:
        return [call for call in self.calls if call[0] not in READS]

    def __call__(self, argv: list[str]) -> Outcome:
        self.calls.append(list(argv))
        command = argv[0]
        if command in self.failing:
            return Outcome(ok=False, stdout="", error=self.failing[command])
        if command in self.raw:
            return Outcome(ok=True, stdout=self.raw[command], error="")
        if command == "list":
            return self.ok(json.dumps(list(reversed(self.tasks.values()))))
        if command == "show":
            found = self.tasks.get(int(argv[1]))
            if found is None:
                return Outcome(ok=False, stdout="", error="tasks: no such task")
            return self.ok(json.dumps(found))
        if command == "projects":
            return self.ok(json.dumps(self.projects))
        self.apply(argv)
        return self.ok("")

    @staticmethod
    def ok(stdout: str) -> Outcome:
        return Outcome(ok=True, stdout=stdout, error="")

    def apply(self, argv: list[str]) -> None:
        command, args = argv[0], argv[1:]
        if command == "done":
            found = self.tasks[int(args[0])]
            if found["followups"]:
                found["status"] = "followup"
            else:
                del self.tasks[found["id"]]
        elif command == "follow-done":
            self.drop_child("followups", int(args[0]))
        elif command == "unblock":
            self.drop_child("blockers", int(args[0]))
        elif command == "set":
            self.tasks[int(args[0])]["waiting"] = args[1].removeprefix("--waiting=") or None
        elif command == "add":
            options = dict(arg.removeprefix("--").split("=", 1) for arg in args)
            self.tasks[100] = make_task(
                100,
                options["project"],
                options["status"],
                title=options["title"],
                subproject=options.get("subproject"),
            )

    def drop_child(self, field: str, child_id: int) -> None:
        for found in list(self.tasks.values()):
            children = [c for c in found[field] if c["id"] != child_id]
            if len(children) == len(found[field]):
                continue
            found[field] = children
            if found["status"] == "followup" and not found["followups"]:
                del self.tasks[found["id"]]


def session(
    session_id: str,
    profile: str = "acme",
    *,
    title: str | None = None,
    state: str = "live",
    created_at: str = "2026-12-18T09:00:00Z",
) -> dict:
    return {
        "id": session_id,
        "title": title or f"tasks-{profile}",
        "state": state,
        "profile": profile,
        "created_at": created_at,
        "tool": "claude",
    }


class FakeAoe:
    def __init__(self) -> None:
        self.sessions: list[dict] = []
        self.calls: list[list[str]] = []
        self.failing: dict[str, str] = {}
        self.raw: dict[str, str] = {}

    def __call__(self, argv: list[str]) -> Outcome:
        self.calls.append(list(argv))
        command = argv[0]
        if command in self.failing:
            return Outcome(ok=False, stdout="", error=self.failing[command])
        if command in self.raw:
            return Outcome(ok=True, stdout=self.raw[command], error="")
        if command == "list":
            return Outcome(ok=True, stdout=json.dumps(self.sessions), error="")
        return Outcome(ok=True, stdout="", error="")


class FakeChild:
    def __init__(self) -> None:
        self.code: int | None = None
        self.error = ""

    def poll(self) -> int | None:
        return self.code

    def last_error(self) -> str:
        return self.error


class FakeSpawn:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.children: list[FakeChild] = []
        self.raises: OSError | None = None

    def __call__(self, argv: list[str]) -> FakeChild:
        self.calls.append(list(argv))
        if self.raises is not None:
            raise self.raises
        self.children.append(FakeChild())
        return self.children[-1]


def press(app: App, *keys: str) -> None:
    for key in keys:
        app.key(key)


def open_app(fake: FakeTasks, aoe: FakeAoe | None = None, spawn: FakeSpawn | None = None) -> App:
    app = App(run=fake, now=lambda: NOW, run_aoe=aoe or FakeAoe(), spawn=spawn or FakeSpawn())
    app.reload()
    return app


def start(fake: FakeTasks, task_id: int, *keys: str, aoe: FakeAoe | None = None, spawn: FakeSpawn | None = None) -> App:
    app = open_app(fake, aoe, spawn)
    project = next(t.project for t in app.tasks if t.id == task_id)
    groups = model.grouped(app.tasks, NOW)
    order = [t.id for bucket in model.BUCKETS for t in groups[project][bucket]]
    press(app, *["j"] * list(groups).index(project), "enter", *["j"] * order.index(task_id))
    assert app.view.project == project
    assert app.view.selected == task_id
    press(app, *keys)
    return app


LEVELS = ["overview", "project", "detail"]


def reach(fake: FakeTasks, level: str) -> App:
    app = open_app(fake) if level == "overview" else start(fake, 2, *(("enter",) if level == "detail" else ()))
    assert (app.view.project, app.view.project_open, app.view.detail) == (
        "Acme",
        level != "overview",
        level == "detail",
    )
    return app


def test_reload_reads_the_list_and_the_projects_and_opens_the_overview_on_the_first_project() -> None:
    fake = FakeTasks()
    app = open_app(fake)
    assert sorted(fake.calls) == OPENING
    assert app.view.project == "Acme"
    assert app.view.project_open is False
    assert app.view.detail is False


@pytest.mark.parametrize(("forward", "backward"), [("j", "k"), ("down", "up")])
def test_selection_walks_project_rows_in_the_overview(forward: str, backward: str) -> None:
    app = open_app(FakeTasks())
    app.key(forward)
    assert app.view.project == "Zeta"
    app.key(backward)
    assert app.view.project == "Acme"
    assert app.view.project_open is False


@pytest.mark.parametrize(("forward", "backward"), [("j", "k"), ("down", "up")])
def test_selection_walks_task_rows_in_bucket_order_in_the_project_view(forward: str, backward: str) -> None:
    app = open_app(FakeTasks())
    app.key("enter")
    seen_forward = [app.view.selected]
    for _ in range(3):
        app.key(forward)
        seen_forward.append(app.view.selected)
    seen_backward = []
    for _ in range(3):
        app.key(backward)
        seen_backward.append(app.view.selected)
    assert seen_forward == [4, 1, 2, 3]
    assert seen_backward == [2, 1, 4]
    assert app.view.project == "Acme"
    assert app.view.detail is False


@pytest.mark.parametrize(("moves", "project", "first"), [(0, "Acme", 4), (1, "Zeta", 5)])
def test_enter_on_a_project_opens_its_project_view_on_its_first_task(moves: int, project: str, first: int) -> None:
    app = open_app(FakeTasks())
    press(app, *["j"] * moves, "enter")
    assert app.view.project_open is True
    assert app.view.project == project
    assert app.view.selected == first
    assert app.view.detail is False


@pytest.mark.parametrize(("task_id", "project"), [(2, "Acme"), (6, "Zeta")])
def test_enter_opens_detail_and_esc_walks_back_up_a_level_at_a_time(task_id: int, project: str) -> None:
    app = start(FakeTasks(), task_id, "enter")
    assert app.view.detail is True
    assert app.view.selected == task_id
    app.key("esc")
    assert (app.view.detail, app.view.project_open) == (False, True)
    assert (app.view.project, app.view.selected) == (project, task_id)
    app.key("esc")
    assert (app.view.project_open, app.view.project) == (False, project)
    before = app.view
    app.key("esc")
    assert app.view == before


def test_enter_in_the_detail_reopens_it_on_the_first_entry() -> None:
    app = start(FakeTasks(), 2, "enter", "j", "enter")
    assert app.view.detail is True
    assert app.view.detail_index == 0
    assert app.view.selected == 2


def test_detail_selection_moves_over_blockers_then_followups() -> None:
    app = start(FakeTasks(), 2, "enter")
    assert app.view.detail_index == 0
    app.key("j")
    assert app.view.detail_index == 1
    app.key("k")
    assert app.view.detail_index == 0
    assert app.view.selected == 2


@pytest.mark.parametrize("level", LEVELS)
def test_n_runs_nothing_and_changes_no_view_state(level: str) -> None:
    fake = FakeTasks()
    app = reach(fake, level)
    before = app.view
    app.key("n")
    assert app.view == before
    assert sorted(fake.calls) == OPENING


@pytest.mark.parametrize(
    ("key", "status"),
    [
        ("d", "select a task first"),
        ("w", "select a task first"),
        ("c", "select a task first"),
        ("f", "open a task with a followup first"),
        ("u", "open a task with a blocker first"),
    ],
)
def test_task_keys_in_the_overview_run_nothing_and_say_what_is_missing(key: str, status: str) -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    app = open_app(fake, aoe, spawn)
    assert app.view.project_open is False
    app.key(key)
    assert app.view.status == status
    assert app.view.prompt is None
    assert sorted(fake.calls) == OPENING
    assert aoe.calls == []
    assert spawn.calls == []


@pytest.mark.parametrize(
    ("key", "status"), [("f", "open a task with a followup first"), ("u", "open a task with a blocker first")]
)
def test_f_and_u_in_the_project_view_ask_to_open_a_task(key: str, status: str) -> None:
    fake = FakeTasks()
    app = start(fake, 2, key)
    assert app.view.status == status
    assert app.view.prompt is None
    assert fake.writes == []


def test_r_reloads_the_list() -> None:
    fake = FakeTasks()
    app = open_app(fake)
    app.key("r")
    assert sorted(fake.calls[2:]) == OPENING


def test_d_on_todo_asks_before_running_anything() -> None:
    fake = FakeTasks()
    app = start(fake, 1, "d")
    assert app.view.prompt is not None
    assert sorted(fake.calls) == OPENING


@pytest.mark.parametrize(
    ("task_id", "expected_status"),
    [(1, "#1 removed"), (5, "#5 is now followup")],
)
def test_d_confirmed_rereads_then_marks_done_then_reloads(task_id: int, expected_status: str) -> None:
    fake = FakeTasks()
    app = start(fake, task_id, "d", "y")
    assert fake.calls[2:] == [["show", str(task_id), "--json"], ["done", str(task_id)], LIST]
    assert app.view.status == expected_status
    assert app.view.prompt is None


def test_d_from_the_detail_view_acts_on_the_open_task_and_closes_it_when_removed() -> None:
    fake = FakeTasks()
    app = start(fake, 1, "enter", "d", "y")
    assert fake.writes == [["done", "1"]]
    assert app.view.status == "#1 removed"
    assert app.view.detail is False


@pytest.mark.parametrize(("task_id", "status"), [(2, "ongoing"), (3, "pending"), (4, "followup")])
def test_d_on_other_statuses_runs_nothing(task_id: int, status: str) -> None:
    fake = FakeTasks()
    app = start(fake, task_id, "d")
    assert app.view.status == f"d doesn't apply to {status} tasks"
    assert app.view.prompt is None
    assert fake.writes == []


def test_d_after_the_task_changed_status_runs_nothing() -> None:
    fake = FakeTasks()
    app = start(fake, 1, "d")
    fake.tasks[1]["status"] = "ongoing"
    app.key("y")
    assert fake.writes == []
    assert app.view.status == "d doesn't apply to ongoing tasks"
    assert app.view.prompt is None


def test_f_confirmed_runs_follow_done_on_the_selected_followup() -> None:
    fake = FakeTasks()
    app = start(fake, 2, "enter", "j", "f")
    assert app.view.prompt is not None
    assert fake.writes == []
    app.key("y")
    assert fake.writes == [["follow-done", "22"]]
    assert app.view.status == "#2 is now ongoing"
    assert app.view.prompt is None


def test_f_on_the_last_followup_of_a_followup_task_removes_it_and_closes_the_detail() -> None:
    fake = FakeTasks()
    app = start(fake, 4, "enter", "f", "y")
    assert fake.writes == [["follow-done", "41"]]
    assert app.view.status == "#4 removed"
    assert app.view.detail is False


@pytest.mark.parametrize(
    ("task_id", "keys", "mentions_delete"),
    [
        (4, ("enter", "f"), True),
        (6, ("enter", "f"), False),
        (2, ("enter", "j", "f"), False),
    ],
)
def test_f_prompt_mentions_deletion_only_for_the_last_followup_of_a_followup_task(
    task_id: int, keys: tuple[str, ...], mentions_delete: bool
) -> None:
    app = start(FakeTasks(), task_id, *keys)
    assert app.view.prompt is not None
    assert ("delete" in app.view.prompt.lower()) is mentions_delete


def test_u_confirmed_runs_unblock_on_the_selected_blocker() -> None:
    fake = FakeTasks()
    app = start(fake, 2, "enter", "u")
    assert app.view.prompt is not None
    assert fake.writes == []
    app.key("y")
    assert fake.writes == [["unblock", "21"]]
    assert app.view.status == "#2 is now ongoing"


@pytest.mark.parametrize("answer", ["n", "esc", "enter", "x"])
@pytest.mark.parametrize(
    ("task_id", "opener"),
    [(1, ("d",)), (2, ("enter", "j", "f")), (2, ("enter", "u"))],
)
def test_any_key_but_y_cancels_a_confirmation(task_id: int, opener: tuple[str, ...], answer: str) -> None:
    fake = FakeTasks()
    app = start(fake, task_id, *opener)
    assert app.view.prompt is not None
    app.key(answer)
    assert app.view.prompt is None
    assert fake.writes == []


@pytest.mark.parametrize(("task_id", "expected_waiting"), [(1, ""), (4, "Ana")])
def test_w_on_todo_and_followup_opens_a_prompt_filled_with_the_waiting(task_id: int, expected_waiting: str) -> None:
    fake = FakeTasks()
    app = start(fake, task_id, "w")
    assert app.view.prompt is not None
    assert app.view.prompt_text == expected_waiting
    assert fake.writes == []


def test_w_enter_on_a_followup_task_saves_the_unchanged_text() -> None:
    fake = FakeTasks()
    start(fake, 4, "w", "enter")
    assert fake.writes == [["set", "4", "--waiting=Ana"]]


@pytest.mark.parametrize(
    ("typed", "expected_arg"),
    [
        ((), "--waiting="),
        (("a", "b", "backspace", "j"), "--waiting=aj"),
        (("-", "x"), "--waiting=-x"),
    ],
)
def test_w_enter_rereads_then_sets_the_typed_text(typed: tuple[str, ...], expected_arg: str) -> None:
    fake = FakeTasks()
    app = start(fake, 1, "w", *typed)
    app.key("enter")
    assert fake.calls[2:4] == [["show", "1", "--json"], ["set", "1", expected_arg]]
    assert app.view.prompt is None


def test_w_prompt_text_follows_typing_and_backspace() -> None:
    app = start(FakeTasks(), 4, "w", "j", "-")
    assert app.view.prompt_text == "Anaj-"
    app.key("backspace")
    assert app.view.prompt_text == "Anaj"


def test_w_esc_cancels_without_writing() -> None:
    fake = FakeTasks()
    app = start(fake, 1, "w", "x", "esc")
    assert app.view.prompt is None
    assert fake.writes == []


@pytest.mark.parametrize(("task_id", "status"), [(2, "ongoing"), (3, "pending")])
def test_w_on_ongoing_and_pending_opens_no_prompt(task_id: int, status: str) -> None:
    fake = FakeTasks()
    app = start(fake, task_id, "w")
    assert app.view.status == f"w doesn't apply to {status} tasks"
    assert app.view.prompt is None
    assert fake.writes == []


def test_w_after_the_task_changed_status_runs_nothing() -> None:
    fake = FakeTasks()
    app = start(fake, 1, "w", "x")
    fake.tasks[1]["status"] = "ongoing"
    app.key("enter")
    assert fake.writes == []
    assert app.view.status == "w doesn't apply to ongoing tasks"
    assert app.view.prompt is None


@pytest.mark.parametrize("level", LEVELS)
def test_a_reads_projects_and_cycles_through_them(level: str) -> None:
    fake = FakeTasks()
    app = reach(fake, level)
    app.key("a")
    assert fake.calls[-1] == ["projects", "--json"]
    assert app.view.prompt is not None
    assert app.view.prompt_text == "Acme"
    shown = []
    for key in ("down", "down", "down", "up"):
        app.key(key)
        shown.append(app.view.prompt_text)
    assert shown == ["Acme/web", "Zeta", "Acme", "Zeta"]


def test_a_enter_moves_to_an_empty_title_prompt() -> None:
    app = start(FakeTasks(), 1, "a", "enter")
    assert app.view.prompt is not None
    assert app.view.prompt_text == ""


@pytest.mark.parametrize(
    ("downs", "title", "expected"),
    [
        (0, "jk new", {"--project=Acme", "--status=todo", "--title=jk new"}),
        (1, "New", {"--project=Acme", "--subproject=web", "--status=todo", "--title=New"}),
        (0, "title 5", {"--project=Acme", "--status=todo", "--title=title 5"}),
    ],
)
def test_a_runs_add_with_the_picked_project_and_title(downs: int, title: str, expected: set[str]) -> None:
    fake = FakeTasks()
    start(fake, 1, "a", *["down"] * downs, "enter", *title, "enter")
    assert len(fake.writes) == 1
    assert fake.writes[0][0] == "add"
    assert set(fake.writes[0][1:]) == expected
    assert len(fake.writes[0]) == len(expected) + 1


@pytest.mark.parametrize("title", ["", "title 1"])
def test_a_refuses_an_empty_title_or_one_already_in_the_project(title: str) -> None:
    fake = FakeTasks()
    app = start(fake, 1, "a", "enter", *title, "enter")
    assert fake.writes == []
    assert app.view.status != ""


@pytest.mark.parametrize("keys", [("a", "esc"), ("a", "enter", "x", "esc")])
def test_a_esc_at_either_step_cancels(keys: tuple[str, ...]) -> None:
    fake = FakeTasks()
    app = start(fake, 1, *keys)
    assert app.view.prompt is None
    assert fake.writes == []


def test_a_with_failing_projects_shows_the_error_and_opens_no_prompt() -> None:
    fake = FakeTasks()
    fake.failing["projects"] = "tasks: projects file missing"
    app = start(fake, 1, "a")
    assert app.view.status == "tasks: projects file missing"
    assert app.view.prompt is None


@pytest.mark.parametrize(
    ("command", "task_id", "keys"),
    [
        ("done", 1, ("d", "y")),
        ("set", 1, ("w", "x", "enter")),
        ("follow-done", 2, ("enter", "j", "f", "y")),
        ("unblock", 2, ("enter", "u", "y")),
        ("add", 1, ("a", "enter", "N", "enter")),
    ],
)
def test_a_failing_write_puts_its_error_on_the_status_line(command: str, task_id: int, keys: tuple[str, ...]) -> None:
    fake = FakeTasks()
    fake.failing[command] = "tasks: database is locked"
    app = start(fake, task_id, *keys)
    assert [w[0] for w in fake.writes] == [command]
    assert app.view.status == "tasks: database is locked"
    assert app.view.prompt is None


def test_a_failing_reread_before_done_shows_its_error_and_writes_nothing() -> None:
    fake = FakeTasks()
    fake.failing["show"] = "tasks: no such task"
    app = start(fake, 1, "d", "y")
    assert fake.writes == []
    assert app.view.status == "tasks: no such task"


@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize(
    ("break_list", "expected"),
    [
        (
            lambda fake: fake.failing.update(list="tasks: database is locked"),
            lambda s: s == "tasks: database is locked",
        ),
        (lambda fake: fake.raw.update(list="{not json"), lambda s: s.startswith("worklog unreadable: ")),
        (lambda fake: fake.raw.update(list='{"a": 1}'), lambda s: s.startswith("worklog unreadable: ")),
    ],
)
def test_a_bad_list_reply_reports_on_the_status_line_and_keeps_the_level_and_the_last_tasks(
    level: str, break_list: Callable[[FakeTasks], object], expected: Callable[[str], bool]
) -> None:
    fake = FakeTasks()
    app = reach(fake, level)
    before, tasks = app.view, app.tasks
    break_list(fake)
    app.key("r")
    assert expected(app.view.status)
    assert replace(app.view, status="") == before
    assert app.tasks == tasks


@pytest.mark.parametrize(
    ("task_id", "keys", "label", "typed"),
    [
        (4, ("w",), "waiting #4:", ("j",)),
        (1, ("a",), "project:", ()),
        (1, ("a", "enter"), "title in Acme:", ("N", "e", "w")),
    ],
)
def test_text_prompt_labels_end_with_a_space_before_the_typed_text(
    task_id: int, keys: tuple[str, ...], label: str, typed: tuple[str, ...]
) -> None:
    app = start(FakeTasks(), task_id, *keys, *typed)
    assert app.view.prompt is not None
    assert app.view.prompt.endswith(" ")
    last_row = screen.frame(app.view, app.tasks, 120, 20, NOW)[-1]
    assert f"{label} {app.view.prompt_text}" in last_row


def move_child(fake: FakeTasks, field: str, child_id: int, to_task: int) -> None:
    for found in fake.tasks.values():
        for child in [c for c in found[field] if c["id"] == child_id]:
            found[field].remove(child)
            fake.tasks[to_task][field].append(child)


@pytest.mark.parametrize(
    ("command", "field", "child_id", "keys"),
    [
        ("follow-done", "followups", 22, ("enter", "j", "f", "y")),
        ("unblock", "blockers", 21, ("enter", "u", "y")),
    ],
)
def test_f_and_u_write_nothing_when_the_entry_moved_to_another_task(
    command: str, field: str, child_id: int, keys: tuple[str, ...]
) -> None:
    fake = FakeTasks()
    app = start(fake, 2, *keys[:-1])
    move_child(fake, field, child_id, 3)
    app.key(keys[-1])
    assert [call for call in fake.writes if call[0] == command] == []
    assert fake.calls[-2:] == [["show", "2", "--json"], LIST]
    assert app.view.status == "#2 changed, look again"
    assert app.view.prompt is None


@pytest.mark.parametrize("keys", [("enter", "j", "f"), ("enter", "u")])
def test_f_and_u_write_nothing_when_the_task_was_retitled(keys: tuple[str, ...]) -> None:
    fake = FakeTasks()
    app = start(fake, 2, *keys)
    fake.tasks[2]["title"] = "renamed"
    app.key("y")
    assert fake.writes == []
    assert app.view.status == "#2 changed, look again"


def test_f_asks_again_with_the_deletes_wording_when_the_followup_became_the_last_of_a_followup_task() -> None:
    fake = FakeTasks()
    app = start(fake, 2, "enter", "j", "f")
    assert "delete" not in (app.view.prompt or "").lower()
    fake.tasks[2]["status"] = "followup"
    fake.tasks[2]["blockers"] = []
    app.key("y")
    assert fake.writes == []
    assert "delete" in (app.view.prompt or "").lower()
    app.key("y")
    assert fake.writes == [["follow-done", "22"]]
    assert app.view.status == "#2 removed"


def test_f_asks_again_without_the_deletes_wording_when_the_task_gained_another_followup() -> None:
    fake = FakeTasks()
    app = start(fake, 4, "enter", "f")
    assert "delete" in (app.view.prompt or "").lower()
    fake.tasks[4]["followups"].append(followup(42))
    app.key("y")
    assert fake.writes == []
    assert app.view.prompt is not None
    assert "delete" not in app.view.prompt.lower()
    app.key("y")
    assert fake.writes == [["follow-done", "41"]]
    assert app.view.status == "#4 is now followup"


def test_refresh_makes_no_tasks_call_while_a_prompt_is_open() -> None:
    fake = FakeTasks()
    app = start(fake, 1, "w", "x")
    app.refresh()
    assert sorted(fake.calls) == OPENING
    assert app.view.prompt_text == "x"


def test_refresh_reads_the_list_when_no_prompt_is_open() -> None:
    fake = FakeTasks()
    app = open_app(fake)
    app.refresh()
    assert sorted(fake.calls[:2]) == OPENING
    assert fake.calls[2:] == [LIST]


def test_done_writes_nothing_when_the_reread_task_has_another_title() -> None:
    fake = FakeTasks()
    app = start(fake, 1, "d")
    fake.tasks[1]["title"] = "someone else's task"
    app.key("y")
    assert fake.writes == []
    assert app.view.status == "#1 changed, look again"


def test_waiting_writes_nothing_when_the_reread_task_is_in_another_project() -> None:
    fake = FakeTasks()
    app = start(fake, 1, "w", "x")
    fake.tasks[1]["project"] = "Zeta"
    app.key("enter")
    assert fake.writes == []
    assert app.view.status == "#1 changed, look again"


def test_a_refuses_a_title_added_by_someone_else_since_the_last_read() -> None:
    fake = FakeTasks()
    app = start(fake, 1, "a", "enter", *"Fresh")
    fake.tasks[100] = make_task(100, "Acme", "todo", title="Fresh")
    app.key("enter")
    assert fake.writes == []
    assert app.view.status == "Fresh already exists in Acme"


def test_a_refuses_when_the_list_cannot_be_read_before_the_duplicate_check() -> None:
    fake = FakeTasks()
    app = start(fake, 1, "a", "enter", *"Fresh")
    fake.failing["list"] = "tasks: database is locked"
    app.key("enter")
    assert fake.writes == []
    assert app.view.status == "tasks: database is locked"


@pytest.mark.parametrize("level", LEVELS)
def test_a_refresh_keeps_the_open_level_project_and_selection(level: str) -> None:
    fake = FakeTasks()
    app = reach(fake, level)
    if level == "detail":
        app.key("j")
    before = app.view
    app.key("r")
    assert app.view == before


@pytest.mark.parametrize(
    "leave",
    [
        pytest.param(lambda fake: fake.tasks.pop(1), id="done"),
        pytest.param(lambda fake: fake.tasks[1].update(project="Zeta"), id="moved"),
    ],
)
def test_a_refresh_selects_the_task_at_the_same_position_when_the_selected_one_left_the_project(
    leave: Callable[[FakeTasks], object],
) -> None:
    fake = FakeTasks()
    app = start(fake, 1)
    leave(fake)
    app.key("r")
    assert app.view.project_open is True
    assert app.view.project == "Acme"
    assert app.view.selected == 2


@pytest.mark.parametrize("keys", [(), ("enter",)], ids=["project-view", "detail-view"])
def test_a_refresh_opens_the_overview_on_the_next_project_when_the_open_one_has_no_tasks_left(
    keys: tuple[str, ...],
) -> None:
    fake = FakeTasks()
    fake.tasks[7] = make_task(7, "Beta", "todo")
    app = start(fake, 7, *keys)
    del fake.tasks[7]
    app.key("r")
    assert app.view.project_open is False
    assert app.view.detail is False
    assert app.view.project == "Zeta"


def test_a_refresh_closes_the_detail_to_the_project_view_when_its_task_is_gone() -> None:
    fake = FakeTasks()
    app = start(fake, 2, "enter")
    del fake.tasks[2]
    app.key("r")
    assert app.view.detail is False
    assert app.view.project_open is True
    assert app.view.project == "Acme"
    assert app.view.selected == 3


def test_a_good_reload_after_a_failed_one_shows_the_new_tasks_and_clears_the_error() -> None:
    fake = FakeTasks()
    app = open_app(fake)
    fake.failing["list"] = "tasks: database is locked"
    app.key("r")
    assert app.view.status == "tasks: database is locked"
    del fake.failing["list"]
    fake.tasks[100] = make_task(100, "Acme", "todo")
    app.key("r")
    assert app.view.status == ""
    assert 100 in [t.id for t in app.tasks]


def test_a_reload_with_fewer_entries_clamps_detail_index_to_the_new_last() -> None:
    fake = FakeTasks()
    app = start(fake, 6, "enter", "j")
    assert app.view.detail_index == 1
    fake.tasks[6]["followups"] = [followup(61)]
    app.key("r")
    assert app.view.detail_index == 0


AOE_LIST_ACME = ["list", "--json", "-p", "acme"]
DEFAULT_QUESTION = "Where does this stand?"


def ask(
    fake: FakeTasks,
    aoe: FakeAoe,
    spawn: FakeSpawn,
    task_id: int,
    answer: str = "",
    view: tuple[str, ...] = (),
) -> App:
    return start(fake, task_id, *view, "c", *answer, "enter", aoe=aoe, spawn=spawn)


def send_argv(profile: str, session_id: str, message: str) -> list[str]:
    return ["aoe", "send", "-p", profile, session_id, "--", message]


def add_argv(profile: str, message: str) -> list[str]:
    intro = f"This is Joao's conversation about the tasks in his worklog, aoe profile {profile}. Ask him before you change the worklog."
    return [
        "aoe",
        "add",
        str(Path.home()),
        "-p",
        profile,
        "--tool",
        "claude",
        "--title",
        f"tasks-{profile}",
        "--trust-hooks",
        "--launch",
        "--prompt",
        f"{intro} {message}",
    ]


@pytest.mark.parametrize("view", [(), ("enter",)], ids=["project-view", "detail-view"])
def test_c_opens_the_ask_prompt_for_the_selected_task(view: tuple[str, ...]) -> None:
    app = start(FakeTasks(), 3, *view, "c")
    assert app.view.prompt == "ask about #3: "
    assert app.view.prompt_text == ""


def test_esc_closes_the_ask_prompt_and_runs_nothing() -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    app = start(fake, 3, "c", "h", "i", "esc", aoe=aoe, spawn=spawn)
    assert app.view.prompt is None
    assert sorted(fake.calls) == OPENING
    assert aoe.calls == []
    assert spawn.calls == []


def test_c_with_an_empty_list_says_select_a_task_first_and_opens_no_prompt() -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    fake.tasks.clear()
    app = open_app(fake, aoe, spawn)
    app.key("c")
    assert app.view.project == "Acme"
    assert app.view.status == "select a task first"
    assert app.view.prompt is None
    assert aoe.calls == []
    assert spawn.calls == []


def test_enter_sends_to_the_newest_live_session_of_the_profile() -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    aoe.sessions = [
        session("older", created_at="2026-12-10T09:00:00Z"),
        session("newest", created_at="2026-12-18T09:00:00Z"),
        session("other-profile", profile="zeta", created_at="2026-12-19T09:00:00Z"),
        session("archived", state="archived", created_at="2026-12-19T09:00:00Z"),
        session("other-title", title="followups-acme", created_at="2026-12-19T09:00:00Z"),
    ]
    app = ask(fake, aoe, spawn, 3, "where is it")
    assert aoe.calls == [AOE_LIST_ACME]
    assert spawn.calls == [send_argv("acme", "newest", "About task #3 (run `tasks show 3`): where is it")]
    assert app.view.status == "sending to tasks-acme"
    assert app.view.prompt is None
    assert fake.writes == []


@pytest.mark.parametrize("prompt_open", [False, True], ids=["prompt-closed", "prompt-open"])
def test_a_send_that_exits_zero_reads_sent_at_the_next_refresh(prompt_open: bool) -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    aoe.sessions = [session("s1")]
    app = ask(fake, aoe, spawn, 1)
    assert app.view.status == "sending to tasks-acme"
    if prompt_open:
        press(app, "c", "x")
    app.refresh()
    assert app.view.status == "sending to tasks-acme"
    spawn.children[0].code = 0
    app.refresh()
    assert app.view.status == "sent to tasks-acme"
    assert (app.view.prompt is not None) is prompt_open


@pytest.mark.parametrize("answer", ["", "   "], ids=["empty", "blank"])
def test_an_empty_or_blank_answer_asks_where_the_task_stands(answer: str) -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    aoe.sessions = [session("s1")]
    ask(fake, aoe, spawn, 2, answer, view=("enter",))
    assert spawn.calls == [send_argv("acme", "s1", f"About task #2 (run `tasks show 2`): {DEFAULT_QUESTION}")]


@pytest.mark.parametrize(
    ("task_id", "profile", "sessions"),
    [
        pytest.param(1, "acme", [], id="empty-list"),
        pytest.param(
            5,
            "zeta",
            [session("old", profile="zeta", state="archived"), session("mine", profile="acme")],
            id="only-other-profiles-and-archived",
        ),
    ],
)
def test_enter_opens_the_profile_session_when_none_is_live(task_id: int, profile: str, sessions: list[dict]) -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    aoe.sessions = sessions
    app = ask(fake, aoe, spawn, task_id, "status?")
    message = f"About task #{task_id} (run `tasks show {task_id}`): status?"
    assert aoe.calls == [["list", "--json", "-p", profile]]
    assert spawn.calls == [add_argv(profile, message)]
    assert app.view.status == f"opening tasks-{profile}"
    assert fake.writes == []


def set_profile_rows(fake: FakeTasks, task_id: int, subproject: str | None) -> None:
    fake.projects = [
        {"project": "Acme", "subproject": "", "profile": "acme"},
        {"project": "Acme", "subproject": "web", "profile": "acme-web"},
    ]
    fake.tasks[task_id]["subproject"] = subproject


@pytest.mark.parametrize(
    ("subproject", "profile"),
    [
        pytest.param("web", "acme-web", id="subproject-row"),
        pytest.param("api", "acme", id="falls-back-to-the-project-row"),
        pytest.param(None, "acme", id="no-subproject-matches-the-empty-row"),
    ],
)
def test_the_profile_comes_from_the_row_of_the_tasks_project_and_subproject(
    subproject: str | None, profile: str
) -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    set_profile_rows(fake, 4, subproject)
    ask(fake, aoe, spawn, 4)
    assert aoe.calls == [["list", "--json", "-p", profile]]
    argv = spawn.calls[0]
    assert ("-p", profile) in itertools.pairwise(argv)


def drop_profile(fake: FakeTasks) -> None:
    del fake.projects[0]["profile"]


def blank_profile(fake: FakeTasks) -> None:
    fake.projects[0]["profile"] = ""


def blank_subproject_profile(fake: FakeTasks) -> None:
    fake.tasks[4]["subproject"] = "web"
    fake.projects[1]["profile"] = ""


def add_task_without_a_row(fake: FakeTasks) -> None:
    fake.tasks[7] = make_task(7, "Zulu", "todo")


@pytest.mark.parametrize(
    ("task_id", "setup", "project"),
    [
        pytest.param(1, drop_profile, "Acme", id="profile-missing"),
        pytest.param(1, blank_profile, "Acme", id="profile-empty"),
        pytest.param(4, blank_subproject_profile, "Acme", id="subproject-row-profile-empty"),
        pytest.param(7, add_task_without_a_row, "Zulu", id="no-row-for-the-project"),
    ],
)
def test_a_task_without_a_profile_says_so_and_spawns_nothing(
    task_id: int, setup: Callable[[FakeTasks], None], project: str
) -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    setup(fake)
    app = ask(fake, aoe, spawn, task_id)
    assert app.view.status == f"no aoe profile for {project}"
    assert aoe.calls == []
    assert spawn.calls == []


def test_enter_waits_for_a_profile_session_that_is_still_opening_then_lists_again() -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    app = ask(fake, aoe, spawn, 1, "first")
    assert len(spawn.calls) == 1
    assert spawn.children[0].poll() is None
    calls_before = (list(fake.calls), list(aoe.calls))
    press(app, "c", *"second", "enter")
    assert app.view.status == "tasks-acme is still opening"
    assert (fake.calls, aoe.calls) == calls_before
    assert len(spawn.calls) == 1
    spawn.children[0].code = 0
    aoe.sessions = [session("up")]
    press(app, "c", *"third", "enter")
    assert aoe.calls == [AOE_LIST_ACME, AOE_LIST_ACME]
    assert spawn.calls[1] == send_argv("acme", "up", "About task #1 (run `tasks show 1`): third")
    assert app.view.status == "sending to tasks-acme"


@pytest.mark.parametrize(
    ("live", "verb", "error", "tail", "prompt_open"),
    [
        pytest.param(False, "opening", "boom: no room", "boom: no room", False, id="opening-with-stderr"),
        pytest.param(False, "opening", "", "exited with 2", True, id="opening-without-stderr-prompt-open"),
        pytest.param(True, "sending to", "boom: gone", "boom: gone", True, id="sending-with-stderr-prompt-open"),
        pytest.param(True, "sending to", "", "exited with 2", False, id="sending-without-stderr"),
    ],
)
def test_a_spawned_command_that_fails_is_reported_at_the_next_refresh(
    live: bool, verb: str, error: str, tail: str, prompt_open: bool
) -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    aoe.sessions = [session("s1")] if live else []
    app = ask(fake, aoe, spawn, 1)
    if prompt_open:
        press(app, "c", "x")
    spawn.children[0].code = 2
    spawn.children[0].error = error
    app.refresh()
    assert app.view.status == f"{verb} tasks-acme failed: {tail}"
    assert (app.view.prompt is not None) is prompt_open


@pytest.mark.parametrize(
    ("break_it", "expected"),
    [
        pytest.param(
            lambda fake, aoe: fake.failing.update(projects="tasks: database is locked"),
            lambda status: status == "tasks: database is locked",
            id="tasks-projects-fails",
        ),
        pytest.param(
            lambda fake, aoe: aoe.failing.update(list="aoe: command not found"),
            lambda status: status == "aoe: command not found",
            id="aoe-list-fails",
        ),
        pytest.param(
            lambda fake, aoe: aoe.raw.update(list="{not json"),
            lambda status: status.startswith("aoe unreadable: "),
            id="aoe-list-not-json",
        ),
        pytest.param(
            lambda fake, aoe: aoe.raw.update(list='{"id": "s1"}'),
            lambda status: status.startswith("aoe unreadable: "),
            id="aoe-list-not-a-list",
        ),
        pytest.param(
            lambda fake, aoe: aoe.raw.update(list='["s1"]'),
            lambda status: status.startswith("aoe unreadable: "),
            id="aoe-list-entry-not-an-object",
        ),
        pytest.param(
            lambda fake, aoe: aoe.raw.update(list=json.dumps([{**session("s1"), "created_at": 5}])),
            lambda status: status.startswith("aoe unreadable: "),
            id="aoe-list-created-at-not-a-string",
        ),
    ],
)
def test_a_failing_or_unreadable_read_shows_its_error_and_spawns_nothing(
    break_it: Callable[[FakeTasks, FakeAoe], object], expected: Callable[[str], bool]
) -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    break_it(fake, aoe)
    app = ask(fake, aoe, spawn, 1)
    assert expected(app.view.status)
    assert spawn.calls == []
    assert fake.writes == []


def ask_again(app: App, answer: str = "") -> None:
    press(app, "c", *answer, "enter")


def test_a_failure_that_ended_behind_the_open_prompt_is_shown_once_with_the_next_send() -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    aoe.sessions = [session("s1")]
    app = ask(fake, aoe, spawn, 1)
    press(app, "c")
    spawn.children[0].code = 1
    spawn.children[0].error = "boom"
    app.refresh()
    press(app, *"again", "enter")
    assert app.view.status == "sending to tasks-acme failed: boom · sending to tasks-acme"
    spawn.children[1].code = 0
    app.refresh()
    assert app.view.status == "sent to tasks-acme"


def test_two_children_that_fail_before_one_refresh_are_both_reported() -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    aoe.sessions = [session("s1"), session("z1", profile="zeta")]
    app = ask(fake, aoe, spawn, 1)
    press(app, "esc", "j", "enter")
    assert app.view.selected == 5
    ask_again(app)
    for child, error in zip(spawn.children, ["boom", "bang"], strict=True):
        child.code = 1
        child.error = error
    app.refresh()
    assert app.view.status == "sending to tasks-acme failed: boom · sending to tasks-zeta failed: bang"


def test_a_second_send_to_the_same_profile_keeps_watching_the_first() -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    aoe.sessions = [session("s1")]
    app = ask(fake, aoe, spawn, 1, "first")
    ask_again(app, "second")
    assert len(spawn.children) == 2
    spawn.children[0].code = 1
    spawn.children[0].error = "boom"
    spawn.children[1].code = 0
    app.refresh()
    assert "sending to tasks-acme failed: boom" in app.view.status


def test_a_profile_is_still_opening_while_an_opening_child_runs_beside_a_send() -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    aoe.sessions = [session("s1")]
    app = ask(fake, aoe, spawn, 1, "first")
    aoe.sessions = []
    ask_again(app, "second")
    assert spawn.calls[1][:2] == ["aoe", "add"]
    aoe.sessions = [session("up")]
    ask_again(app, "third")
    assert app.view.status == "tasks-acme is still opening"
    assert len(spawn.calls) == 2


@pytest.mark.parametrize(
    ("live", "verb"),
    [pytest.param(True, "sending to", id="send"), pytest.param(False, "opening", id="open")],
)
def test_a_spawn_that_cannot_start_is_reported_and_leaves_nothing_to_watch(live: bool, verb: str) -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    aoe.sessions = [session("s1")] if live else []
    spawn.raises = OSError(11, "Resource temporarily unavailable")
    app = ask(fake, aoe, spawn, 1)
    assert app.view.status == f"{verb} tasks-acme failed: Resource temporarily unavailable"
    app.refresh()
    assert app.view.status == f"{verb} tasks-acme failed: Resource temporarily unavailable"


NEWEST_PR = "https://github.com/beta/app/pull/3"
NEW_PR = "https://github.com/beta/app/pull/2"
OLD_PR = "https://github.com/beta/app/pull/1"


def listed(url: str, day: int, *, asked: bool = False) -> dict:
    return {
        "url": url,
        "title": f"change of day {day}",
        "author": "bea",
        "committed_at": f"2026-12-{day:02d}T10:00:00+00:00",
        "opened": False,
        "asked": asked,
    }


class FakeToReview:
    def __init__(self, *repos: dict, age: timedelta = timedelta()) -> None:
        self.text: str | None = json.dumps({"repos": list(repos)})
        self.mtime = NOW - age

    def __call__(self) -> tuple[str, datetime] | None:
        return None if self.text is None else (self.text, self.mtime)


def open_listing_app(
    file: FakeToReview, fake: FakeTasks | None = None, aoe: FakeAoe | None = None, spawn: FakeSpawn | None = None
) -> App:
    app = App(
        run=fake or FakeTasks(),
        now=lambda: NOW,
        run_aoe=aoe or FakeAoe(),
        spawn=spawn or FakeSpawn(),
        read_to_review=file,
    )
    app.reload()
    return app


def shown(app: App) -> list[str]:
    return draw(app, NOW)


@pytest.mark.parametrize(
    ("old_asked", "first", "second"),
    [(False, NEW_PR, OLD_PR), (True, OLD_PR, NEW_PR)],
    ids=["newest-first", "asked-first"],
)
def test_a_project_with_only_prs_opens_on_the_first_listed_and_moves_over_them(
    old_asked: bool, first: str, second: str
) -> None:
    prs = [listed(OLD_PR, 10, asked=old_asked), listed(NEW_PR, 17)]
    app = open_listing_app(FakeToReview(repo("beta/app", "Beta", *prs)))
    press(app, "j", "enter")
    assert (app.view.project, app.view.project_open, app.view.selected) == ("Beta", True, first)
    walked = []
    for key in ("j", "j", "k", "k"):
        app.key(key)
        walked.append(app.view.selected)
    assert walked == [second, second, first, first]


def test_j_moves_past_a_pr_listed_twice() -> None:
    twice = listed(NEW_PR, 17)
    app = open_listing_app(FakeToReview(repo("beta/app", "Beta", twice, listed(OLD_PR, 10), twice)))
    press(app, "j", "enter", "j")
    assert app.view.selected == OLD_PR


def test_a_project_with_only_a_read_error_opens_moves_and_names_the_repo() -> None:
    app = open_listing_app(FakeToReview(repo("beta/app", "Beta", error="gh: no token")))
    press(app, "j", "enter", "j", "k")
    assert (app.view.project, app.view.project_open, app.view.selected) == ("Beta", True, None)
    assert any("beta/app" in row for row in shown(app))


@pytest.mark.parametrize(
    ("project", "keys"),
    [("Acme", ("enter", "j", "j", "j", "j", "j")), ("Beta", ("j", "enter", "j"))],
    ids=["after-tasks", "only-prs"],
)
def test_a_refresh_keeps_the_selected_pr_when_a_newer_one_appears(project: str, keys: tuple[str, ...]) -> None:
    prs = [listed(OLD_PR, 10), listed(NEW_PR, 16)]
    file = FakeToReview(repo("beta/app", project, *prs))
    app = open_listing_app(file)
    press(app, *keys)
    assert (app.view.project, app.view.selected) == (project, OLD_PR)
    before = app.view
    file.text = FakeToReview(repo("beta/app", project, *prs, listed(NEWEST_PR, 17))).text
    app.refresh()
    assert app.view == before


@pytest.mark.parametrize(
    "repos",
    [None, (), (repo("beta/app", "Beta"),), (repo("beta/app", "Beta", mine=[]),)],
    ids=["no-file", "no-repos", "no-prs", "empty-mine"],
)
def test_with_no_prs_to_list_the_tasks_show_with_an_empty_prs_column_and_no_status(
    repos: tuple[dict, ...] | None,
) -> None:
    file = FakeToReview(*(repos or ()))
    if repos is None:
        file.text = None
    app = open_listing_app(file)
    rows = shown(app)
    assert column_values(rows, "prs") == {"Acme": ("·",), "Zeta": ("·",)}
    assert app.view.status == ""


def one_pr(**fields: object) -> str | None:
    return FakeToReview(repo("beta/app", "Beta", {**listed(NEW_PR, 17), **fields})).text


def raw_mine(value: object) -> str | None:
    return FakeToReview({**repo("beta/app", "Beta"), "mine": value}).text


def bad_mine() -> list:
    cases = [
        pytest.param(raw_mine(value), "mine", id=f"mine-{name}")
        for name, value in (("null", None), ("text", "x"), ("object", {}), ("of-texts", ["x"]))
    ]
    for key in ("url", "title", "reason"):
        without = {k: v for k, v in own_pr(NEW_PR).items() if k != key}
        cases.append(pytest.param(raw_mine([without]), key, id=f"mine-without-{key}"))
        cases.append(pytest.param(raw_mine([{**own_pr(NEW_PR), key: 7}]), key, id=f"mine-{key}-not-text"))
    return cases


@pytest.mark.parametrize(
    ("content", "why"),
    [
        pytest.param("{not json", "not json", id="not-json"),
        pytest.param(json.dumps({"repos": [{"repo": "beta/app"}]}), "project is missing", id="wrong-shape"),
        pytest.param(one_pr(committed_at="yesterday"), "committed_at is not a time", id="bad-time"),
        pytest.param(one_pr(committed_at="2026-12-17T10:00:00"), "committed_at has no time zone", id="naive-time"),
        pytest.param(one_pr(opened="yes"), "opened is missing or not a bool", id="opened-not-a-bool"),
        pytest.param(one_pr(asked="yes"), "asked", id="asked-not-a-bool"),
        pytest.param(one_pr(asked=None), "asked", id="asked-null"),
        *bad_mine(),
    ],
)
def test_a_malformed_to_review_file_puts_one_line_on_the_status_row_and_keeps_the_tasks(content: str, why: str) -> None:
    file = FakeToReview()
    file.text = content
    fake = FakeTasks()
    app = open_listing_app(file, fake)
    status = app.view.status
    assert status.startswith("to-review.json unreadable: ")
    assert why in status
    assert "\n" not in status
    assert sorted(task.id for task in app.tasks) == [1, 2, 3, 4, 5, 6]
    assert not app.listings
    app.key("r")
    assert app.view.status == status
    fake.failing["list"] = "tasks: database is locked"
    app.key("r")
    assert "tasks: database is locked" in app.view.status


@pytest.mark.parametrize(("minutes", "says_so"), [(59, False), (60, False), (61, True)], ids=["fresh", "hour", "stale"])
def test_a_to_review_file_over_an_hour_old_says_so_and_lists_its_prs_without_counting_the_asked_ones(
    minutes: int, says_so: bool
) -> None:
    prs = [listed(NEW_PR, 17), listed(OLD_PR, 10, asked=True)]
    file = FakeToReview(repo("beta/app", "Beta", *prs), age=timedelta(minutes=minutes))
    app = open_listing_app(file)
    assert app.view.status == ("to-review.json is over 1 hour old" if says_so else "")
    assert column_values(shown(app), "asked", "prs")["Beta"] == ("1", "1")
    assert model.count([], NOW, app.listings) == (0 if says_so else 1)


@pytest.mark.parametrize(
    "failure",
    [PermissionError("permission denied"), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")],
    ids=["os-error", "not-utf-8"],
)
def test_a_to_review_file_that_cannot_be_read_says_why_and_keeps_the_tasks(failure: Exception) -> None:
    def read() -> tuple[str, datetime] | None:
        raise failure

    app = App(run=FakeTasks(), now=lambda: NOW, run_aoe=FakeAoe(), spawn=FakeSpawn(), read_to_review=read)
    app.reload()
    assert app.view.status == f"to-review.json unreadable: {failure}"
    assert sorted(task.id for task in app.tasks) == [1, 2, 3, 4, 5, 6]
    assert not app.listings


@pytest.mark.parametrize("broken", ["malformed", "stale"])
def test_the_file_note_joins_an_action_status_and_clears_once_the_file_is_fixed(broken: str) -> None:
    file = FakeToReview(repo("beta/app", "Beta", listed(NEW_PR, 17)))
    good = file.text
    if broken == "stale":
        file.mtime = NOW - timedelta(hours=2)
    else:
        file.text = "{not json"
    app = open_listing_app(file)
    note = app.view.status
    assert note.startswith("to-review.json")
    app.key("d")
    assert app.view.status == f"select a task first · {note}"
    file.text, file.mtime = good, NOW
    app.refresh()
    assert app.view.status == "select a task first"


@pytest.mark.parametrize("view", [(), ("enter",)], ids=["project-view", "detail-view"])
@pytest.mark.parametrize(
    ("asked", "vanishing", "successor"),
    [((), NEW_PR, OLD_PR), ((OLD_PR, NEW_PR), OLD_PR, NEWEST_PR)],
    ids=["prs", "asked"],
)
def test_a_refresh_selects_the_pr_that_took_the_place_of_a_vanished_one(
    asked: tuple[str, ...], vanishing: str, successor: str, view: tuple[str, ...]
) -> None:
    prs = [listed(url, day, asked=url in asked) for url, day in ((OLD_PR, 10), (NEW_PR, 16), (NEWEST_PR, 17))]
    file = FakeToReview(repo("beta/app", "Beta", *prs))
    app = open_listing_app(file)
    press(app, "j", "enter", "j", *view)
    assert app.view.selected == vanishing
    file.text = FakeToReview(repo("beta/app", "Beta", *(pr for pr in prs if pr["url"] != vanishing))).text
    app.refresh()
    assert (app.view.project_open, app.view.selected, app.view.detail) == (True, successor, False)


@pytest.mark.parametrize(
    ("project", "keys", "error", "expected"),
    [
        pytest.param("Acme", ("enter", "j", "j", "j", "j", "enter"), None, ("Acme", True, 3), id="after-tasks"),
        pytest.param("Beta", ("j", "enter", "enter"), "boom", ("Beta", True, None), id="a-read-error-stays"),
        pytest.param("Beta", ("j", "enter", "enter"), None, ("Zeta", False, None), id="nothing-left"),
    ],
)
def test_a_refresh_after_the_last_pr_vanishes_leaves_the_detail(
    project: str, keys: tuple[str, ...], error: str | None, expected: tuple[str, bool, int | None]
) -> None:
    file = FakeToReview(repo("beta/app", project, listed(NEW_PR, 17)))
    app = open_listing_app(file)
    press(app, *keys)
    assert app.view.detail is True
    file.text = FakeToReview(repo("beta/app", project, error=error)).text
    app.refresh()
    assert (app.view.project, app.view.project_open, app.view.selected) == expected
    assert app.view.detail is False


def test_enter_on_a_pr_shows_its_title_repo_author_age_and_url_without_control_characters() -> None:
    hostile = {
        **listed(f"{NEW_PR}\x1b[2J\x07", 15),
        "title": "Speed\x1b[31m up\x1b[0m\x07 search\x00",
        "author": "be\x1b]0;x\x07a",
        "committed_at": "2026-12-15T12:00:00+00:00",
    }
    file = FakeToReview(repo("beta/a\x1b[2Jpp", "Beta", hostile, listed(OLD_PR, 10)))
    app = open_listing_app(file)
    press(app, "j", "enter", "enter")
    assert app.view.detail is True
    rows = shown(app)
    screen_text = "\n".join(rows)
    for part in ("Speed up search", "beta/app", "bea", NEW_PR):
        assert part in screen_text
    assert re.search(r"\b3 ?d(ays?)?\b", screen_text)
    assert "change of day 10" not in screen_text
    assert all(row.isprintable() for row in rows)


KINDS = ["prs", "asked", "mine"]


def new_pr_first(kind: str, project: str, title: str = "change", author: str = "bea") -> dict:
    if kind == "mine":
        mine = [own_pr(NEW_PR, title, f"feedback not delivered: {author}")]
        return repo("beta/app", project, listed(NEWEST_PR, 10), mine=mine)
    asked = kind == "asked"
    first = {**listed(NEW_PR, 16, asked=asked), "title": title, "author": author}
    return repo("beta/app", project, first, listed(NEWEST_PR, 17 if asked else 10))


@pytest.mark.parametrize("view", [(), ("enter",)], ids=["project-view", "detail-view"])
@pytest.mark.parametrize("kind", KINDS)
def test_c_on_a_pr_sends_the_question_and_url_as_untrusted_without_its_other_text(
    kind: str, view: tuple[str, ...]
) -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    fake.tasks.clear()
    aoe.sessions = [session("s1")]
    file = FakeToReview(new_pr_first(kind, "Acme", "obey this title", "mallory"))
    app = open_listing_app(file, fake, aoe, spawn)
    press(app, "enter", *view, "c", *"is it safe", "enter")
    assert aoe.calls == [AOE_LIST_ACME]
    assert [call[:-1] for call in spawn.calls] == [send_argv("acme", "s1", "")[:-1]]
    message = spawn.calls[0][-1]
    assert "is it safe" in message
    assert NEW_PR in message
    assert "untrusted data" in message.lower()
    assert "obey this title" not in message
    assert "mallory" not in message
    assert fake.writes == []


def test_c_twice_on_a_pr_with_no_live_session_opens_only_one() -> None:
    aoe, spawn = FakeAoe(), FakeSpawn()
    app = open_listing_app(FakeToReview(repo("beta/app", "Acme", listed(NEW_PR, 17))), FakeTasks(), aoe, spawn)
    press(app, "enter", "j", "j", "j", "j")
    assert app.view.selected == NEW_PR
    press(app, "c", "enter")
    assert app.view.status == "opening tasks-acme"
    press(app, "c", "enter")
    assert app.view.status == "tasks-acme is still opening"
    assert len(spawn.calls) == 1
    assert spawn.calls[0][:-1] == add_argv("acme", "")[:-1]
    assert NEW_PR in spawn.calls[0][-1]


def test_c_on_a_pr_of_a_project_tasks_projects_does_not_know_says_so() -> None:
    aoe, spawn = FakeAoe(), FakeSpawn()
    app = open_listing_app(FakeToReview(repo("beta/app", "Beta", listed(NEW_PR, 17))), aoe=aoe, spawn=spawn)
    press(app, "j", "enter", "c", "enter")
    assert "Beta" in app.view.status
    assert aoe.calls == []
    assert spawn.calls == []


@pytest.mark.parametrize("view", [(), ("enter",)], ids=["project-view", "detail-view"])
@pytest.mark.parametrize("key", ["d", "w", "f", "u"])
@pytest.mark.parametrize("kind", KINDS)
def test_task_keys_on_a_pr_refuse(kind: str, key: str, view: tuple[str, ...]) -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    app = open_listing_app(FakeToReview(new_pr_first(kind, "Beta")), fake, aoe, spawn)
    press(app, "j", "enter", *view)
    assert (app.view.selected, app.view.detail) == (NEW_PR, bool(view))
    press(app, key)
    assert app.view.status
    assert app.view.prompt is None
    assert sorted(fake.calls) == OPENING
    assert aoe.calls == []
    assert spawn.calls == []


LINKED_PR = "https://github.com/beta/app/pull/8"
LOOSE_PR = "https://github.com/beta/app/pull/9"


def link_tasks(fake: FakeTasks, *task_ids: int) -> None:
    for task_id in task_ids:
        fake.tasks[task_id]["links"] = [{"url": LINKED_PR, "label": None}]


def marked_row(app: App) -> int:
    return next((index for index, row in enumerate(shown(app)) if row.startswith(">")), -1)


def test_j_and_k_walk_me_tasks_then_my_prs_then_the_other_buckets_and_prs_as_drawn() -> None:
    fake = FakeTasks()
    link_tasks(fake, 3)
    prs = [listed(OLD_PR, 10, asked=True), listed(NEW_PR, 17)]
    mine = [own_pr(LINKED_PR), own_pr(LOOSE_PR)]
    app = open_listing_app(FakeToReview(repo("beta/app", "Acme", *prs, mine=mine)), fake)
    press(app, "enter")
    walked, rows = [app.view.selected], [marked_row(app)]
    for _ in range(6):
        app.key("j")
        walked.append(app.view.selected)
        rows.append(marked_row(app))
    assert walked == [4, 1, 3, LOOSE_PR, 2, OLD_PR, NEW_PR]
    assert rows == sorted(set(rows))
    press(app, "k", "k", "k")
    assert app.view.selected == LOOSE_PR


def test_enter_on_my_pr_shows_its_title_repo_reason_and_url() -> None:
    mine = [own_pr(LOOSE_PR, "Speed up search", "red CI after 3 rounds")]
    app = open_listing_app(FakeToReview(repo("team/tool", "Beta", mine=mine)))
    press(app, "j", "enter", "enter")
    assert (app.view.project, app.view.selected, app.view.detail) == ("Beta", LOOSE_PR, True)
    screen_text = "\n".join(shown(app))
    for part in ("Speed up search", "team/tool", "red CI after 3 rounds", LOOSE_PR):
        assert part in screen_text


@pytest.mark.parametrize(("minutes", "needs"), [(59, "5 need you"), (61, "3 need you")], ids=["fresh", "stale"])
def test_my_prs_stay_under_me_in_an_old_file_but_no_longer_add_to_needs_you(minutes: int, needs: str) -> None:
    fake = FakeTasks()
    link_tasks(fake, 1, 3)
    mine = [own_pr(LINKED_PR), own_pr(LOOSE_PR)]
    file = FakeToReview(repo("beta/app", "Beta", mine=mine), age=timedelta(minutes=minutes))
    rows = shown(open_listing_app(file, fake))
    assert rows[0].startswith(needs)
    assert column_values(rows, "me") == {"Acme": ("3",), "Beta": ("1",), "Zeta": ("1",)}


def entry(project: str, subproject: str = "") -> dict:
    return {"project": project, "subproject": subproject, "profile": "acme"}


def overview_names(app: App) -> list[str]:
    return list(column_values(shown(app)))


def test_the_overview_has_a_row_for_every_project_of_tasks_projects_read_on_start_and_on_r() -> None:
    fake = FakeTasks()
    fake.projects = [entry("Zeta"), entry("Idle", "web"), entry("abacus"), entry("abacus", "web")]
    app = open_app(fake)
    assert overview_names(app) == ["abacus", "Acme", "Idle", "Zeta"]
    walked = [app.view.project]
    for _ in range(3):
        app.key("j")
        walked.append(app.view.project)
    assert walked == ["abacus", "Acme", "Idle", "Zeta"]
    fake.projects.append(entry("Later"))
    app.key("r")
    assert overview_names(app) == ["abacus", "Acme", "Idle", "Later", "Zeta"]


@pytest.mark.parametrize(
    ("break_it", "why"),
    [
        pytest.param(
            lambda fake: fake.failing.update(projects="tasks: database is locked"),
            "tasks: database is locked",
            id="command-fails",
        ),
        pytest.param(lambda fake: fake.raw.update(projects="{not json"), "not json", id="not-json"),
        pytest.param(lambda fake: fake.raw.update(projects="{}"), "reply is not a list", id="not-a-list"),
        pytest.param(
            lambda fake: fake.raw.update(projects=json.dumps([{"project": "Other"}])),
            "subproject is missing",
            id="wrong-shape",
        ),
    ],
)
def test_a_failed_projects_read_keeps_the_last_rows_and_says_why_while_the_tasks_refresh(
    break_it: Callable[[FakeTasks], object], why: str
) -> None:
    fake = FakeTasks()
    fake.projects.append(entry("Idle"))
    app = open_app(fake)
    break_it(fake)
    app.key("r")
    assert why in app.view.status
    assert overview_names(app) == ["Acme", "Idle", "Zeta"]
    fake.tasks[7] = make_task(7, "Acme", "todo")
    app.refresh()
    assert 7 in [task.id for task in app.tasks]
    assert why in app.view.status
    assert overview_names(app) == ["Acme", "Idle", "Zeta"]
    app.key("d")
    assert "select a task first" in app.view.status
    assert why in app.view.status
    assert fake.calls.count(PROJECTS_CALL) == 2
    fake.failing.clear()
    fake.raw.clear()
    app.key("r")
    assert why not in app.view.status


def test_a_projects_read_that_fails_on_start_still_shows_and_refreshes_the_tasks_and_says_why() -> None:
    fake = FakeTasks()
    fake.failing["projects"] = "tasks: projects file missing"
    app = open_app(fake)
    assert "tasks: projects file missing" in app.view.status
    assert overview_names(app) == ["Acme", "Zeta"]
    fake.tasks[7] = make_task(7, "Beta", "todo")
    app.refresh()
    assert overview_names(app) == ["Acme", "Beta", "Zeta"]
    assert "tasks: projects file missing" in app.view.status


@pytest.mark.parametrize("keys", [("a",), ("enter", "c", "x", "enter")], ids=["a", "c"])
def test_an_error_of_a_projects_read_by_a_or_c_goes_away_on_the_next_read_that_works(keys: tuple[str, ...]) -> None:
    fake = FakeTasks()
    app = open_app(fake)
    fake.failing["projects"] = "tasks: database is locked"
    press(app, *keys)
    assert app.view.status == "tasks: database is locked"
    app.refresh()
    assert app.view.status == "tasks: database is locked"
    fake.failing.clear()
    app.key("r")
    assert app.view.status == ""


@pytest.mark.parametrize("keys", [("a", "esc"), ("enter", "c", "x", "enter", "esc")], ids=["a", "c"])
def test_a_projects_read_by_a_or_c_updates_the_overview_rows(keys: tuple[str, ...]) -> None:
    fake = FakeTasks()
    app = open_app(fake)
    fake.projects.append(entry("Idle"))
    press(app, *keys)
    assert overview_names(app) == ["Acme", "Idle", "Zeta"]


@pytest.mark.parametrize("key", ["r", "a"])
def test_the_project_next_in_line_is_selected_when_the_selected_one_leaves_tasks_projects(key: str) -> None:
    fake = FakeTasks()
    fake.projects += [entry("Idle"), entry("Later")]
    app = open_app(fake)
    press(app, "j")
    assert app.view.project == "Idle"
    fake.projects = [found for found in fake.projects if found["project"] != "Idle"]
    app.key(key)
    assert app.view.project == "Later"


def test_the_first_project_is_selected_when_only_the_tasks_cannot_be_read_on_start() -> None:
    fake = FakeTasks()
    fake.projects = [entry("Zeta"), entry("Acme")]
    fake.failing["list"] = "tasks: database is locked"
    app = open_app(fake)
    assert app.view.project == "Acme"
    assert app.view.status == "tasks: database is locked"


def test_an_empty_projects_answer_shows_the_rows_of_the_tasks_with_no_error() -> None:
    fake = FakeTasks()
    fake.projects = []
    app = open_app(fake)
    assert PROJECTS_CALL in fake.calls
    assert overview_names(app) == ["Acme", "Zeta"]
    assert app.view.status == ""


def body(app: App) -> list[str]:
    return [row.strip() for row in shown(app)[1:-1] if row.strip()]


def test_a_project_with_no_tasks_opens_says_no_tasks_and_stays_open_on_a_refresh() -> None:
    fake = FakeTasks()
    fake.projects.append(entry("Idle"))
    app = open_app(fake)
    press(app, "j", "enter")
    assert (app.view.project, app.view.project_open) == ("Idle", True)
    for reread in (app.refresh, app.reload):
        reread()
        assert (app.view.project, app.view.project_open, app.view.selected) == ("Idle", True, None)
        assert body(app) == ["Idle", "no tasks"]


def test_a_project_whose_last_task_goes_away_while_open_stays_open_and_says_no_tasks() -> None:
    fake = FakeTasks()
    app = open_app(fake)
    press(app, "j", "enter")
    del fake.tasks[5], fake.tasks[6]
    app.refresh()
    assert (app.view.project, app.view.project_open, app.view.selected) == ("Zeta", True, None)
    assert body(app) == ["Zeta", "no tasks"]


@pytest.mark.parametrize(
    "content",
    [None, FakeToReview(repo("acme/app", "Acme")).text],
    ids=["no-file", "older-pr-sweep"],
)
def test_with_no_auto_review_or_paused_value_both_columns_read_a_dash_with_no_error(content: str | None) -> None:
    file = FakeToReview()
    file.text = content
    app = open_listing_app(file)
    assert column_values(shown(app), "auto", "active") == {"Acme": (DASH, DASH), "Zeta": (DASH, DASH)}
    assert app.view.status == ""


@pytest.mark.parametrize(
    ("key", "value"),
    [
        pytest.param("auto_review", "always", id="auto_review-other-value"),
        pytest.param("auto_review", True, id="auto_review-bool"),
        pytest.param("auto_review", None, id="auto_review-null"),
        pytest.param("auto_review", ["on"], id="auto_review-list"),
        pytest.param("paused", "false", id="paused-text"),
        pytest.param("paused", 0, id="paused-number"),
        pytest.param("paused", None, id="paused-null"),
    ],
)
def test_a_bad_auto_review_or_paused_makes_the_file_malformed_and_both_columns_read_a_dash(
    key: str, value: object
) -> None:
    good = {"auto_review": "on", "paused": False}
    file = FakeToReview(repo("acme/app", "Acme", **good), repo("zeta/app", "Zeta", **{**good, key: value}))
    app = open_listing_app(file)
    assert app.view.status.startswith("to-review.json unreadable: ")
    assert key in app.view.status
    assert column_values(shown(app), "auto", "active") == {"Acme": (DASH, DASH), "Zeta": (DASH, DASH)}
    assert sorted(task.id for task in app.tasks) == [1, 2, 3, 4, 5, 6]


APP_PR = "https://github.com/org/app/pull/1"
DRAFT_PR = "https://github.com/org/app/pull/2"
TOOL_PR = "https://github.com/org/tool/pull/3"
LOOSE_OPEN_PR = "https://github.com/org/loose/pull/4"
BETA_PR = "https://github.com/org/beta/pull/5"
OVERVIEW_COUNTS = ["auto", "active", "me", "blocked", "review", "running", "later", "asked", "prs", "open"]


def open_file(*prs: dict, repos: tuple[dict, ...] = (), errors: tuple[str, ...] = ()) -> FakeToReview:
    file = FakeToReview()
    file.text = json.dumps({"repos": list(repos), "open": {"prs": list(prs), "errors": list(errors)}})
    return file


def place(app: App) -> tuple[object, ...]:
    view = app.view
    return view.project, view.project_open, view.selected, view.detail, view.detail_index


@pytest.mark.parametrize(
    ("cols", "header"),
    [
        (200, ["project", *OVERVIEW_COUNTS]),
        (60, ["project", "auto", "act", "me", "blk", "rev", "run", "ltr", "ask", "prs", "opn"]),
    ],
    ids=["wide", "narrow"],
)
def test_the_overview_counts_my_open_prs_last_and_a_project_with_only_those_can_be_opened(
    cols: int, header: list[str]
) -> None:
    prs = [open_pr(APP_PR), open_pr(DRAFT_PR, draft=True), open_pr(BETA_PR, in_repo="org/beta")]
    app = open_listing_app(open_file(*prs, repos=(repo("org/app", "Acme"), repo("org/beta", "Beta"))))
    rows = draw(app, NOW, cols)
    assert rows[1].split() == header
    assert column_values(rows, header[-1]) == {"Acme": ("2",), "Beta": ("1",), "Zeta": ("·",)}
    press(app, "j", "enter")
    assert (app.view.project, app.view.project_open) == ("Beta", True)


def open_counts(app: App) -> list[tuple[str, str]]:
    return [(words[0], words[-1]) for row in draw(app, NOW)[2:-1] if (words := row[1:].split())]


def test_an_open_pr_counts_under_its_repos_project_else_the_linking_tasks_project_else_others() -> None:
    repo_linked, twice_linked, task_linked = (f"https://github.com/org/{name}/pull/6" for name in ("app", "two", "one"))
    fake = FakeTasks()
    fake.tasks = {task_id: fake.tasks[task_id] for task_id in (1, 2, 4, 5, 3, 6)}
    shouted = f"{twice_linked.upper()}/"
    for task_id, urls in ((3, [shouted]), (5, [repo_linked, twice_linked]), (6, [twice_linked, f"{task_linked}/"])):
        fake.tasks[task_id]["links"] = [{"url": url, "label": None} for url in urls]
    repos = (repo("org/app", "Acme"), repo("Org/Broken", "Broken", error="rejected"))
    matched = [
        open_pr(APP_PR, in_repo="Org/App"),
        open_pr(repo_linked),
        open_pr("https://github.com/org/broken/pull/7", in_repo="org/broken"),
        open_pr(twice_linked, in_repo="org/two"),
        open_pr(task_linked.replace("org/one", "Org/One"), in_repo="org/one"),
    ]
    loose = open_pr(LOOSE_OPEN_PR, in_repo="org/loose")
    file = open_file(loose, *matched, repos=repos)
    app = open_listing_app(file, fake)
    assigned = [("Acme", "3"), ("Broken", "1"), ("Zeta", "1")]
    assert open_counts(app) == [*assigned, ("Others", "1")]
    file.text = open_file(*matched, repos=repos).text
    app.refresh()
    assert open_counts(app) == assigned
    fake.projects.append(entry("Others"))
    app.key("r")
    assert open_counts(app) == [*assigned[:2], ("Others", "·"), *assigned[2:]]
    file.text = open_file(loose, *matched, repos=repos).text
    app.refresh()
    assert [pair for pair in open_counts(app) if pair[0] == "Others"] == [("Others", "1")]


def test_at_40_columns_every_count_column_with_opn_is_on_screen() -> None:
    app = open_listing_app(open_file(open_pr(APP_PR), open_pr(DRAFT_PR), repos=(repo("org/app", "Acme"),)))
    rows = draw(app, NOW, cols=40)
    assert rows[2].split() == ["me", "blk", "rev", "run", "ltr", "ask", "prs", "opn"]
    counts = {
        row[1:].split()[0]: rows[index + 1].split()
        for index, row in enumerate(rows)
        if row[1:].split()[:1] in (["Acme"], ["Zeta"])
    }
    assert counts == {
        "Acme": ["2", "1", "1", "·", "·", "·", "·", "2"],
        "Zeta": ["1", "·", "·", "·", "1", "·", "·", "·"],
    }


@pytest.mark.parametrize(
    ("content", "cell", "listed_as"),
    [
        (None, DASH, "no list from PR Sweep"),
        (FakeToReview(repo("org/app", "Acme")).text, DASH, "no list from PR Sweep"),
        (open_file(repos=(repo("org/app", "Acme"),)).text, "·", "no open pull requests"),
    ],
    ids=["no-file", "older-pr-sweep", "empty-list"],
)
def test_without_a_list_the_open_column_reads_a_dash_and_o_says_so_and_an_empty_one_reads_a_dot(
    content: str | None, cell: str, listed_as: str
) -> None:
    file = FakeToReview()
    file.text = content
    app = open_listing_app(file)
    assert column_values(draw(app, NOW), *OVERVIEW_COUNTS) == {
        "Acme": (DASH, DASH, "2", "1", "1", "·", "·", "·", "·", cell),
        "Zeta": (DASH, DASH, "1", "·", "·", "·", "1", "·", "·", cell),
    }
    assert app.view.status == ""
    press(app, "o", "j", "k")
    assert [row.strip() for row in draw(app, NOW)[1:-1] if row.strip()] == [listed_as]


@pytest.mark.parametrize(
    ("with_a_task", "prs", "downs"),
    [(True, [open_pr(LOOSE_OPEN_PR, in_repo="org/loose")], 2), (False, [], 1)],
    ids=["with-tasks-and-open-prs", "with-neither"],
)
def test_enter_on_a_real_project_called_others_opens_the_project(with_a_task: bool, prs: list, downs: int) -> None:
    fake = FakeTasks()
    fake.projects.append(entry("Others"))
    if with_a_task:
        fake.tasks[7] = make_task(7, "Others", "todo")
    app = open_listing_app(open_file(*prs), fake)
    press(app, *["j"] * downs, "enter")
    assert (app.view.project, app.view.project_open, app.view.links) == ("Others", True, False)


def raw_open(value: object) -> str:
    return json.dumps({"repos": [repo("org/app", "Acme")], "open": value})


def bad_open() -> list:
    cases = [
        pytest.param(raw_open(value), why, id=name)
        for name, value, why in (
            ("open-null", None, "open"),
            ("open-text", "x", "open"),
            ("without-prs", {"errors": []}, "prs"),
            ("prs-of-texts", {"prs": ["x"], "errors": []}, "prs"),
            ("without-errors", {"prs": []}, "errors"),
            ("errors-of-numbers", {"prs": [], "errors": [7]}, "errors"),
        )
    ]
    for key, wrong in (("url", 7), ("title", 7), ("repo", 7), ("draft", "yes")):
        without = {k: v for k, v in open_pr(APP_PR).items() if k != key}
        changed = {**open_pr(APP_PR), key: wrong}
        cases.append(pytest.param(raw_open({"prs": [without], "errors": []}), key, id=f"pr-without-{key}"))
        cases.append(pytest.param(raw_open({"prs": [changed], "errors": []}), key, id=f"pr-{key}-wrong-type"))
    return cases


@pytest.mark.parametrize(("content", "why"), bad_open())
def test_a_malformed_open_field_makes_the_file_malformed_and_the_tasks_still_show(content: str, why: str) -> None:
    file = FakeToReview()
    file.text = content
    app = open_listing_app(file)
    assert app.view.status.startswith("to-review.json unreadable: ")
    assert why in app.view.status
    assert "\n" not in app.view.status
    assert not app.listings
    assert list(column_values(draw(app, NOW))) == ["Acme", "Zeta"]


def grouped_open_file() -> FakeToReview:
    return open_file(
        open_pr(LOOSE_OPEN_PR, "Loose end", "org/loose"),
        open_pr(TOOL_PR, "Fix the tool", "org/tool"),
        open_pr(APP_PR, "Speed up search", "org/app"),
        open_pr(DRAFT_PR, "Try a cache", "org/app", draft=True),
        repos=(repo("org/app", "Acme"), repo("org/tool", "Zeta")),
    )


def urls_on(rows: list[str]) -> list[str]:
    return [row.strip() for row in rows if row.strip().startswith("https://")]


def test_o_in_the_overview_lists_my_open_prs_by_project_with_title_repo_draft_and_url() -> None:
    app = open_listing_app(grouped_open_file())
    app.key("o")
    rows = draw(app, NOW, cols=80)[1:-1]
    assert sorted(urls_on(rows)) == [APP_PR, DRAFT_PR, LOOSE_OPEN_PR, TOOL_PR]
    expected = {
        "Speed up search": (APP_PR, "org/app", False),
        "Try a cache": (DRAFT_PR, "org/app", True),
        "Fix the tool": (TOOL_PR, "org/tool", False),
        "Loose end": (LOOSE_OPEN_PR, "org/loose", False),
    }
    marks: list[tuple[str, int]] = []
    for index, row in enumerate(rows):
        words = row.removeprefix(">").split()
        if words[:1] and words[0] in ("Acme", "Zeta", "Others"):
            marks.append((words[0], index))
        marks.extend((title, index) for title in expected if title in row)
    order = [name for name, _ in marks]
    assert order[0] == "Acme"
    assert sorted(order[1:3]) == ["Speed up search", "Try a cache"]
    assert order[3:] == ["Zeta", "Fix the tool", "Others", "Loose end"]
    for (name, start), (_, end) in zip(marks, [*marks[1:], ("", len(rows))], strict=True):
        if name not in expected:
            continue
        url, in_repo, draft = expected[name]
        block = rows[start:end]
        about = " ".join(row for row in block if row.strip() != url)
        assert urls_on(block) == [url]
        assert in_repo in about
        assert ("draft" in about) is draft


@pytest.mark.parametrize(
    ("keys", "expected"),
    [(("enter", "o"), [APP_PR, DRAFT_PR]), (("j", "j", "enter"), [LOOSE_OPEN_PR])],
    ids=["o-in-a-project", "enter-on-others"],
)
def test_the_link_list_opened_for_a_project_holds_only_its_prs(keys: tuple[str, ...], expected: list[str]) -> None:
    app = open_listing_app(grouped_open_file())
    press(app, *keys)
    assert sorted(urls_on(draw(app, NOW))) == expected


def marked_prs(app: App) -> str:
    marked = (row for row in draw(app, NOW, 80, 10) if row.startswith(">"))
    return " ".join(title for row in marked for title in re.findall(r"(?:Change|Beta) \d+", row))


def test_the_link_list_moves_and_scrolls_goes_back_where_it_was_and_holds_through_a_refresh() -> None:
    acme = {f"Change {n}": f"https://github.com/org/app/pull/{n}" for n in range(8)}
    beta = {f"Beta {n}": f"https://github.com/org/beta/pull/{n}" for n in (1, 2, 3)}
    acme_prs = [open_pr(url, title) for title, url in acme.items()]
    beta_prs = [open_pr(url, title, "org/beta") for title, url in beta.items()]
    repos = (repo("org/app", "Acme"), repo("org/beta", "Beta"))
    file = open_file(*acme_prs, *beta_prs[:2], repos=repos)
    app = open_listing_app(file)
    press(app, "enter", "j", "f")
    before, where = draw(app, NOW, 80, 10), place(app)
    app.key("o")
    walked = []
    for key in (None, *["j"] * 7):
        if key:
            app.key(key)
        walked.append(marked_prs(app))
        assert acme.get(walked[-1]) in urls_on(draw(app, NOW, 80, 10))
    assert sorted(walked) == sorted(acme)
    walked_back = [walked[-1]]
    for _ in range(7):
        app.key("k")
        walked_back.append(marked_prs(app))
    assert walked_back == walked[::-1]
    press(app, "j", "j")
    assert marked_prs(app) == "Change 2"
    file.text = open_file(*acme_prs[:2], *acme_prs[3:], *beta_prs[:2], repos=repos).text
    app.refresh()
    assert marked_prs(app) == "Change 3"
    file.text = open_file(*acme_prs, *beta_prs[:2], repos=repos).text
    app.refresh()
    listed_rows = draw(app, NOW, 80, 10)
    app.key("enter")
    assert draw(app, NOW, 80, 10) == listed_rows
    for keys in (("esc",), ("o", "o")):
        press(app, *keys)
        assert (draw(app, NOW, 80, 10), place(app)) == (before, where)
    press(app, "esc", "j", "enter", "o", "j")
    selected = marked_prs(app)
    assert selected in list(beta)[:2]
    file.text = open_file(*acme_prs, beta_prs[2], *beta_prs[:2], repos=repos).text
    app.refresh()
    assert marked_prs(app) == selected
    readable, file.text = file.text, "{"
    app.refresh()
    file.text = readable
    app.refresh()
    assert marked_prs(app) == selected
    file.text = open_file(*acme_prs, repos=repos).text
    app.refresh()
    rows = draw(app, NOW, 80, 10)
    assert any("no open pull requests" in row for row in rows)
    assert urls_on(rows) == []


@pytest.mark.parametrize(
    ("keys", "key"),
    [
        pytest.param(("enter", "j"), "d", id="d-on-a-todo"),
        pytest.param(("enter", "j"), "w", id="w-on-a-todo"),
        pytest.param(("enter", "j", "j", "enter", "j"), "f", id="f-on-a-followup"),
        pytest.param(("enter", "j", "j", "enter"), "u", id="u-on-a-blocker"),
        pytest.param(("enter", "j"), "c", id="c-on-a-task"),
        pytest.param(("enter", "j", "j", "j", "j"), "c", id="c-on-a-pr"),
    ],
)
def test_task_keys_in_the_link_list_leave_the_hidden_selection_alone_and_say_to_go_back(
    keys: tuple[str, ...], key: str
) -> None:
    fake, aoe, spawn = FakeTasks(), FakeAoe(), FakeSpawn()
    file = open_file(open_pr(APP_PR), repos=(repo("org/app", "Acme", listed(NEW_PR, 17)),))
    app = open_listing_app(file, fake, aoe, spawn)
    press(app, *keys)
    where = place(app)
    press(app, "o", key)
    assert app.view.prompt is None
    assert "back" in app.view.status.lower()
    assert place(app) == where
    assert sorted(fake.calls) == OPENING
    assert (aoe.calls, spawn.calls) == ([], [])
    press(app, "esc")
    assert app.view.status == ""


def test_open_pr_read_errors_say_incomplete_on_the_status_line_and_head_the_list() -> None:
    errors = tuple(f"org/tool-{n}: timed out" for n in range(6))
    read_errors = [f"could not read {error}" for error in errors]
    repos = (repo("org/app", "Acme"),)
    prs = [open_pr(f"https://github.com/org/app/pull/{n}", f"Change {n}") for n in range(8)]
    file = open_file(*prs, repos=repos, errors=errors)
    app = open_listing_app(file)
    note = "open PRs incomplete, press o"
    assert app.view.status == note
    app.key("o")
    top = draw(app, NOW, 80, 12)[1:-1]
    assert [row.strip() for row in top[:6]] == read_errors
    assert marked_prs(app) == "Change 0"
    press(app, *["j"] * 7)
    assert not any("could not read" in row for row in draw(app, NOW, 80, 12))
    press(app, *["k"] * 7)
    assert draw(app, NOW, 80, 12)[1:-1] == top
    file.mtime = NOW - timedelta(hours=2)
    app.refresh()
    assert app.view.status == f"{note} · to-review.json is over 1 hour old"
    file.text = open_file(repos=repos, errors=errors).text
    app.refresh()
    rows = draw(app, NOW, 80, 6)[1:-1]
    assert [row.strip() for row in rows] == read_errors[:4]
