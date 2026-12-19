from __future__ import annotations

import subprocess
import tempfile
from dataclasses import dataclass
from typing import IO


@dataclass(frozen=True)
class Outcome:
    ok: bool
    stdout: str
    error: str


def _last_line(text: str) -> str:
    lines = [line for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def run(args: list[str], timeout: float = 10, program: str = "tasks") -> Outcome:
    try:
        done = subprocess.run(  # noqa: S603
            [program, *args],
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
    except FileNotFoundError:
        return Outcome(ok=False, stdout="", error=f"{program}: command not found")
    except subprocess.TimeoutExpired:
        return Outcome(ok=False, stdout="", error=f"{program}: no reply after {timeout:g} s")
    except OSError as error:
        return Outcome(ok=False, stdout="", error=f"{program}: {error.strerror or error}")
    if done.returncode == 0:
        return Outcome(ok=True, stdout=done.stdout, error="")
    return Outcome(
        ok=False, stdout=done.stdout, error=_last_line(done.stderr) or f"{program}: exited with {done.returncode}"
    )


class Child:
    def __init__(self, process: subprocess.Popen[bytes], stderr: IO[bytes]) -> None:
        self._process = process
        self._stderr = stderr

    def poll(self) -> int | None:
        return self._process.poll()

    def last_error(self) -> str:
        self._stderr.seek(0)
        return _last_line(self._stderr.read().decode(errors="replace"))


def spawn(argv: list[str]) -> Child:
    stderr = tempfile.TemporaryFile()  # noqa: SIM115
    try:
        process = subprocess.Popen(  # noqa: S603
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=stderr,
            start_new_session=True,
        )
    except OSError:
        stderr.close()
        raise
    return Child(process, stderr)
