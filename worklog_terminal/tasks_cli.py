from __future__ import annotations

import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class Outcome:
    ok: bool
    stdout: str
    error: str


def run(args: list[str], timeout: float = 10) -> Outcome:
    try:
        done = subprocess.run(  # noqa: S603
            ["tasks", *args],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
    except FileNotFoundError:
        return Outcome(ok=False, stdout="", error="tasks: command not found")
    except subprocess.TimeoutExpired:
        return Outcome(ok=False, stdout="", error=f"tasks: no reply after {timeout:g} s")
    except OSError as error:
        return Outcome(ok=False, stdout="", error=f"tasks: {error.strerror or error}")
    if done.returncode == 0:
        return Outcome(ok=True, stdout=done.stdout, error="")
    lines = [line for line in done.stderr.splitlines() if line.strip()]
    return Outcome(ok=False, stdout=done.stdout, error=lines[-1] if lines else f"tasks: exited with {done.returncode}")
