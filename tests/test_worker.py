import contextlib
import json
import os
import select
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from worklog_terminal import worker as worker_module

ROOT = Path(__file__).resolve().parent.parent
WAIT_SECONDS = 20
QUIET_SECONDS = 1.0
SETTLE_SECONDS = 0.25
RETRY_SECONDS = "0.1"
ERROR_REPLY = object()
NO_VALUE_REPLY = object()
BOOT = "boot-9"
SWITCH_KEY = "open_on_start"
STORED_KEY = "opened_boot"
LIST_ALL = "list --json --all"
BOOTSTRAP = (
    "import sys\n"
    "from pathlib import Path\n"
    "from worklog_terminal import opener, worker\n"
    "worker.RETRY_SECONDS = float(sys.argv[1])\n"
    "opener.BOOT_ID_PATH = Path(sys.argv[2])\n"
    "sys.exit(worker.main())\n"
)
FAKE_AOE = """#!/bin/sh
echo "$*" >> "{log}"
if [ "$1" = list ]; then
    date +%s.%N >> "{times}"
fi
if [ -e "{fail}" ]; then
    echo "aoe: boom" >&2
    exit 1
fi
if [ "$1" = list ]; then
    cat "{listing}"
fi
"""


class WorkerProcess:
    def __init__(self, process: subprocess.Popen[bytes], tmp_path: Path) -> None:
        self.process = process
        self.tmp_path = tmp_path
        self.buffer = b""
        self.add_worklog = f"add {tmp_path} --tool worklog --title Worklog --no-sandbox --launch"

    def request(self, timeout: float = WAIT_SECONDS) -> dict | None:
        assert self.process.stdout is not None
        fd = self.process.stdout.fileno()
        deadline = time.monotonic() + timeout
        while b"\n" not in self.buffer:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
                return None
            chunk = os.read(fd, 65536)
            assert chunk, f"the worker closed stdout, exit code {self.process.poll()}"
            self.buffer += chunk
        line, _, self.buffer = self.buffer.partition(b"\n")
        message = json.loads(line)
        assert isinstance(message, dict), line
        assert message.get("jsonrpc") == "2.0", line
        assert "id" in message, line
        assert isinstance(message.get("method"), str), line
        return message

    def next_request(self) -> dict:
        request = self.request()
        assert request is not None, f"the worker sent no request in {WAIT_SECONDS} s"
        return request

    def is_silent_for(self, seconds: float) -> bool:
        return self.request(seconds) is None

    def send_raw(self, data: bytes) -> None:
        assert self.process.stdin is not None
        try:
            os.write(self.process.stdin.fileno(), data)
        except BrokenPipeError:
            pytest.fail("the worker closed its stdin")

    def send(self, message: object) -> None:
        self.send_raw(json.dumps(message).encode() + b"\n")

    def reply(self, request: dict, result: object) -> None:
        self.send({"jsonrpc": "2.0", "id": request["id"], "result": result})

    def reply_error(self, request: dict) -> None:
        self.send({"jsonrpc": "2.0", "id": request["id"], "error": {"code": -32000, "message": "refused"}})

    def close_stdin(self) -> None:
        assert self.process.stdin is not None
        self.process.stdin.close()

    def exit_code(self) -> int:
        try:
            return self.process.wait(timeout=WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            pytest.fail(f"the worker kept running {WAIT_SECONDS} s after stdin closed")

    def is_alive(self) -> bool:
        return self.process.poll() is None

    def aoe_calls(self) -> list[str]:
        log = self.tmp_path / "aoe.log"
        return log.read_text().splitlines() if log.exists() else []

    def aoe_list_times(self) -> list[float]:
        times = self.tmp_path / "aoe.times"
        return [float(line) for line in times.read_text().splitlines()] if times.exists() else []

    def stderr_lines(self) -> list[str]:
        return [line for line in (self.tmp_path / "worker.err").read_text().splitlines() if line.strip()]

    def wait_for_stderr_lines(self, count: int) -> None:
        deadline = time.monotonic() + WAIT_SECONDS
        while len(self.stderr_lines()) < count:
            assert time.monotonic() < deadline, f"the worker logged fewer than {count} lines in {WAIT_SECONDS} s"
            time.sleep(0.02)


class HostPlayer:
    def __init__(
        self,
        worker: WorkerProcess,
        switch: tuple[object, ...] = (True,),
        store: dict | None = None,
        faults: dict[str, list[str]] | None = None,
    ) -> None:
        self.worker = worker
        self.switch = list(switch)
        self.store = dict(store or {})
        self.faults = {method: list(kinds) for method, kinds in (faults or {}).items()}
        self.seen: list[str] = []
        self.aoe_runs_at_off_reads: list[int] = []

    def answer(self, request: dict) -> None:
        method = request["method"]
        params = request.get("params")
        self.seen.append(method)
        fault = self.faults[method].pop(0) if self.faults.get(method) else None
        if fault == "error":
            self.worker.reply_error(request)
        elif fault == "no-value":
            self.worker.reply(request, {})
        elif method == "config.get":
            assert params == {"key": SWITCH_KEY}
            value = self.switch.pop(0) if len(self.switch) > 1 else self.switch[0]
            if value is ERROR_REPLY:
                self.worker.reply_error(request)
            elif value is NO_VALUE_REPLY:
                self.worker.reply(request, {})
            else:
                if value is not True:
                    self.aoe_runs_at_off_reads.append(len(self.worker.aoe_calls()))
                self.worker.reply(request, {"value": value})
        elif method == "plugin.storage.get":
            assert params == {"key": STORED_KEY}
            self.worker.reply(request, {"value": self.store.get(STORED_KEY)})
        elif method == "plugin.storage.set":
            assert isinstance(params, dict)
            assert params["key"] == STORED_KEY
            self.store[STORED_KEY] = params["value"]
            self.worker.reply(request, {})
        else:
            pytest.fail(f"the worker asked for {method}")

    def serve_until(self, method: str, limit: int = 200) -> None:
        for _ in range(limit):
            request = self.worker.next_request()
            self.answer(request)
            if request["method"] == method:
                return
        pytest.fail(f"the worker never sent {method}")

    def serve_until_aoe_lists(self, runs: int) -> None:
        deadline = time.monotonic() + WAIT_SECONDS
        while len(self.worker.aoe_list_times()) < runs:
            assert time.monotonic() < deadline, f"aoe list ran fewer than {runs} times in {WAIT_SECONDS} s"
            request = self.worker.request(0.05)
            if request is not None:
                self.answer(request)

    def serve_until_quiet(self, limit: int = 200) -> None:
        self.answer(self.worker.next_request())
        for _ in range(limit):
            request = self.worker.request(QUIET_SECONDS)
            if request is None:
                return
            self.answer(request)
        pytest.fail("the worker never stopped asking")


@pytest.fixture
def start_worker(tmp_path: Path) -> Iterator[Callable[..., WorkerProcess]]:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (tmp_path / "aoe.list").write_text("[]")
    aoe = bindir / "aoe"
    aoe.write_text(
        FAKE_AOE.format(
            log=tmp_path / "aoe.log",
            fail=tmp_path / "aoe.fail",
            listing=tmp_path / "aoe.list",
            times=tmp_path / "aoe.times",
        )
    )
    aoe.chmod(0o755)
    env = {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}", "HOME": str(tmp_path)}
    started: list[tuple[WorkerProcess, object]] = []

    def start(
        boot_id: str | None = BOOT, aoe_fails: bool = False, as_module: bool = False, retry_seconds: str = RETRY_SECONDS
    ) -> WorkerProcess:
        boot_path = tmp_path / "boot_id"
        if boot_id is not None:
            boot_path.write_text(f"{boot_id}\n")
        if aoe_fails:
            (tmp_path / "aoe.fail").write_text("")
        argv = (
            [sys.executable, "-s", "-m", "worklog_terminal.worker"]
            if as_module
            else [sys.executable, "-c", BOOTSTRAP, retry_seconds, str(boot_path)]
        )
        stderr = (tmp_path / "worker.err").open("wb")
        process = subprocess.Popen(
            argv, cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr, bufsize=0
        )
        worker = WorkerProcess(process, tmp_path)
        started.append((worker, stderr))
        return worker

    yield start
    for worker, stderr in started:
        if worker.is_alive():
            worker.process.kill()
        worker.process.wait()
        for stream in (worker.process.stdin, worker.process.stdout, stderr):
            with contextlib.suppress(OSError, AttributeError):
                stream.close()  # type: ignore[union-attr]


def test_the_worker_waits_30_seconds_between_tries_and_gives_aoe_180_seconds() -> None:
    assert worker_module.RETRY_SECONDS == 30
    assert worker_module.AOE_TIMEOUT_SECONDS == 180


def test_a_switch_turned_on_later_opens_worklog_once_and_the_worker_then_goes_quiet(
    start_worker: Callable[..., WorkerProcess],
) -> None:
    worker = start_worker()
    host = HostPlayer(worker, switch=(None, False, None, False, None, False, None, True))
    host.serve_until("plugin.storage.set")
    assert host.aoe_runs_at_off_reads == [0] * 7
    assert worker.aoe_calls() == [LIST_ALL, worker.add_worklog]
    assert host.store == {STORED_KEY: BOOT}
    assert worker.is_silent_for(QUIET_SECONDS)
    assert worker.is_alive()
    assert worker.stderr_lines() == []


def test_a_switch_that_cannot_be_read_is_logged_each_time_never_counts_as_a_try_and_is_read_again(
    start_worker: Callable[..., WorkerProcess],
) -> None:
    worker = start_worker()
    unreadable = (ERROR_REPLY, NO_VALUE_REPLY, False, ERROR_REPLY, ERROR_REPLY, None, NO_VALUE_REPLY, ERROR_REPLY)
    host = HostPlayer(worker, switch=(*unreadable, True))
    host.serve_until("plugin.storage.set")
    assert host.seen.count("config.get") == 9
    assert host.aoe_runs_at_off_reads == [0, 0]
    assert worker.aoe_calls() == [LIST_ALL, worker.add_worklog]
    assert host.store == {STORED_KEY: BOOT}
    assert len(worker.stderr_lines()) == 6


def test_a_failing_aoe_is_tried_5_times_with_one_log_line_each_and_the_boot_is_not_recorded(
    start_worker: Callable[..., WorkerProcess],
) -> None:
    worker = start_worker(aoe_fails=True)
    host = HostPlayer(worker)
    host.serve_until_quiet()
    assert worker.aoe_calls() == [LIST_ALL] * 5
    assert len(worker.stderr_lines()) == 5
    assert "plugin.storage.set" not in host.seen
    assert host.store == {}
    assert worker.is_alive()


def test_the_worker_waits_between_tries(start_worker: Callable[..., WorkerProcess]) -> None:
    worker = start_worker(aoe_fails=True, retry_seconds="0.5")
    HostPlayer(worker).serve_until_aoe_lists(2)
    first, second = worker.aoe_list_times()[:2]
    assert second - first >= 0.4


@pytest.mark.parametrize("fault", ["error", "no-value"])
def test_an_error_reply_or_a_reply_without_value_from_storage_get_is_a_failed_try_and_the_next_try_can_succeed(
    start_worker: Callable[..., WorkerProcess], fault: str
) -> None:
    worker = start_worker()
    host = HostPlayer(worker, faults={"plugin.storage.get": [fault]})
    host.serve_until("plugin.storage.set")
    assert host.seen.count("plugin.storage.get") == 2
    assert worker.aoe_calls() == [LIST_ALL, worker.add_worklog]
    assert host.store == {STORED_KEY: BOOT}
    assert len(worker.stderr_lines()) == 1


def test_an_error_reply_to_storage_set_is_a_failed_try_and_the_next_try_records_the_boot(
    start_worker: Callable[..., WorkerProcess],
) -> None:
    worker = start_worker()
    host = HostPlayer(worker, faults={"plugin.storage.set": ["error"]})
    host.serve_until("plugin.storage.set")
    assert host.store == {}
    host.serve_until("plugin.storage.set")
    assert host.store == {STORED_KEY: BOOT}
    assert worker.aoe_calls() == [LIST_ALL, worker.add_worklog] * 2
    assert len(worker.stderr_lines()) == 1


def test_failed_storage_replies_count_towards_the_5_tries(start_worker: Callable[..., WorkerProcess]) -> None:
    worker = start_worker()
    faults = {"plugin.storage.get": ["error", "no-value", "error"], "plugin.storage.set": ["error", "error"]}
    host = HostPlayer(worker, faults=faults)
    host.serve_until_quiet()
    assert host.seen.count("config.get") == 5
    assert host.seen.count("plugin.storage.set") == 2
    assert host.store == {}
    assert len(worker.stderr_lines()) == 5
    assert worker.is_alive()


def test_an_unreadable_boot_id_is_logged_once_and_no_aoe_command_runs(
    start_worker: Callable[..., WorkerProcess],
) -> None:
    worker = start_worker(boot_id=None)
    worker.wait_for_stderr_lines(1)
    assert worker.is_silent_for(0.3)
    assert len(worker.stderr_lines()) == 1
    assert worker.aoe_calls() == []
    assert worker.is_alive()


def test_closing_stdin_while_waiting_for_a_reply_ends_the_worker_with_exit_code_0_when_run_as_the_manifest_does(
    start_worker: Callable[..., WorkerProcess],
) -> None:
    worker = start_worker(as_module=True)
    worker.next_request()
    worker.close_stdin()
    assert worker.exit_code() == 0
    assert worker.aoe_calls() == []


def test_aoe_closing_the_read_end_of_stdout_ends_the_worker_with_exit_code_0_and_nothing_on_stderr(
    start_worker: Callable[..., WorkerProcess],
) -> None:
    worker = start_worker()
    first = worker.next_request()
    assert worker.process.stdout is not None
    worker.process.stdout.close()
    worker.reply(first, {"value": False})
    assert worker.exit_code() == 0
    assert worker.stderr_lines() == []


def test_a_host_line_split_across_two_reads_does_not_break_the_next_reply(
    start_worker: Callable[..., WorkerProcess],
) -> None:
    worker = start_worker(retry_seconds="0.8")
    host = HostPlayer(worker)
    first = worker.next_request()
    reply = {"jsonrpc": "2.0", "id": first["id"], "result": {"value": False}}
    changed = json.dumps({"jsonrpc": "2.0", "method": "plugin.settings.changed", "params": {}}).encode() + b"\n"
    worker.send_raw(json.dumps(reply).encode() + b"\n" + changed[:20])
    time.sleep(SETTLE_SECONDS)
    worker.send_raw(changed[20:])
    host.serve_until("plugin.storage.set")
    assert worker.aoe_calls() == [LIST_ALL, worker.add_worklog]
    assert host.store == {STORED_KEY: BOOT}
    assert worker.stderr_lines() == []


def test_broken_lines_and_messages_with_a_method_are_ignored_between_a_request_and_its_reply_and_when_idle(
    start_worker: Callable[..., WorkerProcess],
) -> None:
    worker = start_worker()
    host = HostPlayer(worker)
    first = worker.next_request()
    noise = [
        b"not json\n",
        b"\xff\xfe\n",
        b"\n",
        b"[1, 2]\n",
        b"5\n",
        b'"text"\n',
        b"null\n",
        b'{"jsonrpc": "2.0", "method": "plugin.settings.changed", "params": {}}\n',
        json.dumps({"jsonrpc": "2.0", "id": first["id"], "method": "other.call", "params": {}}).encode() + b"\n",
        json.dumps({"jsonrpc": "2.0", "id": "no-such-request", "result": {"value": False}}).encode() + b"\n",
    ]
    for line in noise:
        worker.send_raw(line)
    host.answer(first)
    host.serve_until("plugin.storage.set")
    assert host.seen.count("config.get") == 1
    assert worker.aoe_calls() == [LIST_ALL, worker.add_worklog]
    for line in noise:
        worker.send_raw(line)
    assert worker.is_silent_for(0.5)
    assert worker.is_alive()
    worker.close_stdin()
    assert worker.exit_code() == 0
    assert worker.stderr_lines() == []
