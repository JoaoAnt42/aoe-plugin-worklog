from __future__ import annotations

import itertools
import json
import os
import select
import sys
import time
from typing import TYPE_CHECKING

from worklog_terminal import opener, tasks_cli
from worklog_terminal.opener import SwitchUnreadable, TryFailed

if TYPE_CHECKING:
    from worklog_terminal.tasks_cli import Outcome

RETRY_SECONDS = 30
MAX_TRIES = 5
AOE_TIMEOUT_SECONDS = 180
STDIN = 0
STDOUT = 1


class StdinClosed(Exception):  # noqa: N818
    pass


class Host:
    def __init__(self) -> None:
        self._held = b""
        self._ids = itertools.count(1)

    def setting(self, key: str) -> object:
        return self._get("config.get", key)

    def load(self, key: str) -> object:
        return self._get("plugin.storage.get", key)

    def save(self, key: str, value: object) -> None:
        self._call("plugin.storage.set", {"key": key, "value": value})

    def wait(self, seconds: float | None) -> None:
        deadline = None if seconds is None else time.monotonic() + seconds
        while True:
            remaining = None if deadline is None else max(deadline - time.monotonic(), 0)
            if not select.select([STDIN], [], [], remaining)[0]:
                return
            if not os.read(STDIN, 65536):
                raise StdinClosed

    def _get(self, method: str, key: str) -> object:
        result = self._call(method, {"key": key})
        if "value" not in result:
            raise TryFailed(f"{method} answered without a value")
        return result["value"]

    def _call(self, method: str, params: dict[str, object]) -> dict[str, object]:
        self._held = b""
        request_id = next(self._ids)
        line = json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        os.write(STDOUT, line.encode() + b"\n")
        while True:
            message = self._next_message()
            if not isinstance(message, dict) or "method" in message or message.get("id") != request_id:
                continue
            if "error" in message:
                raise TryFailed(f"{method} was refused: {message['error']}")
            result = message.get("result")
            if not isinstance(result, dict):
                raise TryFailed(f"{method} answered with something that is not an object")
            return result

    def _next_message(self) -> object:
        while b"\n" not in self._held:
            data = os.read(STDIN, 65536)
            if not data:
                raise StdinClosed
            self._held += data
        line, _, self._held = self._held.partition(b"\n")
        try:
            return json.loads(line)
        except ValueError:
            return None


def _run_aoe(args: list[str]) -> Outcome:
    return tasks_cli.run(args, timeout=AOE_TIMEOUT_SECONDS, program="aoe")


def _log(text: str) -> None:
    sys.stderr.write(f"worklog: {text}\n")
    sys.stderr.flush()


def _open_worklog(host: Host, boot: str) -> None:
    failures = 0
    while True:
        try:
            if opener.attempt(host, _run_aoe, boot):
                return
        except SwitchUnreadable as error:
            _log(str(error))
        except TryFailed as error:
            failures += 1
            _log(f"try {failures} of {MAX_TRIES} failed: {error}")
            if failures >= MAX_TRIES:
                return
        host.wait(RETRY_SECONDS)


def main() -> int:
    host = Host()
    try:
        boot = opener.boot_id()
        if boot is None:
            _log("cannot read the boot id, so Worklog is not opened")
        else:
            _open_worklog(host, boot)
        host.wait(None)
    except (StdinClosed, BrokenPipeError):
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
