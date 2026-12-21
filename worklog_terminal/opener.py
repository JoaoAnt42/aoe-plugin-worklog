from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from worklog_terminal import model

if TYPE_CHECKING:
    from collections.abc import Callable

    from worklog_terminal.tasks_cli import Outcome

BOOT_ID_PATH = Path("/proc/sys/kernel/random/boot_id")


class TryFailed(Exception):  # noqa: N818
    pass


class SwitchUnreadable(TryFailed):
    pass


class Host(Protocol):
    def setting(self, key: str) -> object: ...

    def load(self, key: str) -> object: ...

    def save(self, key: str, value: object) -> None: ...


def boot_id() -> str | None:
    try:
        return BOOT_ID_PATH.read_text().strip() or None
    except (OSError, UnicodeDecodeError):
        return None


def _checked(step: str, outcome: Outcome) -> str:
    if not outcome.ok:
        raise TryFailed(f"{step} failed: {outcome.error}")
    return outcome.stdout


def attempt(host: Host, run_aoe: Callable[[list[str]], Outcome], boot: str) -> bool:
    try:
        switch = host.setting("open_on_start")
    except TryFailed as error:
        raise SwitchUnreadable(f"cannot read the switch: {error}") from error
    if switch is not True:
        return False
    if host.load("opened_boot") == boot:
        return True
    sessions = model.parse_sessions(_checked("aoe list", run_aoe(["list", "--json", "--all"])))
    if isinstance(sessions, model.ParseError):
        raise TryFailed(f"aoe list gave an unusable reply: {sessions}")
    target = model.worklog_to_open(sessions)
    if target == "create":
        home = str(Path.home())
        _checked(
            "aoe add", run_aoe(["add", home, "--tool", "worklog", "--title", "Worklog", "--no-sandbox", "--launch"])
        )
    elif target is not None:
        _checked(f"aoe session start {target.id}", run_aoe(["session", "start", target.id, "-p", target.profile]))
    host.save("opened_boot", boot)
    return True
