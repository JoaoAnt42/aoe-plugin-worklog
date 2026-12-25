import copy
import json
import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from dataclasses import asdict
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from tests.builders import own_pr, repo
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
        pytest.param(
            json.dumps([{"project": "A", "subproject": "", "profile": 5}]), "profile", id="profile-is-a-number"
        ),
    ],
)
def test_parse_projects_returns_a_parse_error_with_a_reason(raw: str, reason: str) -> None:
    result = model.parse_projects(raw)
    assert isinstance(result, model.ParseError)
    assert reason in str(result).lower()


def test_parse_projects_reads_the_profile_and_treats_missing_or_null_as_empty() -> None:
    raw = json.dumps(
        [
            {"project": "Acme", "subproject": "", "profile": "acme"},
            {"project": "Acme", "subproject": "web", "profile": ""},
            {"project": "Zeta", "subproject": ""},
            {"project": "Zeta", "subproject": "api", "profile": None},
        ]
    )
    parsed = model.parse_projects(raw)
    assert isinstance(parsed, list)
    assert [p.profile for p in parsed] == ["acme", "", "", ""]


def profile_rows() -> list:
    return [
        model.Project(project="Acme", subproject="", profile="acme"),
        model.Project(project="Acme", subproject="web", profile="acme-web"),
        model.Project(project="Acme", subproject="bare", profile=""),
        model.Project(project="Zeta", subproject="", profile=""),
        model.Project(project="Solo", subproject="part", profile="solo"),
    ]


@pytest.mark.parametrize(
    ("project", "subproject", "expected"),
    [
        pytest.param("Acme", "web", "acme-web", id="exact-subproject-row"),
        pytest.param("Acme", None, "acme", id="no-subproject-matches-the-empty-row"),
        pytest.param("Acme", "api", "acme", id="unknown-subproject-falls-back-to-the-project-row"),
        pytest.param("Acme", "bare", None, id="exact-row-with-an-empty-profile-does-not-fall-back"),
        pytest.param("Zeta", None, None, id="empty-profile"),
        pytest.param("Solo", None, None, id="project-with-no-empty-row"),
        pytest.param("Nowhere", None, None, id="project-with-no-row"),
    ],
)
def test_profile_of_picks_the_subproject_row_then_the_project_row(
    project: str, subproject: str | None, expected: str | None
) -> None:
    task = parse_one(project=project, subproject=subproject)
    assert model.profile_of(task.project, task.subproject, profile_rows()) == expected


def session_json(**overrides: object) -> dict:
    session = {
        "id": "s1",
        "title": "tasks-acme",
        "state": "live",
        "profile": "acme",
        "created_at": "2026-12-18T09:00:00Z",
        "tool": "claude",
    }
    session.update(overrides)
    return session


def parse_sessions_of(*sessions: dict) -> list:
    parsed = model.parse_sessions(json.dumps(list(sessions)))
    assert isinstance(parsed, list)
    return parsed


def test_parse_sessions_reads_every_field_and_ignores_the_rest() -> None:
    parsed = parse_sessions_of(
        session_json(status="running"),
        session_json(
            id="s2",
            state="archived",
            profile="zeta",
            tool="worklog",
            snoozed_until="2026-12-20T09:00:00Z",
            ignored_at="2026-12-19T09:00:00Z",
        ),
    )
    assert [asdict(s) for s in parsed] == [
        {
            "id": "s1",
            "title": "tasks-acme",
            "state": "live",
            "profile": "acme",
            "created_at": "2026-12-18T09:00:00Z",
            "tool": "claude",
            "snoozed_until": None,
            "ignored_at": None,
        },
        {
            "id": "s2",
            "title": "tasks-acme",
            "state": "archived",
            "profile": "zeta",
            "created_at": "2026-12-18T09:00:00Z",
            "tool": "worklog",
            "snoozed_until": "2026-12-20T09:00:00Z",
            "ignored_at": "2026-12-19T09:00:00Z",
        },
    ]


def test_parse_sessions_empty_list_is_no_sessions() -> None:
    assert model.parse_sessions("[]") == []


SESSION_FIELDS = ("id", "title", "state", "profile", "created_at", "tool")


def session_without(key: str) -> dict:
    session = session_json()
    del session[key]
    return session


MALFORMED_SESSIONS = [
    pytest.param("nope", "json", id="not-json"),
    pytest.param("{}", "list", id="not-a-list"),
    pytest.param("[1]", "object", id="entry-is-not-an-object"),
    *[pytest.param(json.dumps([session_without(key)]), key, id=f"missing-{key}") for key in SESSION_FIELDS],
    *[pytest.param(json.dumps([session_json(**{key: 5})]), key, id=f"{key}-is-a-number") for key in SESSION_FIELDS],
]


