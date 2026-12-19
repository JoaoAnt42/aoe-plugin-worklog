import re
import unicodedata
from datetime import UTC, datetime

import pytest

from worklog_terminal import model, screen, text

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
HOSTILE = "a\x1b[2J\x1b]0;title\x07\x1bPx\x1b\\\x9b5mb\u202ec\r\nd\x00\u200b"
WORDS = ("acme", "zeta", "todo", "ongoing", "pending", "followup")
SIZES = (
    (1, 1),
    (3, 1),
    (1, 5),
    (10, 3),
    (20, 6),
    (41, 21),
    (80, 24),
    (200, 60),
)


def make_task(task_id: int, **overrides: object) -> model.Task:
    fields: dict[str, object] = {
        "id": task_id,
        "project": "Acme",
        "subproject": None,
        "status": "ongoing",
        "title": f"Job {task_id:03d}",
        "waiting": None,
        "plan": None,
        "links": (),
        "blockers": (),
        "followups": (),
    }
    fields.update(overrides)
    return model.Task(**fields)  # type: ignore[arg-type]


def task_row(rows: list[str], task_id: int) -> str:
    return next(row for row in rows if re.search(rf"#{task_id}\b", row))


def outline(rows: list[str]) -> list[int | str]:
    out: list[int | str] = []
    for row in rows[1:-1]:
        match = re.search(r"#(\d+)\b", row)
        if match:
            out.append(int(match[1]))
            continue
        low = row.lower()
        found = sorted((low.find(word), word) for word in WORDS if word in low)
        out.extend(word for _, word in found)
    return out


def render(
    tasks: list[model.Task],
    view: model.ViewState | None = None,
    cols: int = 80,
    rows: int = 40,
) -> list[str]:
    return screen.frame(view or model.ViewState(), tasks, cols, rows, NOW)


def test_clean_strips_every_escape_and_control_character() -> None:
    assert text.clean(HOSTILE) == "abc d"


def test_cells_counts_wide_characters_as_two() -> None:
    assert text.cells("abc") == 3
    assert text.cells("漢字") == 4
    assert text.cells("🎉") == 2


@pytest.mark.parametrize(
    ("count", "expected"),
    [(0, "nothing needs you"), (1, "1 needs you"), (2, "2 need you")],
)
def test_first_row_says_how_many_tasks_need_you(count: int, expected: str) -> None:
    tasks = [make_task(i, status="todo") for i in range(1, count + 1)]
    tasks.append(make_task(99, status="ongoing"))
    assert render(tasks)[0].startswith(expected)


def test_no_tasks_shows_no_tasks_and_nothing_needs_you() -> None:
    rows = render([])
    assert rows[0].startswith("nothing needs you")
    assert any("no tasks" in row for row in rows)


def test_tasks_are_grouped_by_project_then_status_in_fixed_order() -> None:
    statuses = ("todo", "ongoing", "pending", "followup")
    by_id = {i + 1: make_task(i + 1, project="Acme", status=statuses[i]) for i in range(4)}
    by_id |= {i + 5: make_task(i + 5, project="Zeta", status=statuses[i]) for i in range(4)}
    shuffled = [by_id[i] for i in (3, 6, 1, 8, 2, 5, 4, 7)]
    assert outline(render(shuffled)) == [
        "acme", "todo", 1, "ongoing", 2, "pending", 3, "followup", 4,
        "zeta", "todo", 5, "ongoing", 6, "pending", 7, "followup", 8,
    ]  # fmt: skip


def test_rows_show_id_title_and_the_blocked_waiting_and_due_markers() -> None:
    blocker = model.Blocker(id=3, who="Ana", what="review", since="2026-12-01")
    due = model.FollowUp(id=5, when="now", what="ping")
    later = model.FollowUp(id=6, when="2999-01-01", what="check")
    rows = render(
        [
            make_task(1, title="Stuck job", blockers=(blocker,)),
            make_task(2, title="Parked job", waiting="Ana's reply"),
            make_task(3, title="Chase job", followups=(due,)),
            make_task(4, title="Quiet job", followups=(later,)),
        ]
    )
    stuck, parked, chase, quiet = (task_row(rows, i) for i in (1, 2, 3, 4))
    assert "Stuck job" in stuck
    assert "blocked" in stuck
    assert "waiting" not in stuck
    assert "due" not in stuck
    assert "waiting" in parked
    assert "blocked" not in parked
    assert "due" in chase
    assert "blocked" not in chase
    assert not {"blocked", "waiting", "due"} & set(re.findall(r"[a-z]+", quiet))


