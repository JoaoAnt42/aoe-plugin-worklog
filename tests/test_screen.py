import json
import re
import tomllib
import unicodedata
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import pytest

from tests.builders import DASH, column_values, draw, listings_of, open_pr, overview_table, own_pr, repo
from worklog_terminal import model, screen, text
from worklog_terminal.app import App
from worklog_terminal.tasks_cli import Outcome

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
HOSTILE = "a\x1b[2J\x1b]0;title\x07\x1bPx\x1b\\\x9b5mb\u202ec\r\nd\x00\u200b"
HOSTILE_PROJECT = f"Acme{HOSTILE}"
HEADING = re.compile(r"^\s*((?:me|blocked|review|running|later|asked|prs) \(\d+\))\s*$")
BLOCKER = model.Blocker(id=1, who="Ana", what="review", since="2026-12-01")
LONG = " ".join(f"word{n}" for n in range(30))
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
LONG_COUNTS = ["me", "blocked", "review", "running", "later", "asked", "prs", "open"]
SHORT_COUNTS = ["me", "blk", "rev", "run", "ltr", "ask", "prs", "opn"]
LONG_SETTINGS = ["auto", "active"]
SHORT_SETTINGS = ["auto", "act"]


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
        match = re.match(r"^[> ]\s*#(\d+)\b", row)
        heading = HEADING.match(row)
        if match:
            out.append(int(match[1]))
        elif heading:
            out.append(heading[1])
    return out


def view_at(level: str, selected: int | None = None, project: str = "Acme", **extra: object) -> model.ViewState:
    return model.ViewState(
        project=project,
        project_open=level != "overview",
        selected=selected,
        detail=level == "detail",
        **extra,  # type: ignore[arg-type]
    )


def bucketed(project: str, first_id: int, **counts: int) -> list[model.Task]:
    kinds: dict[str, dict[str, object]] = {
        "me": {"status": "todo"},
        "blocked": {"blockers": (BLOCKER,)},
        "review": {"status": "pending"},
        "running": {},
        "later": {"status": "followup"},
    }
    tasks: list[model.Task] = []
    for name, fields in kinds.items():
        for _ in range(counts.get(name, 0)):
            tasks.append(make_task(first_id + len(tasks), project=project, **fields))
    return tasks


def indent_of(row: str) -> int:
    return len(row) - len(row.lstrip())


def render(
    tasks: list[model.Task],
    view: model.ViewState | None = None,
    cols: int = 80,
    rows: int = 40,
) -> list[str]:
    return screen.frame(view or model.ViewState(), tasks, cols, rows, NOW)


def counts_rows(rows: list[str], columns: list[str] = LONG_COUNTS) -> list[list[str | None]]:
    return [[name, *values] for name, values in column_values(rows, *columns).items()]


def ends_by_column(header: str, row: str, columns: list[str]) -> list[int]:
    ends = dict(zip(header.split(), (match.end() for match in re.finditer(r"\S+", row[1:])), strict=True))
    return [ends[column] for column in columns]


def test_clean_strips_every_escape_and_control_character() -> None:
    assert text.clean(HOSTILE) == "abc d"


def test_cells_counts_wide_characters_as_two() -> None:
    assert text.cells("abc") == 3
    assert text.cells("漢字") == 4
    assert text.cells("🎉") == 2


@pytest.mark.parametrize("level", ["overview", "project", "detail"])
@pytest.mark.parametrize(
    ("count", "expected"),
    [(0, "nothing needs you"), (1, "1 needs you"), (2, "2 need you")],
)
def test_first_row_says_how_many_tasks_need_you_on_every_level(level: str, count: int, expected: str) -> None:
    tasks = [make_task(i, status="todo") for i in range(1, count + 1)]
    tasks.append(make_task(99, status="ongoing"))
    assert render(tasks, view_at(level, 99))[0].startswith(expected)


def test_overview_with_no_tasks_says_no_tasks_and_nothing_needs_you() -> None:
    rows = render([], view_at("overview"))
    assert rows[0].startswith("nothing needs you")
    assert any("no tasks" in row for row in rows[1:-1])


