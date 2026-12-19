import copy
import json
import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from worklog_terminal import model

NOON = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
PLUS_THREE = timezone(timedelta(hours=3))

VALID_TASK = {
    "id": 7,
    "project": "Acme",
    "subproject": None,
    "status": "ongoing",
    "title": "Ship it",
    "waiting": None,
    "plan": None,
    "links": [{"url": "https://example.com/pr/1", "label": None}],
    "blockers": [{"id": 3, "who": "Ana", "what": "review", "since": "2026-12-01"}],
    "followups": [{"id": 5, "when": "Now", "what": "ping"}],
}


def task_json(**overrides: object) -> dict:
    task = copy.deepcopy(VALID_TASK)
    task.update(overrides)
    return task


def parse_one(**overrides: object) -> model.Task:
    parsed = model.parse_tasks(json.dumps([task_json(**overrides)]))
    assert isinstance(parsed, list)
    return parsed[0]


def followup_when(when: str) -> model.FollowUp:
    return parse_one(followups=[{"id": 1, "when": when, "what": "x"}]).followups[0]


@pytest.fixture
def local_time_is_utc_plus_3() -> Iterator[None]:
    previous = os.environ.get("TZ")
    os.environ["TZ"] = "UTC-3"
    time.tzset()
    yield
    if previous is None:
        del os.environ["TZ"]
    else:
        os.environ["TZ"] = previous
    time.tzset()


def test_parse_tasks_reads_every_field_and_accepts_nulls() -> None:
    task = parse_one()
    assert (task.id, task.project, task.subproject, task.status, task.title) == (
        7,
        "Acme",
        None,
        "ongoing",
        "Ship it",
    )
    assert task.waiting is None
    assert task.plan is None
    assert [(link.url, link.label) for link in task.links] == [("https://example.com/pr/1", None)]
    assert [(b.id, b.who, b.what, b.since) for b in task.blockers] == [(3, "Ana", "review", "2026-12-01")]
    assert [(f.id, f.when, f.what) for f in task.followups] == [(5, "Now", "ping")]


def test_parse_tasks_reads_set_nullable_fields() -> None:
    task = parse_one(subproject="web", waiting="Joao", plan="/p/plan.md")
    assert (task.subproject, task.waiting, task.plan) == ("web", "Joao", "/p/plan.md")


def test_parse_tasks_ignores_unknown_fields_on_tasks_and_followups() -> None:
    extra_followup = {"id": 5, "when": "Now", "what": "ping", "after_pr": "x", "env": {"A": "b"}, "delay_days": 2}
    parsed = model.parse_tasks(json.dumps([task_json(followups=[extra_followup], aoe="s", created_at="t")]))
    assert isinstance(parsed, list)
    assert parsed[0].followups[0].what == "ping"


def test_parse_tasks_empty_list_is_no_tasks() -> None:
    assert model.parse_tasks("[]") == []


def test_parse_tasks_keeps_the_order_of_the_reply() -> None:
    parsed = model.parse_tasks(json.dumps([task_json(id=9), task_json(id=2)]))
    assert isinstance(parsed, list)
    assert [t.id for t in parsed] == [9, 2]


def without(key: str) -> dict:
    task = task_json()
    del task[key]
    return task


