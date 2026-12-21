import importlib
import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest
from test_app import FakeAoe
from test_model import SESSION_FIELDS, session_json, session_without

BOOT = "boot-2"
LIST_ALL = ["list", "--json", "--all"]
ADD_WORKLOG = ["add", str(Path.home()), "--tool", "worklog", "--title", "Worklog", "--launch"]


@pytest.fixture
def opener() -> ModuleType:
    assert importlib.util.find_spec("worklog_terminal.opener") is not None
    return importlib.import_module("worklog_terminal.opener")


class FakeHost:
    def __init__(
        self,
        switch: object = True,
        store: dict | None = None,
        fails_on: str = "",
        error: Exception | None = None,
    ) -> None:
        self.switch = switch
        self.store = dict(store or {})
        self.saves: list[tuple[str, object]] = []
        self.fails_on = fails_on
        self.error = error

    def _check(self, name: str) -> None:
        if self.fails_on == name and self.error is not None:
            raise self.error

    def setting(self, key: str) -> object:
        assert key == "open_on_start"
        self._check("setting")
        return self.switch

    def load(self, key: str) -> object:
        assert key == "opened_boot"
        self._check("load")
        return self.store.get(key)

    def save(self, key: str, value: object) -> None:
        assert key == "opened_boot"
        self._check("save")
        self.store[key] = value
        self.saves.append((key, value))


def worklog(**overrides: object) -> dict:
    return session_json(**{"tool": "worklog", "title": "Worklog", **overrides})


def aoe_with(*sessions: dict) -> FakeAoe:
    aoe = FakeAoe()
    aoe.sessions = list(sessions)
    return aoe


def commands(aoe: FakeAoe) -> list[str]:
    return [argv[0] for argv in aoe.calls]


def test_attempt_starts_the_newest_worklog_session_in_its_own_profile(opener: ModuleType) -> None:
    aoe = aoe_with(
        worklog(id="old", profile="acme", created_at="2026-12-10T09:00:00Z"),
        worklog(id="new", profile="zeta", created_at="2026-12-12T09:00:00Z"),
        worklog(id="archived", state="archived", created_at="2026-12-15T09:00:00Z"),
    )
    host = FakeHost(store={"opened_boot": "boot-1"})
    assert opener.attempt(host, aoe, BOOT) is True
    assert aoe.calls == [LIST_ALL, ["session", "start", "new", "-p", "zeta"]]
    assert host.saves == [("opened_boot", BOOT)]


@pytest.mark.parametrize(
    "sessions",
    [
        pytest.param([], id="empty-list"),
        pytest.param([session_json(tool="claude", title="Worklog")], id="only-other-tools"),
    ],
)
def test_attempt_creates_a_worklog_in_the_home_directory_when_there_is_none(
    opener: ModuleType, sessions: list[dict]
) -> None:
    aoe = aoe_with(*sessions)
    host = FakeHost()
    assert opener.attempt(host, aoe, BOOT) is True
    assert aoe.calls == [LIST_ALL, ADD_WORKLOG]
    assert host.saves == [("opened_boot", BOOT)]


@pytest.mark.parametrize(
    "sessions",
    [
        pytest.param([worklog(state="archived")], id="archived"),
        pytest.param([worklog(state="trashed")], id="trashed"),
        pytest.param([worklog(snoozed_until="2026-12-20T09:00:00Z")], id="snoozed"),
        pytest.param([worklog(ignored_at="2026-12-19T09:00:00Z")], id="ignored"),
    ],
)
def test_attempt_leaves_set_aside_worklog_sessions_alone_and_records_the_boot(
    opener: ModuleType, sessions: list[dict]
) -> None:
    aoe = aoe_with(*sessions)
    host = FakeHost()
    assert opener.attempt(host, aoe, BOOT) is True
    assert aoe.calls == [LIST_ALL]
    assert host.saves == [("opened_boot", BOOT)]


def test_attempt_does_nothing_when_this_boot_is_already_recorded(opener: ModuleType) -> None:
    aoe = aoe_with(worklog())
    host = FakeHost(store={"opened_boot": BOOT})
    assert opener.attempt(host, aoe, BOOT) is True
    assert aoe.calls == []
    assert host.saves == []


