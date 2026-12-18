from __future__ import annotations

import codecs
import re

NAMES = {
    "\r": "enter",
    "\x7f": "backspace",
    "\x03": "ctrl-c",
    "\x1b[A": "up",
    "\x1bOA": "up",
    "\x1b[B": "down",
    "\x1bOB": "down",
    "\x1b[C": "right",
    "\x1bOC": "right",
    "\x1b[D": "left",
    "\x1bOD": "left",
    "\x1b[5~": "pgup",
    "\x1b[6~": "pgdn",
}
CHUNK = re.compile(r"\x1b[\[O][0-9;]*[A-Za-z~]|\x1b|.", re.DOTALL)
UNFINISHED_ESCAPE = re.compile(rb"\x1b(?:[\[O][0-9;]*)?\Z")


def _name(chunk: str) -> str | None:
    if chunk in NAMES:
        return NAMES[chunk]
    if chunk == "\x1b":
        return "esc"
    return chunk if len(chunk) == 1 and chunk.isprintable() else None


def parse(buf: bytes, *, final: bool = False) -> tuple[list[str], bytes]:
    held = UNFINISHED_ESCAPE.search(buf)
    unfinished = buf[held.start() :] if held else b""
    decoder = codecs.getincrementaldecoder("utf-8")("ignore")
    text = decoder.decode(buf[: len(buf) - len(unfinished)])
    names = [_name(chunk) for chunk in CHUNK.findall(text)]
    rest = decoder.getstate()[0] + unfinished
    if final and rest == b"\x1b":
        names.append("esc")
        rest = b""
    return [name for name in names if name is not None], rest