MALFORMED_TASKS = [
    pytest.param("not json", "json", id="not-json"),
    pytest.param("", "json", id="empty-input"),
    pytest.param(json.dumps({"id": 1}), "list", id="not-a-list"),
    pytest.param(json.dumps([without("id")]), "id", id="missing-id"),
    pytest.param(json.dumps([without("project")]), "project", id="missing-project"),
    pytest.param(json.dumps([without("status")]), "status", id="missing-status"),
    pytest.param(json.dumps([without("title")]), "title", id="missing-title"),
    pytest.param(json.dumps([task_json(id="7")]), "id", id="id-is-a-string"),
    pytest.param(json.dumps([task_json(id=True)]), "id", id="id-is-a-bool"),
    pytest.param(json.dumps([task_json(project=5)]), "project", id="project-is-a-number"),
    pytest.param(json.dumps([task_json(status=None)]), "status", id="status-is-null"),
    pytest.param(json.dumps([task_json(title=["x"])]), "title", id="title-is-a-list"),
    pytest.param(json.dumps([task_json(subproject=5)]), "subproject", id="subproject-is-a-number"),
    pytest.param(json.dumps([task_json(waiting=5)]), "waiting", id="waiting-is-a-number"),
    pytest.param(json.dumps([task_json(plan=["x"])]), "plan", id="plan-is-a-list"),
    pytest.param(json.dumps([task_json(links="x")]), "links", id="links-is-a-string"),
    pytest.param(json.dumps([task_json(links=["x"])]), "links", id="links-holds-a-string"),
    pytest.param(json.dumps([task_json(blockers={})]), "blockers", id="blockers-is-an-object"),
    pytest.param(json.dumps([task_json(blockers=[1])]), "blockers", id="blockers-holds-a-number"),
    pytest.param(json.dumps([task_json(followups=None)]), "followups", id="followups-is-null"),
    pytest.param(json.dumps([task_json(followups=[[]])]), "followups", id="followups-holds-a-list"),
    pytest.param(json.dumps([task_json(links=[{"label": None}])]), "url", id="link-without-url"),
    pytest.param(json.dumps([task_json(links=[{"url": 5, "label": None}])]), "url", id="link-url-is-a-number"),
    pytest.param(
        json.dumps([task_json(blockers=[{"who": "Ana", "what": "x", "since": "s"}])]), "id", id="blocker-without-id"
    ),
    pytest.param(
        json.dumps([task_json(blockers=[{"id": 1, "who": 5, "what": "x", "since": "s"}])]),
        "who",
        id="blocker-who-is-a-number",
    ),
    pytest.param(
        json.dumps([task_json(blockers=[{"id": 1, "who": "Ana", "since": "s"}])]), "what", id="blocker-without-what"
    ),
    pytest.param(json.dumps([task_json(followups=[{"when": "Now", "what": "x"}])]), "id", id="followup-without-id"),
    pytest.param(
        json.dumps([task_json(followups=[{"id": 1, "when": 5, "what": "x"}])]), "when", id="followup-when-is-a-number"
    ),
    pytest.param(
        json.dumps([task_json(followups=[{"id": 1, "when": "Now", "what": None}])]),
        "what",
        id="followup-what-is-null",
    ),
]


@pytest.mark.parametrize(("raw", "reason"), MALFORMED_TASKS)
def test_parse_tasks_returns_a_parse_error_with_a_reason(raw: str, reason: str) -> None:
    result = model.parse_tasks(raw)
    assert isinstance(result, model.ParseError)
    assert reason in str(result).lower()


def test_parse_tasks_one_bad_task_fails_the_whole_reply() -> None:
    result = model.parse_tasks(json.dumps([task_json(id=1), without("title")]))
    assert isinstance(result, model.ParseError)


def test_parse_projects_keeps_the_empty_subproject() -> None:
    raw = json.dumps(
        [
            {"project": "Acme", "subproject": "web", "profile": "acme", "account": "gh"},
            {"project": "Acme", "subproject": "", "profile": "", "account": ""},
        ]
    )
    parsed = model.parse_projects(raw)
    assert isinstance(parsed, list)
    assert [(p.project, p.subproject) for p in parsed] == [("Acme", "web"), ("Acme", "")]


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        pytest.param("nope", "json", id="not-json"),
        pytest.param("{}", "list", id="not-a-list"),
        pytest.param(json.dumps([{"subproject": ""}]), "project", id="missing-project"),
        pytest.param(json.dumps([{"project": 1, "subproject": ""}]), "project", id="project-is-a-number"),
        pytest.param(json.dumps([{"project": "A", "subproject": 5}]), "subproject", id="subproject-is-a-number"),
    ],
)
def test_parse_projects_returns_a_parse_error_with_a_reason(raw: str, reason: str) -> None:
    result = model.parse_projects(raw)
    assert isinstance(result, model.ParseError)
    assert reason in str(result).lower()