def test_selected_task_row_starts_with_an_arrow_and_the_others_with_a_space() -> None:
    tasks = [make_task(1), make_task(2), make_task(3, status="todo")]
    rows = render(tasks, model.ViewState(selected=2))
    assert task_row(rows, 2).startswith(">")
    assert task_row(rows, 1).startswith(" ")
    assert task_row(rows, 3).startswith(" ")
    assert sum(row.startswith(">") for row in rows) == 1


def test_needs_you_only_shows_just_the_tasks_that_are_counted() -> None:
    due = model.FollowUp(id=5, when="now", what="ping")
    later = model.FollowUp(id=6, when="2999-01-01", what="check")
    blocker = model.Blocker(id=3, who="Ana", what="review", since="2026-12-01")
    tasks = [
        make_task(1, status="todo"),
        make_task(2, waiting="Ana's reply"),
        make_task(3, status="followup", followups=(due,)),
        make_task(4),
        make_task(5, blockers=(blocker,)),
        make_task(6, status="followup", followups=(later,)),
    ]
    rows = render(tasks, model.ViewState(needs_you_only=True))
    assert rows[0].startswith("3 need you")
    for shown in (1, 2, 3):
        assert task_row(rows, shown)
    joined = "\n".join(rows[1:])
    for hidden in (4, 5, 6):
        assert not re.search(rf"#{hidden}\b", joined)


def test_last_row_is_the_status_line() -> None:
    rows = render([make_task(1)], model.ViewState(status="tasks: boom"))
    assert rows[-1].startswith("tasks: boom")


def test_last_row_is_the_prompt_and_its_text_when_a_prompt_is_open() -> None:
    view = model.ViewState(status="old status", prompt="waiting: ", prompt_text="Ana")
    rows = render([make_task(1)], view)
    assert rows[-1].startswith("waiting: Ana")
    assert "old status" not in rows[-1]


@pytest.mark.parametrize("selected", [1, 50, 100])
def test_long_lists_scroll_to_keep_the_selected_task_on_screen(selected: int) -> None:
    tasks = [make_task(i) for i in range(1, 101)]
    rows = render(tasks, model.ViewState(selected=selected), rows=12)
    assert len(rows) == 12
    assert task_row(rows, selected).startswith(">")
    assert sum(row.startswith(">") for row in rows) == 1


def detail_task() -> model.Task:
    return make_task(
        7,
        title="Detail job",
        waiting="the vendor's answer",
        plan="/home/joao/plans/detail-job.md",
        links=(
            model.Link(url="https://example.com/org/repo/pull/123", label=None),
            model.Link(url="https://example.com/ticket/ABC-456", label="Ticket"),
        ),
        blockers=(
            model.Blocker(id=41, who="Ana", what="legal review", since="2026-12-01"),
            model.Blocker(id=42, who="Bo", what="budget sign-off", since="2026-12-03"),
        ),
        followups=(
            model.FollowUp(id=51, when="now", what="ping the vendor"),
            model.FollowUp(id=52, when="2999-01-01", what="check the invoice"),
        ),
    )


def detail_rows(index: int = 0) -> list[str]:
    view = model.ViewState(selected=7, detail=True, detail_index=index)
    return render([detail_task(), make_task(8, title="Other job")], view, cols=120)


def entry_row(rows: list[str], what: str) -> str:
    return next(row for row in rows if what in row)