def test_overview_has_a_header_and_one_aligned_count_row_per_project_sorted_ignoring_case() -> None:
    tasks = [
        *bucketed("Zeta", 100, review=1),
        *bucketed("Acme", 1, me=1, blocked=1, running=12),
        make_task(50, project="Acme", subproject="web"),
        *bucketed("beta", 200, blocked=3, later=2),
    ]
    rows = render(tasks, view_at("overview", project="beta"), cols=80, rows=20)
    header = rows[1]
    assert header.split() == ["project", *LONG_SETTINGS, *LONG_COUNTS]
    body = rows[2:5]
    assert counts_rows(rows)[:3] == [
        ["Acme", "1", "1", "·", "13", "·", "·", "·", DASH],
        ["beta", "·", "3", "·", "·", "2", "·", "·", DASH],
        ["Zeta", "·", "·", "1", "·", "·", "·", "·", DASH],
    ]
    for row in body:
        columns = [*LONG_SETTINGS, *LONG_COUNTS]
        assert ends_by_column(header, row, columns) == ends_by_column(header, header, columns)
    assert [row[0] for row in body] == [" ", ">", " "]
    assert "web" not in "\n".join(rows)


def test_overview_cuts_a_long_project_name_before_any_count() -> None:
    name = "P" + "x" * 59
    rows = render(
        bucketed(name, 1, me=1, blocked=2, review=3, running=4, later=5), view_at("overview", project=name), cols=56
    )
    assert rows[1].split() == ["project", *SHORT_SETTINGS, *SHORT_COUNTS]
    [[cut, *counts]] = counts_rows(rows, SHORT_COUNTS)
    assert cut.startswith("Pxx")
    assert cut.endswith("…")
    assert counts == ["1", "2", "3", "4", "5", "·", "·", DASH]


def test_project_view_names_the_project_then_lists_each_non_empty_bucket_with_its_task_rows() -> None:
    tasks = [
        make_task(2, status="todo", subproject="web", title="Fix login"),
        make_task(1, status="todo", title="Write spec"),
        make_task(3, blockers=(BLOCKER,), title="Stuck job"),
        make_task(5, title="Busy job"),
        make_task(6, status="followup", title="Parked job"),
        make_task(7, project="Zeta", title="Elsewhere"),
    ]
    rows = render(tasks, view_at("project", 2))
    assert "Acme" in rows[1]
    assert outline(rows) == ["me (2)", 1, 2, "blocked (1)", 3, "running (1)", 5, "later (1)", 6]
    assert task_row(rows, 2)[1:].strip() == "#2 [web] Fix login"
    assert task_row(rows, 1)[1:].strip() == "#1 Write spec"
    assert "Elsewhere" not in "\n".join(rows)
    assert task_row(rows, 2).startswith(">")
    assert sum(row.startswith(">") for row in rows) == 1
    assert all(task_row(rows, other).startswith(" ") for other in (1, 3, 5, 6))


def test_project_view_cuts_a_long_title_to_one_row() -> None:
    rows = render([make_task(1, title="x" * 100)], view_at("project", 1), cols=30, rows=10)
    row = task_row(rows, 1)
    assert row.rstrip().endswith("…")
    assert sum("xxxx" in each for each in rows) == 1


def test_project_view_writes_blockers_waiting_and_followups_under_the_task_in_that_order() -> None:
    task = make_task(
        1,
        title="Busy job",
        waiting="the vendor's answer",
        blockers=(
            model.Blocker(id=41, who="Ana", what="legal review", since="2026-12-01"),
            model.Blocker(id=42, who="Bo", what="budget sign-off", since=None),
        ),
        followups=(
            model.FollowUp(id=51, when="now", what="ping the vendor"),
            model.FollowUp(id=52, when="2999-01-01", what="check the invoice"),
        ),
    )
    rows = render([task, make_task(2, title="Other job")], view_at("project", 2))
    start = rows.index(task_row(rows, 1))
    lines = [row.strip() for row in rows[start + 1 : start + 6]]
    assert lines == [
        "Ana: legal review · since 2026-12-01",
        "Bo: budget sign-off · since ?",
        "waiting: the vendor's answer",
        "now: ping the vendor [due]",
        "2999-01-01: check the invoice",
    ]
    assert all(indent_of(row) >= rows[start].index("#") for row in rows[start + 1 : start + 6])


