import copy
import json
from collections.abc import Callable
from datetime import UTC, datetime

import pytest

from worklog_terminal import screen
from worklog_terminal.app import App
from worklog_terminal.tasks_cli import Outcome

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
READS = ("list", "show", "projects")
LIST = ["list", "--json"]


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
    {"project": "Acme", "subproject": ""},
    {"project": "Acme", "subproject": "web"},
    {"project": "Zeta", "subproject": ""},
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


def press(app: App, *keys: str) -> None:
    for key in keys:
        app.key(key)


def open_app(fake: FakeTasks) -> App:
    app = App(run=fake, now=lambda: NOW)
    app.reload()
    return app


def start(fake: FakeTasks, task_id: int, *keys: str) -> App:
    app = open_app(fake)
    press(app, *["j"] * (task_id - 1))
    assert app.view.selected == task_id
    press(app, *keys)
    return app


def test_reload_reads_the_list_first_and_selects_the_first_task() -> None:
    fake = FakeTasks()
    app = open_app(fake)
    assert fake.calls == [LIST]
    assert app.view.selected == 1
    assert app.view.detail is False


@pytest.mark.parametrize(("forward", "backward"), [("j", "k"), ("down", "up")])
def test_selection_walks_task_rows_in_project_then_status_order(forward: str, backward: str) -> None:
    app = open_app(FakeTasks())
    seen_forward = []
    for _ in range(5):
        app.key(forward)
        seen_forward.append(app.view.selected)
    seen_backward = []
    for _ in range(5):
        app.key(backward)
        seen_backward.append(app.view.selected)
    assert seen_forward == [2, 3, 4, 5, 6]
    assert seen_backward == [5, 4, 3, 2, 1]


def test_enter_opens_detail_and_esc_closes_it() -> None:
    app = start(FakeTasks(), 2, "enter")
    assert app.view.detail is True
    assert app.view.selected == 2
    app.key("esc")
    assert app.view.detail is False


def test_detail_selection_moves_over_blockers_then_followups() -> None:
    app = start(FakeTasks(), 2, "enter")
    assert app.view.detail_index == 0
    app.key("j")
    assert app.view.detail_index == 1
    app.key("k")
    assert app.view.detail_index == 0
    assert app.view.selected == 2


def test_n_toggles_the_needs_you_filter() -> None:
    app = open_app(FakeTasks())
    app.key("n")
    assert app.view.needs_you_only is True
    app.key("n")
    assert app.view.needs_you_only is False


def test_r_reloads_the_list() -> None:
    fake = FakeTasks()
    app = open_app(fake)
    app.key("r")
    assert fake.calls == [LIST, LIST]


def test_d_on_todo_asks_before_running_anything() -> None:
    fake = FakeTasks()
    app = start(fake, 1, "d")
    assert app.view.prompt is not None
    assert fake.calls == [LIST]


@pytest.mark.parametrize(
    ("task_id", "expected_status"),
    [(1, "#1 removed"), (5, "#5 is now followup")],
)
def test_d_confirmed_rereads_then_marks_done_then_reloads(task_id: int, expected_status: str) -> None:
    fake = FakeTasks()
    app = start(fake, task_id, "d", "y")
    assert fake.calls[1:] == [["show", str(task_id), "--json"], ["done", str(task_id)], LIST]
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
    assert fake.calls[1:3] == [["show", "1", "--json"], ["set", "1", expected_arg]]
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


def test_a_reads_projects_and_cycles_through_them() -> None:
    fake = FakeTasks()
    app = start(fake, 1, "a")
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
def test_a_bad_list_reply_reports_on_the_status_line_and_keeps_the_last_tasks(
    break_list: Callable[[FakeTasks], object], expected: Callable[[str], bool]
) -> None:
    fake = FakeTasks()
    app = open_app(fake)
    break_list(fake)
    app.key("r")
    assert expected(app.view.status)
    app.key("j")
    assert app.view.selected == 2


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
    assert fake.calls == [LIST]
    assert app.view.prompt_text == "x"


def test_refresh_reads_the_list_when_no_prompt_is_open() -> None:
    fake = FakeTasks()
    app = open_app(fake)
    app.refresh()
    assert fake.calls == [LIST, LIST]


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


def test_closing_a_detail_whose_task_left_the_needs_you_filter_selects_a_visible_row() -> None:
    fake = FakeTasks()
    app = start(fake, 1, "n", "enter")
    assert app.view.selected == 1
    fake.tasks[1]["status"] = "ongoing"
    app.key("r")
    assert app.view.detail is True
    app.key("esc")
    assert app.view.detail is False
    assert app.view.selected == 4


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