def test_detail_shows_links_plan_waiting_blockers_and_followups() -> None:
    rows = detail_rows()
    joined = "\n".join(rows)
    for needed in (
        "https://example.com/org/repo/pull/123",
        "https://example.com/ticket/ABC-456",
        "/home/joao/plans/detail-job.md",
        "the vendor's answer",
    ):
        assert needed in joined
    for entry_id, who, what, since in (
        ("41", "Ana", "legal review", "2026-12-01"),
        ("42", "Bo", "budget sign-off", "2026-12-03"),
    ):
        row = entry_row(rows, what)
        assert all(part in row for part in (entry_id, who, since))
        assert "due" not in row
    due_row = entry_row(rows, "ping the vendor")
    later_row = entry_row(rows, "check the invoice")
    assert all(part in due_row for part in ("51", "now", "due"))
    assert all(part in later_row for part in ("52", "2999-01-01"))
    assert "due" not in later_row


def test_detail_lists_blockers_before_followups() -> None:
    rows = detail_rows()
    order = [
        rows.index(entry_row(rows, what))
        for what in (
            "legal review",
            "budget sign-off",
            "ping the vendor",
            "check the invoice",
        )
    ]
    assert order == sorted(order)


@pytest.mark.parametrize("index", [0, 1, 2, 3])
def test_detail_marks_only_the_row_at_detail_index(index: int) -> None:
    rows = detail_rows(index)
    whats = ("legal review", "budget sign-off", "ping the vendor", "check the invoice")
    for position, what in enumerate(whats):
        row = entry_row(rows, what)
        assert row.startswith(">" if position == index else " ")


def hostile_tasks() -> list[model.Task]:
    wide = "漢字🎉" * 8
    return [
        make_task(
            1,
            project=f"Acme{HOSTILE}",
            title=f"{HOSTILE} {wide}",
            waiting=HOSTILE,
            plan=f"/plans/{HOSTILE}.md",
            links=(model.Link(url=f"https://x.y/{HOSTILE}", label=HOSTILE),),
            blockers=(model.Blocker(id=2, who=HOSTILE, what=f"{HOSTILE}{wide}", since=HOSTILE),),
            followups=(model.FollowUp(id=3, when="now", what=f"{HOSTILE}{wide}"),),
        ),
        make_task(4, status="todo", title=wide),
    ]


def views() -> list[model.ViewState]:
    return [
        model.ViewState(),
        model.ViewState(selected=1, needs_you_only=True),
        model.ViewState(selected=1, detail=True, detail_index=0),
        model.ViewState(selected=1, detail=True, detail_index=1),
        model.ViewState(prompt="waiting: ", prompt_text=wide_text()),
    ]


def wide_text() -> str:
    return "漢字🎉" * 10


def test_every_size_is_filled_and_never_overflows() -> None:
    for tasks in (hostile_tasks(), []):
        for view in views():
            for cols, rows in SIZES:
                got = render(tasks, view, cols=cols, rows=rows)
                assert len(got) == rows, (cols, rows)
                for row in got:
                    assert text.cells(row) == cols, (cols, rows, row)


def test_no_frame_row_carries_a_control_sequence_or_control_character() -> None:
    for view in views():
        for cols, rows in SIZES + ((300, 20),):
            joined = "\n".join(render(hostile_tasks(), view, cols=cols, rows=rows))
            assert "\x1b" not in joined
            assert "]0;" not in joined
            for char in joined.replace("\n", ""):
                assert unicodedata.category(char)[0] != "C", repr(char)


def test_a_long_link_wraps_across_rows_so_the_whole_url_stays_on_screen() -> None:
    url = "https://example.com/" + "".join(str(n % 10) for n in range(180))
    task = make_task(7, links=(model.Link(url=url, label=None),), blockers=(model.Blocker(1, "Ana", "x", None),))
    rows = render([task], model.ViewState(selected=7, detail=True), cols=60)
    assert all(text.cells(row) == 60 for row in rows)
    assert "link: " + url in "".join(row.rstrip() for row in rows)
    assert not any("…" in row for row in rows)


def test_wrap_cuts_by_cells_and_never_loops_on_a_char_wider_than_the_width() -> None:
    assert text.wrap("abcdefg", 3) == ["abc", "def", "g"]
    assert text.wrap("漢字🎉", 4) == ["漢字", "🎉"]
    assert "".join(text.wrap("漢字", 1)) == "漢字"
    assert text.wrap("", 5) == [""]