@pytest.mark.parametrize(
    ("fields", "line"),
    [
        (
            {"blockers": (model.Blocker(id=1, who="Ana", what=LONG, since="2026-12-01"),)},
            f"Ana: {LONG} · since 2026-12-01",
        ),
        ({"waiting": LONG}, f"waiting: {LONG}"),
        ({"followups": (model.FollowUp(id=1, when="2999-01-01", what=LONG),)}, f"2999-01-01: {LONG}"),
    ],
    ids=["blocker", "waiting", "followup"],
)
def test_project_view_wraps_a_long_detail_line_keeping_its_indent(fields: dict, line: str) -> None:
    rows = render([make_task(1, **fields)], view_at("project", 1), cols=40, rows=30)
    start = rows.index(task_row(rows, 1))
    block = []
    for row in rows[start + 1 : -1]:
        if not row.strip():
            break
        block.append(row)
    assert len(block) > 1
    indent = indent_of(block[0])
    assert indent > 0
    assert all(indent_of(row) == indent for row in block)
    assert all(not row[indent:].startswith(" ") for row in block)
    assert " ".join(row.strip() for row in block) == line


def test_project_view_cuts_a_word_wider_than_the_row_at_the_width_and_keeps_every_row_in_bounds() -> None:
    url = "https://example.com/" + "".join(str(n % 10) for n in range(90))
    line = f"waiting: see {url} today"
    rows = render([make_task(1, waiting=f"see {url} today")], view_at("project", 1), cols=40, rows=30)
    start = rows.index(task_row(rows, 1))
    block = []
    for row in rows[start + 1 : -1]:
        if not row.strip():
            break
        block.append(row)
    indent = indent_of(block[0])
    width = 40 - indent
    assert all(text.cells(row) == 40 for row in block)
    assert all(indent_of(row) == indent for row in block)
    assert all(not row[indent:].startswith(" ") for row in block)
    assert "".join(row.replace(" ", "") for row in block) == line.replace(" ", "")
    pieces = [row.strip() for row in block if "0123" in row or "https" in row]
    assert len(pieces) > 1
    assert all(text.cells(piece) == width for piece in pieces[:-1])
    assert not any("…" in row for row in block)


def test_last_row_is_the_status_line() -> None:
    rows = render([make_task(1)], model.ViewState(status="tasks: boom"))
    assert rows[-1].startswith("tasks: boom")


def test_last_row_is_the_prompt_and_its_text_when_a_prompt_is_open() -> None:
    view = model.ViewState(status="old status", prompt="waiting: ", prompt_text="Ana")
    rows = render([make_task(1)], view)
    assert rows[-1].startswith("waiting: Ana")
    assert "old status" not in rows[-1]


@pytest.mark.parametrize(
    ("selected", "details", "rows"),
    [(1, 0, 12), (50, 0, 12), (100, 0, 12), (1, 2, 12), (50, 2, 12), (100, 2, 12), (50, 12, 8), (50, 8, 12)],
)
def test_long_project_view_scrolls_to_keep_the_selected_task_and_its_detail_on_screen(
    selected: int, details: int, rows: int
) -> None:
    tasks = [
        make_task(
            i,
            blockers=tuple(
                model.Blocker(id=n, who="Ana", what=f"<t{i}b{n}>", since="2026-12-01") for n in range(details)
            ),
        )
        for i in range(1, 101)
    ]
    got = render(tasks, view_at("project", selected), rows=rows)
    assert len(got) == rows
    assert task_row(got, selected).startswith(">")
    assert sum(row.startswith(">") for row in got) == 1
    if details + 1 <= rows - 3:
        joined = "\n".join(got)
        assert all(f"<t{selected}b{n}>" in joined for n in range(details))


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
    view = view_at("detail", 7, detail_index=index)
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
            project=HOSTILE_PROJECT,
            subproject=HOSTILE,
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
        view_at("overview", project=HOSTILE_PROJECT),
        view_at("overview"),
        view_at("project", 1, project=HOSTILE_PROJECT),
        view_at("project", 4),
        view_at("detail", 1, project=HOSTILE_PROJECT),
        view_at("detail", 1, project=HOSTILE_PROJECT, detail_index=1),
        view_at("project", 1, project=HOSTILE_PROJECT, prompt="waiting: ", prompt_text=wide_text()),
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
    rows = render([task], view_at("detail", 7), cols=60)
    assert all(text.cells(row) == 60 for row in rows)
    assert "link: " + url in "".join(row.rstrip() for row in rows)
    assert not any("…" in row for row in rows)


