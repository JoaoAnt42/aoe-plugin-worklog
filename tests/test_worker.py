import contextlib
import importlib
import importlib.util
import json
import os
import select
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parent.parent
WAIT_SECONDS = 20
QUIET_SECONDS = 1.5
RETRY_SECONDS = "0.1"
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
        self.add_worklog = f"add {tmp_path} --tool worklog --title Worklog --launch"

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

    def stderr_lines(self) -> list[str]:
        return [line for line in (self.tmp_path / "worker.err").read_text().splitlines() if line.strip()]


class HostPlayer:
    def __init__(
        self,
        worker: WorkerProcess,
        switch: tuple[object, ...] = (True,),
        store: dict | None = None,
        faults: dict[str, str] | None = None,
    ) -> None:
        self.worker = worker
        self.switch = list(switch)
        self.store = dict(store or {})
        self.faults = dict(faults or {})
        self.seen: list[str] = []
        self.aoe_runs_at_off_reads: list[int] = []

    def answer(self, request: dict) -> None:
        method = request["method"]
        params = request.get("params")
        self.seen.append(method)
        fault = self.faults.pop(method, None)
        if fault == "error":
            self.worker.reply_error(request)
        elif fault == "no-value":
            self.worker.reply(request, {})
        elif method == "config.get":
            assert params == {"key": SWITCH_KEY}
            value = self.switch.pop(0) if len(self.switch) > 1 else self.switch[0]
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

    def serve_until_quiet(self, limit: int = 200) -> None:
        for _ in range(limit):
            request = self.worker.request(QUIET_SECONDS)
            if request is None:
                return
            self.answer(request)
        pytest.fail("the worker never stopped asking")


@pytest.fixture
def worker_module() -> ModuleType:
    assert importlib.util.find_spec("worklog_terminal.worker") is not None
    return importlib.import_module("worklog_terminal.worker")


@pytest.fixture
def start_worker(worker_module: ModuleType, tmp_path: Path) -> Iterator[Callable[..., WorkerProcess]]:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (tmp_path / "aoe.list").write_text("[]")
    aoe = bindir / "aoe"
    aoe.write_text(FAKE_AOE.format(log=tmp_path / "aoe.log", fail=tmp_path / "aoe.fail", listing=tmp_path / "aoe.list"))
    aoe.chmod(0o755)
    env = {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}", "HOME": str(tmp_path)}
    started: list[tuple[WorkerProcess, object]] = []

    def start(boot_id: str | None = BOOT, aoe_fails: bool = False, as_module: bool = False) -> WorkerProcess:
        boot_path = tmp_path / "boot_id"
        if boot_id is not None:
            boot_path.write_text(f"{boot_id}\n")
        if aoe_fails:
            (tmp_path / "aoe.fail").write_text("")
        argv = (
            [sys.executable, "-s", "-m", "worklog_terminal.worker"]
            if as_module
            else [sys.executable, "-c", BOOTSTRAP, RETRY_SECONDS, str(boot_path)]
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


def test_the_worker_waits_30_seconds_between_tries_and_makes_5_tries(worker_module: ModuleType) -> None:
    assert worker_module.RETRY_SECONDS == 30
    assert worker_module.MAX_TRIES == 5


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


@pytest.mark.parametrize("method", ["config.get", "plugin.storage.get"])
@pytest.mark.parametrize("fault", ["error", "no-value"])
def test_an_error_reply_or_a_reply_without_value_is_a_failed_try_and_the_next_try_can_succeed(
    start_worker: Callable[..., WorkerProcess], method: str, fault: str
) -> None:
    worker = start_worker()
    host = HostPlayer(worker, faults={method: fault})
    host.serve_until("plugin.storage.set")
    assert host.seen.count(method) >= 2
    assert worker.aoe_calls() == [LIST_ALL, worker.add_worklog]
    assert host.store == {STORED_KEY: BOOT}
    assert len(worker.stderr_lines()) == 1


def test_an_unreadable_boot_id_is_logged_once_and_no_aoe_command_runs(
    start_worker: Callable[..., WorkerProcess],
) -> None:
    worker = start_worker(boot_id=None)
    host = HostPlayer(worker)
    host.serve_until_quiet()
    assert len(worker.stderr_lines()) == 1
    assert worker.aoe_calls() == []
    assert host.store == {}
    assert worker.is_alive()


def test_closing_stdin_while_idle_ends_the_worker_with_exit_code_0(
    start_worker: Callable[..., WorkerProcess],
) -> None:
    worker = start_worker()
    HostPlayer(worker).serve_until("plugin.storage.set")
    assert worker.is_alive()
    worker.close_stdin()
    assert worker.exit_code() == 0


def test_closing_stdin_while_waiting_for_a_reply_ends_the_worker_with_exit_code_0_when_run_as_the_manifest_does(
    start_worker: Callable[..., WorkerProcess],
) -> None:
    worker = start_worker(as_module=True)
    worker.next_request()
    worker.close_stdin()
    assert worker.exit_code() == 0
    assert worker.aoe_calls() == []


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