@pytest.mark.parametrize(("raw", "reason"), MALFORMED_SESSIONS)
def test_parse_sessions_returns_a_parse_error_with_a_reason(raw: str, reason: str) -> None:
    result = model.parse_sessions(raw)
    assert isinstance(result, model.ParseError)
    assert reason in str(result).lower()


@pytest.mark.parametrize(
    "others",
    [
        pytest.param([], id="no-sessions"),
        pytest.param([session_json(profile="zeta")], id="another-profile"),
        pytest.param([session_json(state="archived")], id="not-live"),
        pytest.param([session_json(title="followups-acme")], id="another-title"),
    ],
)
def test_live_session_is_none_without_a_live_session_of_that_profile_and_title(others: list[dict]) -> None:
    assert model.live_session(parse_sessions_of(*others), "acme", "tasks-acme") is None


@pytest.mark.parametrize(
    ("older", "newer"),
    [
        pytest.param("2026-12-18T09:00:00Z", "2026-12-18T09:00:00.500000Z", id="fractional-seconds-sort-before-z"),
        pytest.param("2026-12-18T10:00:00+05:00", "2026-12-18T08:00:00Z", id="offset-hides-an-earlier-utc-time"),
    ],
)
def test_live_session_picks_the_newest_by_parsed_time_whatever_the_order(older: str, newer: str) -> None:
    old = session_json(id="old", created_at=older)
    new = session_json(id="new", created_at=newer)
    noise = [session_json(id="other", profile="zeta", created_at="2026-12-19T00:00:00Z")]
    assert model.live_session(parse_sessions_of(old, new, *noise), "acme", "tasks-acme") == "new"
    assert model.live_session(parse_sessions_of(*noise, new, old), "acme", "tasks-acme") == "new"


def worklog_session(**overrides: object) -> dict:
    return session_json(**{"tool": "worklog", "title": "Worklog", **overrides})


def worklog_to_open_of(*sessions: dict) -> object:
    return model.worklog_to_open(parse_sessions_of(*sessions))


@pytest.mark.parametrize(
    "sessions",
    [
        pytest.param([], id="no-sessions"),
        pytest.param([session_json(tool="claude")], id="only-other-tools"),
        pytest.param([session_json(tool="claude", title="Worklog")], id="titled-worklog-but-another-tool"),
    ],
)
def test_worklog_to_open_is_create_without_a_worklog_session(sessions: list[dict]) -> None:
    assert worklog_to_open_of(*sessions) == "create"


@pytest.mark.parametrize(
    "sessions",
    [
        pytest.param([worklog_session(state="archived")], id="archived"),
        pytest.param([worklog_session(state="trashed")], id="trashed"),
        pytest.param([worklog_session(snoozed_until="2026-12-20T09:00:00Z")], id="snoozed"),
        pytest.param([worklog_session(ignored_at="2026-12-19T09:00:00Z")], id="ignored"),
        pytest.param(
            [worklog_session(id="a", state="archived"), worklog_session(id="b", ignored_at="2026-12-19T09:00:00Z")],
            id="several-all-set-aside",
        ),
    ],
)
def test_worklog_to_open_is_none_when_every_worklog_session_is_set_aside(sessions: list[dict]) -> None:
    assert worklog_to_open_of(*sessions) is None


@pytest.mark.parametrize(
    ("older", "newer"),
    [
        pytest.param("2026-12-18T09:00:00Z", "2026-12-18T09:00:00.500000Z", id="fractional-seconds-sort-before-z"),
        pytest.param("2026-12-18T10:00:00+05:00", "2026-12-18T08:00:00Z", id="offset-hides-an-earlier-utc-time"),
    ],
)
def test_worklog_to_open_picks_the_newest_eligible_session_by_parsed_time_whatever_the_order(
    older: str, newer: str
) -> None:
    old = worklog_session(id="old", created_at=older)
    new = worklog_session(id="new", profile="zeta", created_at=newer)
    skipped = [
        worklog_session(id="archived", state="archived", created_at="2026-12-19T00:00:00Z"),
        worklog_session(id="snoozed", snoozed_until="2026-12-20T09:00:00Z", created_at="2026-12-19T01:00:00Z"),
        worklog_session(id="ignored", ignored_at="2026-12-19T09:00:00Z", created_at="2026-12-19T02:00:00Z"),
        session_json(id="other-tool", tool="claude", created_at="2026-12-19T03:00:00Z"),
    ]
    for sessions in ([old, new, *skipped], [*skipped, new, old]):
        picked = worklog_to_open_of(*sessions)
        assert isinstance(picked, model.Session)
        assert (picked.id, picked.profile) == ("new", "zeta")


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