def test_wrap_cuts_by_cells_and_never_loops_on_a_char_wider_than_the_width() -> None:
    assert text.wrap("abcdefg", 3) == ["abc", "def", "g"]
    assert text.wrap("漢字🎉", 4) == ["漢字", "🎉"]
    assert "".join(text.wrap("漢字", 1)) == "漢字"
    assert text.wrap("", 5) == [""]


def test_wrap_breaks_at_word_boundaries_and_drops_the_space_it_broke_on() -> None:
    assert text.wrap("aaa bbb ccc", 7) == ["aaa bbb", "ccc"]
    assert text.wrap("aaa bbb", 3) == ["aaa", "bbb"]
    assert text.wrap("aaa bbb ccc ddd", 8) == ["aaa bbb", "ccc ddd"]
    assert text.wrap("aaa bbb", 7) == ["aaa bbb"]
    assert text.wrap("aaaaa  bbbb", 5) == ["aaaaa", "bbbb"]
    assert text.wrap(text.clean("aaaa bbb.\tccc ddd eee"), 10) == ["aaaa bbb.", "ccc ddd", "eee"]


PR_URL = "https://github.com/acme/app/pull/"
MANIFEST = tomllib.loads((Path(__file__).parents[1] / "aoe-plugin.toml").read_text())
WAITING = re.compile(MANIFEST["agent_integrations"][0]["detection"]["pane"][0]["regex"])


def listed(
    number: int,
    title: str,
    committed_at: str = "2026-12-17T10:00:00+00:00",
    *,
    author: str = "bea",
    opened: bool = False,
    asked: bool = False,
) -> dict:
    return {
        "url": f"{PR_URL}{number}",
        "title": title,
        "author": author,
        "committed_at": committed_at,
        "opened": opened,
        "asked": asked,
    }


def test_overview_counts_prs_per_project_and_gives_a_row_to_one_with_only_prs_or_a_read_error() -> None:
    without_asked = listed(2, "two")
    del without_asked["asked"]
    listings = listings_of(
        repo("acme/app", "Acme", listed(1, "one", asked=True), without_asked),
        repo("acme/web", "Acme", listed(3, "three")),
        repo("beta/app", "beta", listed(4, "four", asked=True)),
        repo("gone/app", "Gone", error="boom"),
    )
    tasks = [*bucketed("Zeta", 100, review=1), *bucketed("Acme", 1, me=1)]
    rows = screen.frame(view_at("overview", project="beta"), tasks, 80, 20, NOW, listings)
    assert rows[1].split() == ["project", *LONG_SETTINGS, *LONG_COUNTS]
    body = counts_rows(rows)
    assert body[0] == ["Acme", "1", "·", "·", "·", "·", "1", "2", DASH]
    assert body[1] == ["beta", "·", "·", "·", "·", "·", "1", "·", DASH]
    assert body[2][:6] == ["Gone", "·", "·", "·", "·", "·"]
    assert body[3] == ["Zeta", "·", "·", "1", "·", "·", "·", "·", DASH]


def test_project_view_lists_asked_then_prs_newest_first_marks_the_opened_one_and_names_the_unread_repo() -> None:
    listings = listings_of(
        repo(
            "acme/app",
            "Acme",
            listed(1, "Oldest change", "2026-12-01T10:00:00+00:00"),
            listed(2, "Newest change", "2026-12-17T10:00:00+00:00"),
        ),
        repo("acme/web", "Acme", listed(3, "Middle change", "2026-12-10T10:00:00+00:00", opened=True)),
        repo(
            "acme/api",
            "Acme",
            listed(5, "Older request", "2026-11-01T10:00:00+00:00", asked=True),
            listed(6, "Newer request", "2026-11-20T10:00:00+00:00", asked=True),
        ),
        repo("acme/locked", "Acme", error="boom"),
        repo("zeta/app", "Zeta", listed(4, "Elsewhere change")),
    )
    tasks = [make_task(1, status="todo"), make_task(6, status="followup")]
    view = model.ViewState(project="Acme", project_open=True, selected=f"{PR_URL}3")
    rows = screen.frame(view, tasks, 200, 40, NOW, listings)
    assert outline(rows)[:6] == ["me (1)", 1, "later (1)", 6, "asked (2)", "prs (3)"]

    def at(part: str) -> int:
        return next(index for index, row in enumerate(rows) if part in row)

    assert at("asked (2)") < at("Newer request") < at("Older request") < at("prs (3)")
    assert at("prs (3)") < at("Newest change") < at("Middle change") < at("Oldest change")
    opened = [index for index, row in enumerate(rows) if "opened" in row]
    assert opened
    assert all(at("Middle change") <= index < at("Oldest change") for index in opened)
    assert any("acme/locked" in row for row in rows)
    assert "Elsewhere change" not in "\n".join(rows)
    marked = [row for row in rows if row.startswith(">")]
    assert len(marked) == 1
    assert "Middle change" in marked[0]


