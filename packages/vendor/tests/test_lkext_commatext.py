"""The comma-separated item lists of the LkExt plug-in's record lines."""

import pytest

from xknxeditor.vendor.lkext import commatext


@pytest.mark.parametrize(
    ("items", "text"),
    [
        ([], ""),
        ([""], '""'),
        (["", ""], ","),
        (["a", ""], "a,"),
        (["", "a"], ",a"),
        (["a", "", "b"], "a,,b"),
        (["a b"], '"a b"'),
        (["a,b"], '"a,b"'),
        (['a"b'], '"a""b"'),
        (['""'], '""""""'),
        (["\x01"], '"\x01"'),
        (["a\tb"], '"a\tb"'),
        (["\x7f", "ä€"], "\x7f,ä€"),
        (["a\x00 b"], "a\x00 b"),
        ([" a\x00"], '" a\x00"'),
        (["1", "x y", "", "z"], '1,"x y",,z'),
    ],
)
def test_write(items: list[str], text: str) -> None:
    assert commatext.write(items) == text


@pytest.mark.parametrize(
    ("text", "items"),
    [
        ("", []),
        ("   ", []),
        ('""', [""]),
        ("a", ["a"]),
        ("a,,b", ["a", "", "b"]),
        (",a", ["", "a"]),
        (",", ["", ""]),
        ("a,", ["a", ""]),
        ("a, ", ["a"]),
        (" a , b ", ["a", "b"]),
        ("a b", ["a", "b"]),
        ("a\tb", ["a", "b"]),
        ('"a b",c', ["a b", "c"]),
        ('"a""b"', ['a"b']),
        ('""""""', ['""']),
        ('"a b"c', ["a b", "c"]),
        ('"open', ["open"]),
        ("a\x00,b", ["a"]),
        ('"a\x00b",c', ["a"]),
    ],
)
def test_read(text: str, items: list[str]) -> None:
    assert commatext.read(text) == items


@pytest.mark.parametrize(
    "items",
    [
        [""],
        ["", ""],
        ["a", ""],
        ["", "a", ""],
        ['"', '""', ",", " ", "a b", "x,y"],
        ["Next from Objekt 0 5", "true", "-1", "Ende"],
    ],
)
def test_round_trip(items: list[str]) -> None:
    assert commatext.read(commatext.write(items)) == items