DUE_CASES = [
    pytest.param("Now", NOON, True, id="now"),
    pytest.param("now", NOON, True, id="now-lowercase"),
    pytest.param("NOW: after review", NOON, True, id="now-with-a-colon"),
    pytest.param("  now  ", NOON, True, id="now-padded"),
    pytest.param("Nowhere", NOON, False, id="nowhere-is-not-now"),
    pytest.param("2026-12-18 12:00 UTC", NOON, True, id="timed-exactly-now"),
    pytest.param("2026-12-18 11:59 UTC", NOON, True, id="timed-a-minute-ago"),
    pytest.param("2026-12-18 12:01 UTC", NOON, False, id="timed-a-minute-ahead"),
    pytest.param("2026-12-18 after 12:00 UTC", NOON, True, id="timed-after-exactly-now"),
    pytest.param("2026-12-18 AFTER 11:00 utc", NOON, True, id="timed-after-uppercase"),
    pytest.param("2026-12-18 after 13:00 UTC", NOON, False, id="timed-after-ahead"),
    pytest.param(" 2026-12-18 12:00 UTC ", NOON, True, id="timed-padded"),
    pytest.param("2026-12-18 12:00 UTC", datetime(2026, 12, 18, 15, 0, tzinfo=PLUS_THREE), True, id="timed-other-zone"),
    pytest.param(
        "2026-12-18 12:00 UTC", datetime(2026, 12, 18, 14, 59, tzinfo=PLUS_THREE), False, id="timed-other-zone-early"
    ),
    pytest.param("After PR #12 merges", NOON, False, id="merge-condition"),
    pytest.param("Off-peak", NOON, False, id="free-text"),
    pytest.param("2026-13-40", NOON, False, id="invalid-date"),
    pytest.param("2026-12-18 25:00 UTC", NOON, False, id="invalid-time"),
    pytest.param("", NOON, False, id="empty"),
]


@pytest.mark.parametrize(("when", "now", "expected"), DUE_CASES)
def test_is_due_follows_follow_sweeps_offline_rules(when: str, now: datetime, expected: bool) -> None:
    assert model.is_due(followup_when(when), now) is expected


@pytest.mark.usefixtures("local_time_is_utc_plus_3")
def test_is_due_bare_date_is_due_from_local_midnight() -> None:
    followup = followup_when("2026-12-18")
    assert model.is_due(followup, datetime(2026, 12, 17, 20, 59, tzinfo=UTC)) is False
    assert model.is_due(followup, datetime(2026, 12, 17, 21, 0, tzinfo=UTC)) is True


NOT_DUE = [{"id": 1, "when": "After PR #12 merges", "what": "x"}]
DUE = [{"id": 2, "when": "Now", "what": "x"}]


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        pytest.param({"status": "todo", "blockers": [], "followups": []}, True, id="todo"),
        pytest.param({"waiting": "Joao", "blockers": [], "followups": []}, True, id="waiting-set"),
        pytest.param({"blockers": [], "followups": DUE}, True, id="due-followup"),
        pytest.param({"status": "followup", "blockers": [], "followups": NOT_DUE + DUE}, True, id="one-of-two-due"),
        pytest.param({"blockers": [], "followups": []}, False, id="ongoing-with-nothing"),
        pytest.param({"waiting": "", "blockers": [], "followups": []}, False, id="waiting-empty"),
        pytest.param({"status": "pending", "followups": NOT_DUE}, False, id="blocked-with-a-future-followup"),
        pytest.param({"status": "pending", "followups": []}, False, id="blocker-only"),
    ],
)
def test_needs_you_matches_todo_waiting_or_due_followup(overrides: dict, expected: bool) -> None:
    assert model.needs_you(parse_one(**overrides), NOON) is expected