def app_reading(tasks: list[model.Task], to_review: dict) -> App:
    listed_tasks = json.dumps([asdict(task) for task in tasks])
    app = App(
        run=lambda argv: Outcome(ok=True, stdout=listed_tasks if argv[0] == "list" else "[]", error=""),
        now=lambda: NOW,
        run_aoe=lambda argv: Outcome(ok=True, stdout="[]", error=""),
        spawn=lambda argv: pytest.fail("nothing to spawn"),
        read_to_review=lambda: (json.dumps(to_review), NOW),
    )
    app.reload()
    return app


def test_prs_waiting_on_me_add_to_needs_you_open_prs_do_not_and_no_pr_text_reads_as_waiting() -> None:
    prs = [
        listed(1, "1 needs you", author="2 need you", asked=True),
        listed(2, "x\r\n3 need you", author="bea\n4 needs you", asked=True),
        *(
            listed(10 + n, f"{'w' * n} 1 needs you", author=f"{'w' * n} 1 needs you", asked=n % 2 == 0)
            for n in range(1, 60)
        ),
    ]
    linked = own_pr(f"{PR_URL}99", "1 needs you", "z\n5 need you " + "1 needs you " * 20)
    mine = [
        own_pr(f"{PR_URL}101", "1 needs you", "2 need you"),
        own_pr(f"{PR_URL}102", "x\r\n3 need you", "y\n4 needs you"),
        own_pr(f"{PR_URL}103", "1 needs you " * 20, "w 1 needs you " * 20),
    ]
    acme = repo("acme/app", "Acme", *prs, mine=[linked, *mine])
    listings = listings_of(acme)
    tasks = [make_task(1, status="todo"), make_task(2, status="pending", links=(model.Link(linked["url"], None),))]
    details = [
        model.ViewState(project="Acme", project_open=True, detail=True, selected=pr["url"]) for pr in (*prs, *mine)
    ]
    views = [view_at("overview"), view_at("project", 1), view_at("detail", 2), *details]
    assert "1 needs you" in "\n".join(screen.frame(views[1], tasks, 200, 400, NOW, listings)[1:])
    for view in views:
        for cols in range(11, 81):
            rows = screen.frame(view, tasks, cols, 400, NOW, listings)
            assert rows[0].startswith("36 need you")
            assert [index for index, row in enumerate(rows) if WAITING.search(row)] == [0], cols
    titles = [f"1 needs you {HOSTILE}", "x\r\n3 need you", *(f"{'w' * n} 1 needs you" for n in range(1, 60))]
    mine_open = [open_pr(f"{PR_URL}{200 + n}", title, "acme/app") for n, title in enumerate(titles)]
    app = app_reading(tasks, {"repos": [acme], "open": {"prs": mine_open, "errors": []}})
    app.key("o")
    assert any("1 needs you" in row for row in draw(app, NOW, 200, 400)[1:])
    for cols in range(11, 81):
        rows = draw(app, NOW, cols, 400)
        assert rows[0].startswith("36 need you")
        assert [index for index, row in enumerate(rows) if WAITING.search(row)] == [0], cols
        assert all(row.isprintable() for row in rows), cols


def test_a_pr_listed_twice_is_counted_and_shown_once() -> None:
    twice = listed(2, "Twice listed", asked=True)
    unasked = listed(2, "Twice listed")
    listings = listings_of(
        repo("acme/app", "Acme", unasked, listed(1, "Older change", "2026-12-01T10:00:00+00:00"), twice),
        repo("acme/fork", "Acme", twice),
        repo("beta/app", "Beta", twice),
    )
    overview = screen.frame(view_at("overview"), [], 80, 20, NOW, listings)
    assert overview[0].startswith("1 needs you")
    assert column_values(overview, "asked", "prs") == {"Acme": ("1", "1"), "Beta": ("1", "·")}
    rows = screen.frame(model.ViewState(project="Acme", project_open=True), [], 80, 20, NOW, listings)
    assert outline(rows) == ["asked (1)", "prs (1)"]
    assert sum("Twice listed" in row for row in rows) == 1
    assert [pr.url for _, pr in model.waiting_prs(listings, "Acme")] == [f"{PR_URL}2", f"{PR_URL}1"]


