"""Text patterns are .NET regular expressions, checked as ``Regex.IsMatch`` does."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import pytest

from xknxeditor.namespaces.intermediate.parameter_type_t_type_text import (
    ParameterTypeTypeText,
)
from xknxeditor.prod.script.values import check_value
from xknxeditor.prod.text_pattern import compile_pattern, is_match, translate

from .corpus import PATTERNS, VALUES

_GOLDEN = Path(__file__).parent / "golden" / "is_match.json"


def test_the_golden_file_covers_the_corpus() -> None:
    results = json.loads(_GOLDEN.read_text(encoding="utf-8"))["results"]
    assert [(p, v) for p, v, _ in results] == [(p, v) for p in PATTERNS for v in VALUES]


def test_every_probe_matches_as_in_net() -> None:
    results = json.loads(_GOLDEN.read_text(encoding="utf-8"))["results"]
    differences = [
        (pattern, value, expected)
        for pattern, value, expected in results
        if ("1" if is_match(pattern, value) else "0") != expected
    ]
    assert differences == []


@pytest.mark.parametrize(
    ("pattern", "python"),
    [
        (r"\A[a-z]*\z", r"\A[a-z]*\Z"),
        (r"a\Z", r"a(?=\n?\Z)"),
        (r"\Ga", r"\Aa"),
        (r"(?<y>a)\k<y>", r"(?P<y>a)(?P=y)"),
        (r"(?'y'a)\k'y'", r"(?P<y>a)(?P=y)"),
        (r"a(?i)b|c", r"a(?i:b)|(?i:c)"),
        (r"(?n)(a)", r"(a)"),
        (r"(?i-s:a)", r"(?i-s:a)"),
        (r"x{,3}", r"x\{,3}"),
        (r"[a&&b|c~]", r"[a\&\&b\|c\~]"),
        (r"\e\cA", r"\x1b\x01"),
        (r"(?<=a)(?<!b)", r"(?<=a)(?<!b)"),
        (r"(?<1>a)", r"(a)"),
    ],
)
def test_translation(pattern: str, python: str) -> None:
    assert translate(pattern) == python


@pytest.mark.parametrize(
    "pattern",
    [
        r"\p{IsBasicLatin}",
        r"[a-z-[aeiou]]",
        r"(?<a-b>x)",
        r"[\P{L}]",
        r"a)",
        r"(a",
        r"[a",
        "a\\",
        r"\k",
        r"\p",
        r"\c",
    ],
)
def test_a_pattern_without_translation_lets_every_value_through(
    pattern: str, caplog: pytest.LogCaptureFixture
) -> None:
    with pytest.raises(ValueError):
        translate(pattern)
    compile_pattern.cache_clear()
    with caplog.at_level(logging.WARNING, logger="xknxeditor.prod.text_pattern"):
        assert is_match(pattern, "anything")
    assert "not checked" in caplog.text


def test_a_pattern_python_cannot_compile_lets_every_value_through() -> None:
    assert compile_pattern(r"a{2,1}") is None
    assert is_match(r"a{2,1}", "b")


def test_a_category_is_the_characters_of_a_net_string() -> None:
    letters = compile_pattern(r"^\p{L}$")
    assert isinstance(letters, re.Pattern)
    assert letters.search("ä") and not letters.search("1")
    # A letter outside the BMP is a surrogate pair in .NET, no letter.
    assert not letters.search("\U00010400")


def test_check_value_uses_the_net_pattern() -> None:
    text = ParameterTypeTypeText(size_in_bit=160, pattern=r"\A[A-Za-z0-9-]*\z")
    assert check_value("", text) == ""
    assert check_value("Living-1", text) == "Living-1"
    for invalid in ("Living 1", "Living-1\n"):
        with pytest.raises(ValueError, match="required format"):
            check_value(invalid, text)
