import pytest

from worklog_terminal import keys

ARROWS = (("A", "up"), ("B", "down"), ("C", "right"), ("D", "left"))


@pytest.mark.parametrize("intro", [b"\x1b[", b"\x1bO"])
@pytest.mark.parametrize(("final_byte", "name"), ARROWS)
def test_arrows_parse_in_both_escape_forms(intro: bytes, final_byte: str, name: str) -> None:
    assert keys.parse(intro + final_byte.encode()) == ([name], b"")


@pytest.mark.parametrize(("buf", "name"), [(b"\x1b[5~", "pgup"), (b"\x1b[6~", "pgdn")])
def test_page_keys_parse(buf: bytes, name: str) -> None:
    assert keys.parse(buf) == ([name], b"")


@pytest.mark.parametrize("sequence", [b"\x1b[A", b"\x1bOA"])
@pytest.mark.parametrize("split_at", [1, 2])
def test_arrow_split_across_reads_parses_as_one_key(sequence: bytes, split_at: int) -> None:
    parsed, rest = keys.parse(sequence[:split_at])
    assert parsed == []
    assert keys.parse(rest + sequence[split_at:]) == (["up"], b"")


def test_trailing_lone_esc_is_held_until_final() -> None:
    assert keys.parse(b"\x1b") == ([], b"\x1b")
    assert keys.parse(b"j\x1b") == (["j"], b"\x1b")
    assert keys.parse(b"\x1b", final=True) == (["esc"], b"")


@pytest.mark.parametrize(
    ("buf", "expected"),
    [
        (b"\r", ["enter"]),
        (b"\x7f", ["backspace"]),
        (b"\x03", ["ctrl-c"]),
        (b"j-y", ["j", "-", "y"]),
        (b"jk\x1b[B", ["j", "k", "down"]),
    ],
)
def test_control_and_printable_keys(buf: bytes, expected: list[str]) -> None:
    assert keys.parse(buf) == (expected, b"")


def test_utf8_character_split_across_reads_is_one_key() -> None:
    encoded = "é".encode()
    parsed, rest = keys.parse(encoded[:1])
    assert parsed == []
    assert keys.parse(rest + encoded[1:]) == (["é"], b"")
    assert keys.parse(encoded) == (["é"], b"")
