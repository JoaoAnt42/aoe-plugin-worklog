from __future__ import annotations

import re
import unicodedata

ESCAPES = re.compile(
    r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|(?:\x1b[\]P_^X]|[\x90\x98\x9d\x9e\x9f])[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)?"
    r"|\x1b[ -/]*[0-~]"
)


def clean(text: object) -> str:
    stripped = re.sub(r"[\r\n\u2028\u2029]+", " ", ESCAPES.sub("", str(text or ""))).replace("\t", "    ")
    return "".join(c for c in stripped if unicodedata.category(c)[0] != "C" and c not in "\ufe0e\ufe0f")


def cell(char: str) -> int:
    if unicodedata.category(char) in ("Mn", "Me"):
        return 0
    return 2 if unicodedata.east_asian_width(char) in "WF" else 1


def cells(text: str) -> int:
    return sum(map(cell, text))


def head(text: str, width: int) -> int:
    used = 0
    for index, char in enumerate(text):
        used += cell(char)
        if used > width:
            return index
    return len(text)


def tail(text: str, width: int) -> str:
    used = 0
    for index in range(len(text) - 1, -1, -1):
        used += cell(text[index])
        if used > width:
            return text[index + 1 :]
    return text


def fit(text: str, width: int) -> str:
    if cells(text) <= width:
        return text
    return text[: head(text, max(0, width - 1))] + "…" * (width > 0)


def wrap(text: str, width: int) -> list[str]:
    if width <= 0:
        return [text]
    rows = []
    while (fits := head(text, width)) < len(text):
        space = text.rfind(" ", 1, fits + 1)
        if space > 0 and text[:space].strip(" "):
            rows.append(text[:space].rstrip(" "))
            text = text[space:].lstrip(" ")
            continue
        cut = max(fits, 1)
        rows.append(text[:cut])
        text = text[cut:]
    return [*rows, text] if text or not rows else rows


def pad(text: str, width: int) -> str:
    fitted = fit(text, width)
    return fitted + " " * (width - cells(fitted))