def test_project_view_shows_each_pr_with_its_repo_and_author_and_why_a_repo_was_not_read() -> None:
    listings = listings_of(
        repo("acme/app", "Acme", listed(1, "one", author="cy")),
        repo("acme/locked", "Acme", error="gh: no token"),
    )
    rows = screen.frame(model.ViewState(project="Acme", project_open=True), [], 80, 20, NOW, listings)
    shown = [row.strip() for row in rows]
    assert "acme/app · cy" in shown
    assert "could not read acme/locked: gh: no token" in shown


@pytest.mark.parametrize("cols", [20, 41, 80])
def test_each_unread_repo_takes_one_line_cut_to_the_width(cols: int) -> None:
    listings = listings_of(
        repo("a/one", "Acme", error="; ".join(["a very long failure"] * 30)),
        repo("a/two", "Acme", error="boom\nagain"),
    )
    rows = screen.frame(model.ViewState(project="Acme", project_open=True), [], cols, 6, NOW, listings)
    body = [row.rstrip() for row in rows[2:-1] if row.strip()]
    assert len(body) == 2
    assert body[0].startswith("      could not")
    assert body[0].endswith("…")
    assert body[1].startswith("      could not")
    assert all(text.cells(row) <= cols for row in body)


@pytest.mark.parametrize(
    ("cols", "counts", "settings"),
    [(71, LONG_COUNTS, LONG_SETTINGS), (70, SHORT_COUNTS, SHORT_SETTINGS)],
)
def test_overview_shortens_the_headers_when_project_names_would_get_under_ten_characters(
    cols: int, counts: list[str], settings: list[str]
) -> None:
    name = "Abcdefghij"
    tasks = bucketed(name, 1, me=1, blocked=2, review=3, running=4, later=5)
    listings = listings_of(repo("acme/app", name, listed(1, "one", asked=True)))
    rows = screen.frame(view_at("overview", project=name), tasks, cols, 10, NOW, listings)
    assert rows[1].split() == ["project", *settings, *counts]
    assert counts_rows(rows, counts) == [[name, "1", "2", "3", "4", "5", "1", "·", DASH]]
    assert ends_by_column(rows[1], rows[2], counts) == ends_by_column(rows[1], rows[1], counts)


@pytest.mark.parametrize(
    ("committed_at", "age"),
    [
        ("2026-12-18T10:00:00+00:00", "newest commit 0 days ago"),
        ("2026-12-17T10:00:00+00:00", "newest commit 1 day ago"),
        ("2026-12-16T10:00:00+00:00", "newest commit 2 days ago"),
    ],
)
def test_pr_detail_says_the_age_of_the_newest_commit_in_days(committed_at: str, age: str) -> None:
    listings = listings_of(repo("acme/app", "Acme", listed(1, "one", committed_at)))
    view = model.ViewState(project="Acme", project_open=True, detail=True, selected=f"{PR_URL}1")
    rows = screen.frame(view, [], 80, 20, NOW, listings)
    assert age in [row.strip() for row in rows]


def overview_me_counts(tasks: list[model.Task], listings: list[model.Listing]) -> dict[str, str]:
    rows = screen.frame(model.ViewState(), tasks, 80, 20, NOW, listings)
    return {name: cells["me"] for name, cells in overview_table(rows).items()}


