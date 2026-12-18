from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Outcome:
    ok: bool
    stdout: str
    error: str


def run(args: list[str], timeout: float = 10) -> Outcome:
    raise NotImplementedError