def make_task(task_id: int, **overrides: object) -> model.Task:
    fields: dict[str, object] = {
        "id": task_id,
        "project": "Acme",
        "subproject": None,
        "status": "ongoing",
        "title": f"Job {task_id}",
        "waiting": None,
        "plan": None,
        "links": (),
        "blockers": (),
        "followups": (),
    }
    fields.update(overrides)
    return model.Task(**fields)  # type: ignore[arg-type]


def followups_of(*whens: str) -> tuple[model.FollowUp, ...]:
    return tuple(model.FollowUp(id=i, when=when, what="x") for i, when in enumerate(whens, start=1))


def blockers_of(*sinces: str | None) -> tuple[model.Blocker, ...]:
    return tuple(model.Blocker(id=i, who="Ana", what="x", since=since) for i, since in enumerate(sinces, start=1))


def ids_in(tasks: list[model.Task]) -> list[int]:
    return [task.id for task in tasks]


def test_buckets_are_listed_in_display_order() -> None:
    assert model.BUCKETS == ("me", "blocked", "review", "running", "later")


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        pytest.param({"status": "todo"}, "me", id="todo"),
        pytest.param({"waiting": "Joao"}, "me", id="waiting"),
        pytest.param({"followups": followups_of("Now")}, "me", id="due-followup"),
        pytest.param({"status": "todo", "blockers": blockers_of("2026-12-01")}, "me", id="todo-beats-blocker"),
        pytest.param({"waiting": "Joao", "blockers": blockers_of(None)}, "me", id="waiting-beats-blocker"),
        pytest.param({"followups": followups_of("now"), "blockers": blockers_of(None)}, "me", id="due-beats-blocker"),
        pytest.param({"status": "pending", "waiting": "Joao"}, "me", id="waiting-beats-review"),
        pytest.param({"blockers": blockers_of("2026-12-01")}, "blocked", id="blocker"),
        pytest.param({"status": "pending", "blockers": blockers_of(None)}, "blocked", id="blocker-beats-review"),
        pytest.param({"blockers": blockers_of(None), "followups": followups_of("2026-12-30")}, "blocked", id="future"),
        pytest.param({"status": "pending"}, "review", id="pending"),
        pytest.param({"status": "pending", "followups": followups_of("After PR")}, "review", id="pending-not-due"),
        pytest.param({"status": "ongoing"}, "running", id="ongoing"),
        pytest.param({"status": "ongoing", "followups": followups_of("2026-12-30")}, "running", id="ongoing-future"),
        pytest.param({"status": "followup", "followups": followups_of("After PR")}, "later", id="followup-not-due"),
        pytest.param({"status": "done"}, "later", id="other-status"),
    ],
)
def test_bucket_takes_the_first_match(overrides: dict, expected: str) -> None:
    assert model.bucket(make_task(1, **overrides), NOON) == expected


def test_grouped_me_counts_sum_to_count() -> None:
    tasks = [
        make_task(1, project="Acme", status="todo"),
        make_task(2, project="Zed", waiting="Joao", blockers=blockers_of(None)),
        make_task(3, project="Zed", subproject="web", followups=followups_of("Now")),
        make_task(4, project="Acme", status="pending"),
        make_task(5, project="Acme", blockers=blockers_of("2026-12-01")),
        make_task(6, project="Zed", status="done"),
    ]
    groups = model.grouped(tasks, NOON)
    assert sum(len(by_bucket["me"]) for by_bucket in groups.values()) == model.count(tasks, NOON) == 3
    assert sorted(t.id for by_bucket in groups.values() for ts in by_bucket.values() for t in ts) == [1, 2, 3, 4, 5, 6]


def test_grouped_sorts_projects_ignoring_case_and_subproject_with_every_bucket() -> None:
    tasks = [
        make_task(1, project="Zed"),
        make_task(2, project="VdA", subproject="KM Search"),
        make_task(3, project="alpha", status="pending"),
        make_task(4, project="VdA"),
    ]
    groups = model.grouped(tasks, NOON)
    assert list(groups) == ["alpha", "VdA", "Zed"]
    assert all(list(by_bucket) == list(model.BUCKETS) for by_bucket in groups.values())
    assert ids_in(groups["VdA"]["running"]) == [2, 4]
    assert ids_in(groups["alpha"]["review"]) == [3]
    assert groups["alpha"]["me"] == groups["alpha"]["blocked"] == groups["alpha"]["running"] == []