@pytest.mark.parametrize(
    ("project", "status"),
    [("Acme", "pending"), ("Zeta", "pending"), ("Acme", "todo")],
    ids=["same-project", "other-project", "already-needs-you"],
)
def test_a_task_linking_my_prs_is_listed_under_me_once_with_a_line_for_each_pr(project: str, status: str) -> None:
    links = (model.Link(f"{PR_URL}7", None), model.Link(f"{PR_URL}8", None))
    tasks = [make_task(1, project=project, status=status, links=links)]
    mine = [
        own_pr(f"{PR_URL}7", "First change", "red CI after 3 rounds"),
        own_pr(f"{PR_URL}8", "Second change", "feedback not delivered: launch cap"),
    ]
    listings = listings_of(repo("acme/app", "Acme", mine=mine))
    rows = screen.frame(view_at("project", 1, project=project), tasks, 80, 20, NOW, listings)
    assert outline(rows) == ["me (1)", 1]
    shown = [row.strip() for row in rows]
    assert "PR #7: red CI after 3 rounds" in shown
    assert "PR #8: feedback not delivered: launch cap" in shown
    assert "change" not in "\n".join(rows)
    assert rows[0].startswith("1 needs you")
    assert overview_me_counts(tasks, listings) == {project: "1"}
    detail = [row.strip() for row in screen.frame(view_at("detail", 1, project=project), tasks, 80, 20, NOW, listings)]
    assert "PR #7: red CI after 3 rounds" in detail
    assert "PR #8: feedback not delivered: launch cap" in detail


def test_a_pr_of_mine_that_no_task_links_is_one_row_under_me_and_gives_its_project_a_row() -> None:
    twice = own_pr(f"{PR_URL}7", "Listed twice")
    listings = listings_of(
        repo("acme/app", "Acme", mine=[twice, twice]),
        repo("acme/fork", "Acme", mine=[twice]),
        repo("beta/app", "Beta", mine=[own_pr(f"{PR_URL}8", "Without tasks")]),
    )
    tasks = [make_task(1, status="todo")]
    assert screen.frame(view_at("overview"), tasks, 80, 20, NOW, listings)[0].startswith("3 need you")
    assert overview_me_counts(tasks, listings) == {"Acme": "2", "Beta": "1"}
    rows = screen.frame(view_at("project", 1), tasks, 80, 20, NOW, listings)
    assert outline(rows) == ["me (2)", 1]
    assert sum("Listed twice" in row for row in rows) == 1
    alone = screen.frame(model.ViewState(project="Beta", project_open=True), tasks, 80, 20, NOW, listings)
    assert outline(alone) == ["me (1)"]
    assert any("Without tasks" in row for row in alone)
    assert any("PR #8: feedback not delivered: launch cap" in row for row in alone)


def project_tasks(*names: str) -> list[model.Task]:
    return [make_task(number, project=name) for number, name in enumerate(names, 1)]


def test_the_auto_column_reads_on_ask_or_off_from_the_repos_of_the_project() -> None:
    listings = listings_of(
        repo("acme/on", "On", auto_review="on", paused=False),
        repo("acme/requested", "Requested", auto_review="requested", paused=False),
        repo("acme/off", "Off", auto_review="off", paused=False),
    )
    rows = screen.frame(model.ViewState(), project_tasks("On", "Requested", "Off"), 80, 20, NOW, listings)
    assert column_values(rows, "auto") == {"Off": ("off",), "On": ("on",), "Requested": ("ask",)}


def test_differing_repos_read_part_and_one_repo_not_paused_reads_active_ignoring_repos_without_values() -> None:
    listings = listings_of(
        repo("a/one", "Differ", auto_review="on", paused=True),
        repo("a/two", "Differ", auto_review="requested", paused=False),
        repo("b/one", "Paused", auto_review="off", paused=True),
        repo("b/two", "Paused", auto_review="off", paused=True),
        repo("c/one", "Running", auto_review="on", paused=False),
        repo("c/two", "Running", error="rejected"),
        repo("d/one", "Stopped", error="rejected"),
        repo("d/two", "Stopped", auto_review="on", paused=True),
        repo("e/one", "Unset", error="rejected"),
    )
    tasks = project_tasks("Bare", "Differ", "Paused", "Running", "Stopped", "Unset")
    rows = screen.frame(model.ViewState(), tasks, 80, 20, NOW, listings)
    assert column_values(rows, "auto", "active") == {
        "Bare": (DASH, DASH),
        "Differ": ("part", "yes"),
        "Paused": ("off", "no"),
        "Running": ("on", "yes"),
        "Stopped": ("on", "no"),
        "Unset": (DASH, DASH),
    }


PHONE_PROJECTS = {
    "Acme": ("requested", False, "ask", "yes"),
    "SideThings": ("on", True, "on", "no"),
    "Zeta": ("off", False, "off", "yes"),
}