def test_attempt_a_second_time_in_the_same_boot_starts_and_creates_nothing(opener: ModuleType) -> None:
    aoe = aoe_with()
    host = FakeHost()
    assert opener.attempt(host, aoe, BOOT) is True
    assert aoe.calls == [LIST_ALL, ADD_WORKLOG]
    assert opener.attempt(host, aoe, BOOT) is True
    assert aoe.calls == [LIST_ALL, ADD_WORKLOG]
    assert host.saves == [("opened_boot", BOOT)]


@pytest.mark.parametrize(
    "switch",
    [
        pytest.param(False, id="false"),
        pytest.param(None, id="never-set"),
        pytest.param("true", id="string-true"),
        pytest.param(1, id="number-one"),
        pytest.param("on", id="string-on"),
        pytest.param([True], id="list"),
    ],
)
def test_attempt_does_nothing_and_says_not_done_unless_the_switch_is_true(opener: ModuleType, switch: object) -> None:
    aoe = aoe_with(worklog())
    host = FakeHost(switch=switch)
    assert opener.attempt(host, aoe, BOOT) is False
    assert aoe.calls == []
    assert host.saves == []


def list_with(row: dict) -> str:
    return json.dumps([worklog(id="ok"), row])


MALFORMED_LISTS = [
    pytest.param("nope", id="not-json"),
    pytest.param("{}", id="not-a-list"),
    *[pytest.param(list_with(session_without(key)), id=f"missing-{key}") for key in SESSION_FIELDS],
    *[pytest.param(list_with(session_json(**{key: 5})), id=f"{key}-is-a-number") for key in SESSION_FIELDS],
    pytest.param(list_with(session_json(created_at="yesterday")), id="created_at-is-not-a-time"),
]


@pytest.mark.parametrize("raw", MALFORMED_LISTS)
def test_attempt_fails_without_starting_or_creating_when_the_list_is_malformed(opener: ModuleType, raw: str) -> None:
    aoe = FakeAoe()
    aoe.raw["list"] = raw
    host = FakeHost()
    with pytest.raises(opener.TryFailed):
        opener.attempt(host, aoe, BOOT)
    assert aoe.calls == [LIST_ALL]
    assert host.saves == []


@pytest.mark.parametrize(
    ("command", "sessions"),
    [
        pytest.param("list", [], id="list"),
        pytest.param("session", [worklog()], id="start"),
        pytest.param("add", [], id="add"),
    ],
)
def test_attempt_fails_and_does_not_record_the_boot_when_an_aoe_command_fails(
    opener: ModuleType, command: str, sessions: list[dict]
) -> None:
    aoe = aoe_with(*sessions)
    aoe.failing[command] = "aoe: no reply"
    host = FakeHost()
    with pytest.raises(opener.TryFailed):
        opener.attempt(host, aoe, BOOT)
    assert commands(aoe)[-1] == command
    assert host.saves == []


@pytest.mark.parametrize(
    ("fails_on", "sessions"),
    [
        pytest.param("setting", [worklog()], id="setting"),
        pytest.param("load", [worklog()], id="load"),
        pytest.param("save", [worklog(state="archived")], id="save"),
    ],
)
def test_attempt_raises_a_failed_host_request_and_starts_and_creates_nothing(
    opener: ModuleType, fails_on: str, sessions: list[dict]
) -> None:
    aoe = aoe_with(*sessions)
    host = FakeHost(fails_on=fails_on, error=opener.TryFailed("error reply"))
    with pytest.raises(opener.TryFailed):
        opener.attempt(host, aoe, BOOT)
    assert {"session", "add"}.isdisjoint(commands(aoe))
    assert host.saves == []


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        pytest.param("5a1f-22\n", "5a1f-22", id="an-id"),
        pytest.param("", None, id="empty-file"),
        pytest.param(None, None, id="missing-file"),
        pytest.param(Ellipsis, None, id="unreadable-path"),
    ],
)
def test_boot_id_reads_the_file_and_is_none_when_it_cannot_tell(
    opener: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, content: object, expected: str | None
) -> None:
    path = tmp_path / "boot_id"
    if isinstance(content, str):
        path.write_text(content)
    elif content is Ellipsis:
        path.mkdir()
    monkeypatch.setattr(opener, "BOOT_ID_PATH", path)
    assert opener.boot_id() == expected