def test_grouped_sorts_blocked_by_oldest_blocker_with_undated_last_then_id() -> None:
    tasks = [
        make_task(5, blockers=blockers_of(None)),
        make_task(4, blockers=blockers_of(None, "2026-12-07")),
        make_task(3, blockers=blockers_of("2026-12-09", "2026-12-01")),
        make_task(2, blockers=blockers_of("2026-12-05")),
        make_task(1, blockers=blockers_of(None)),
    ]
    assert ids_in(model.grouped(tasks, NOON)["Acme"]["blocked"]) == [3, 2, 4, 1, 5]


def test_grouped_sorts_me_by_best_followup_then_id() -> None:
    tasks = [
        make_task(1, status="todo"),
        make_task(2, status="todo", followups=followups_of("After PR #1")),
        make_task(3, status="todo", followups=followups_of("2026-12-10 after 09:00 UTC")),
        make_task(9, status="todo", followups=followups_of("NOW")),
        make_task(5, status="todo", followups=followups_of("2026-12-05")),
        make_task(6, status="todo", followups=followups_of("After PR #2", "2026-12-07", "2026-12-12")),
        make_task(4, status="todo", followups=followups_of("2026-12-02", "Now")),
        make_task(8, status="todo"),
    ]
    assert ids_in(model.grouped(tasks, NOON)["Acme"]["me"]) == [4, 9, 5, 6, 3, 2, 1, 8]


def test_grouped_sorts_later_by_best_followup_then_id() -> None:
    tasks = [
        make_task(1, status="done"),
        make_task(2, status="followup", followups=followups_of("After PR #1")),
        make_task(3, status="followup", followups=followups_of("2026-12-30")),
        make_task(4, status="followup", followups=followups_of("After PR #2", "2026-12-25")),
    ]
    assert ids_in(model.grouped(tasks, NOON)["Acme"]["later"]) == [4, 3, 2, 1]


@pytest.mark.parametrize(
    ("status", "name"),
    [pytest.param("pending", "review", id="review"), pytest.param("ongoing", "running", id="running")],
)
def test_grouped_sorts_review_and_running_by_id(status: str, name: str) -> None:
    tasks = [make_task(9, status=status), make_task(2, status=status), make_task(5, status=status)]
    assert ids_in(model.grouped(tasks, NOON)["Acme"][name]) == [2, 5, 9]


def test_view_state_tracks_the_open_project_and_drops_the_needs_you_filter() -> None:
    view = model.ViewState()
    assert (view.project, view.project_open) == (None, False)
    assert not hasattr(view, "needs_you_only")
    opened = model.ViewState(project="VdA", project_open=True)
    assert (opened.project, opened.project_open) == ("VdA", True)


MINE = "https://github.com/acme/app/pull/7"


def listings_of(*repos: dict) -> list[model.Listing]:
    parsed = model.parse_to_review(json.dumps({"repos": list(repos)}))
    assert isinstance(parsed, list)
    return parsed


@pytest.mark.parametrize(
    ("link", "listed_url", "overrides"),
    [
        pytest.param(MINE, MINE, {}, id="same-project"),
        pytest.param(MINE, MINE, {"project": "Zeta"}, id="other-project"),
        pytest.param("https://github.com/Acme/App/pull/7", MINE, {}, id="link-in-another-case"),
        pytest.param(f"{MINE}/", MINE, {}, id="slash-on-the-link"),
        pytest.param(MINE, f"{MINE}/", {}, id="slash-on-the-listed-url"),
        pytest.param(MINE, MINE, {"status": "todo"}, id="already-needs-you"),
    ],
)
def test_a_task_linking_a_listed_pr_of_mine_is_under_me_and_counted_once(
    link: str, listed_url: str, overrides: dict
) -> None:
    task = make_task(1, **{"status": "pending", "links": (model.Link(link, None),), **overrides})
    listings = listings_of(repo("acme/app", "Acme", mine=[own_pr(listed_url)]))
    groups = model.grouped([task], NOON, listings)
    assert ids_in(groups[task.project]["me"]) == [1]
    assert groups[task.project]["review"] == []
    assert model.count([task], NOON, listings) == 1


def test_a_task_linking_a_different_pr_stays_put_and_the_listed_pr_is_counted_by_itself() -> None:
    task = make_task(1, status="pending", links=(model.Link(f"{MINE}0", None),))
    listings = listings_of(repo("acme/app", "Acme", mine=[own_pr(MINE)]))
    assert ids_in(model.grouped([task], NOON, listings)["Acme"]["review"]) == [1]
    assert model.count([task], NOON, listings) == 1