def test_count_counts_a_task_matching_all_three_conditions_once() -> None:
    everything = task_json(id=1, status="todo", waiting="Joao", followups=DUE)
    parsed = model.parse_tasks(json.dumps([everything]))
    assert isinstance(parsed, list)
    assert model.count(parsed, NOON) == 1


def test_count_skips_blocked_tasks_and_counts_each_needing_task() -> None:
    raw = [
        task_json(id=1, status="ongoing", followups=[]),
        task_json(id=2, status="todo", blockers=[], followups=[]),
        task_json(id=3, status="followup", blockers=[], followups=NOT_DUE + DUE),
        task_json(id=4, status="pending", waiting="Joao", followups=[]),
    ]
    parsed = model.parse_tasks(json.dumps(raw))
    assert isinstance(parsed, list)
    assert model.count(parsed, NOON) == 3


def test_count_of_nothing_is_zero() -> None:
    assert model.count([], NOON) == 0


def seed_real_worklog(tmp_path: Path) -> dict[str, str]:
    projects = tmp_path / "Projects.md"
    projects.write_text(
        "# Projects\n\n"
        "| Project | Subproject | aoe profile | gh account |\n"
        "|---|---|---|---|\n"
        "| Acme | web | acme | acme-gh |\n"
        "| Acme |  |  |  |\n"
    )
    env = {**os.environ, "WORKLOG_DB": str(tmp_path / "worklog.db"), "WORKLOG_PROJECTS": str(projects)}
    assert env["WORKLOG_DB"].startswith(str(tmp_path))
    return env


def tasks_cmd(env: dict[str, str], *args: str) -> str:
    assert env["WORKLOG_DB"] != str(Path.home() / ".local/share/worklog/worklog.db")
    done = subprocess.run(  # noqa: S603
        ["tasks", *args],  # noqa: S607
        env=env,
        capture_output=True,
        text=True,
        check=True,
        stdin=subprocess.DEVNULL,
        timeout=20,
    )
    return done.stdout


@pytest.mark.skipif(shutil.which("tasks") is None, reason="tasks is not installed")
def test_the_real_tasks_cli_output_parses_cleanly(tmp_path: Path) -> None:
    env = seed_real_worklog(tmp_path)
    task_id = tasks_cmd(
        env,
        "add",
        "--project=Acme",
        "--subproject=web",
        "--status=ongoing",
        "--title=Ship it",
        "--url=https://example.com/pr/1",
    ).strip()
    tasks_cmd(env, "block", task_id, "--who=Ana", "--what=review", "--since=2026-12-01")
    followup_id = tasks_cmd(env, "follow", task_id, "--when=2026-12-20", "--what=check").strip()

    parsed = model.parse_tasks(tasks_cmd(env, "list", "--json"))

    assert isinstance(parsed, list)
    assert len(parsed) == 1
    task = parsed[0]
    assert (task.id, task.project, task.subproject, task.status, task.title) == (
        int(task_id),
        "Acme",
        "web",
        "ongoing",
        "Ship it",
    )
    assert task.waiting is None
    assert task.plan is None
    assert [(link.url, link.label) for link in task.links] == [("https://example.com/pr/1", None)]
    assert [(b.who, b.what, b.since) for b in task.blockers] == [("Ana", "review", "2026-12-01")]
    assert [(f.id, f.when, f.what) for f in task.followups] == [(int(followup_id), "2026-12-20", "check")]

    projects = model.parse_projects(tasks_cmd(env, "projects", "--json"))
    assert isinstance(projects, list)
    assert [(p.project, p.subproject) for p in projects] == [("Acme", "web"), ("Acme", "")]


def test_parse_task_reads_one_task_object() -> None:
    parsed = model.parse_task(json.dumps(task_json(id=9)))
    assert isinstance(parsed, model.Task)
    assert parsed.id == 9


@pytest.mark.parametrize("raw", ["{not json", "[]", json.dumps({"id": "7"})])
def test_parse_task_returns_a_parse_error_for_anything_else(raw: str) -> None:
    assert isinstance(model.parse_task(raw), model.ParseError)