def phone_listings() -> list[model.Listing]:
    acme_prs = [listed(1, "one", asked=True), listed(2, "two"), listed(3, "three")]
    return listings_of(
        *(
            repo(f"org/{name}", name, *(acme_prs if name == "Acme" else []), auto_review=auto, paused=paused)
            for name, (auto, paused, _, _) in PHONE_PROJECTS.items()
        )
    )


def phone_tasks() -> list[model.Task]:
    return [
        *bucketed("Acme", 1, me=1, blocked=2, review=3, running=4, later=5),
        *bucketed("SideThings", 100, running=12),
        *bucketed("Zeta", 200, review=1),
    ]


@pytest.mark.parametrize("cols", [60, 71, 80, 200])
def test_from_60_columns_each_project_is_one_line_with_both_values_and_every_count(cols: int) -> None:
    rows = screen.frame(model.ViewState(), phone_tasks(), cols, 20, NOW, phone_listings())
    long = cols >= 71
    counts = LONG_COUNTS if long else SHORT_COUNTS
    settings = LONG_SETTINGS if long else SHORT_SETTINGS
    assert sum(bool(row.strip()) for row in rows[2:-1]) == len(PHONE_PROJECTS)
    assert counts_rows(rows, [*settings, *counts]) == [
        ["Acme", "ask", "yes", "1", "2", "3", "4", "5", "1", "2", DASH],
        ["SideThings", "on", "no", "·", "·", "·", "12", "·", "·", "·", DASH],
        ["Zeta", "off", "yes", "·", "·", "1", "·", "·", "·", "·", DASH],
    ]


def test_at_40_columns_each_project_is_a_name_line_with_both_values_then_a_counts_line() -> None:
    rows = screen.frame(model.ViewState(), phone_tasks(), 40, 30, NOW, phone_listings())
    assert all(text.cells(row) == 40 for row in rows)
    drawn = [row[1:].split() for row in rows]
    found = {
        words[0]: (words[1:], drawn[index + 1])
        for index, words in enumerate(drawn[:-1])
        if words and words[0] in PHONE_PROJECTS
    }
    assert found == {
        "Acme": (["ask", "yes"], ["1", "2", "3", "4", "5", "1", "2", DASH]),
        "SideThings": (["on", "no"], ["·", "·", "·", "12", "·", "·", "·", DASH]),
        "Zeta": (["off", "yes"], ["·", "·", "1", "·", "·", "·", "·", DASH]),
    }
    labels, counts = rows[1:3]
    for name_line, count_line in zip(rows[3:9:2], rows[4:9:2], strict=True):
        assert ends_by_column(labels, name_line, SHORT_SETTINGS) == ends_by_column(labels, labels, SHORT_SETTINGS)
        assert ends_by_column(counts, count_line, SHORT_COUNTS) == ends_by_column(counts, counts, SHORT_COUNTS)


@pytest.mark.parametrize(("cols", "lines"), [(51, 2), (52, 1)])
def test_a_project_takes_two_lines_when_its_name_would_get_under_ten_characters(cols: int, lines: int) -> None:
    rows = screen.frame(view_at("overview"), project_tasks("Acme"), cols, 10, NOW)
    assert len([row for row in rows[1:-1] if row.strip()]) == 2 * lines
    assert [row[0] for row in rows[1 + lines : 1 + 2 * lines]] == [">", " "][:lines]


@pytest.mark.parametrize("height", [7, 8, 9, 10, 11])
def test_at_40_columns_a_scrolled_overview_starts_on_a_name_line_and_shows_the_selected_counts(height: int) -> None:
    names = [f"Proj{number:02d}" for number in range(10)]
    tasks = project_tasks(*names)
    for selected in names:
        rows = screen.frame(view_at("overview", project=selected), tasks, 40, height, NOW)
        drawn = [row[1:].split() for row in rows[1:-1]]
        kinds = [
            "name" if words[0] in names else "counts"
            for words in drawn
            if words and (words[0] in names or all(word in ("·", DASH) or word.isdigit() for word in words))
        ]
        assert kinds[:2] == ["name", "counts"], (selected, rows)
        at = next((index for index, row in enumerate(rows) if row.startswith(">")), None)
        assert at is not None, (selected, rows)
        assert rows[at][1:].split()[0] == selected
        assert rows[at + 1][1:].split() == ["·", "·", "·", "1", "·", "·", "·", DASH], (selected, rows)
