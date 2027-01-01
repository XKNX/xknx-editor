"""Searches with the expressions of products end, and the harmless ones run directly."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterator

import pytest

from xknxeditor.prod import regex_guard, text_pattern
from xknxeditor.prod.regex_guard import (
    SearchCancelled,
    SearchTooLong,
    SearchUnavailable,
    find,
    harmless_length,
    scan,
)
from xknxeditor.prod.script import AbortToken, ScriptAborted, ScriptContext, ScriptError

# Takes twice as long with every further "a" before a "b".
_SLOW = "^(a+)+$"
_ENDLESS = "a" * 60 + "b"


@pytest.fixture
def short_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(regex_guard, "TIME_LIMIT", 0.3)


@pytest.fixture
def no_helper(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """No helper process may be used."""

    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("a helper process was used")

    monkeypatch.setattr(regex_guard._helper, "ask", refuse)  # pyright: ignore[reportPrivateUsage]
    yield


@pytest.mark.parametrize(
    "expression",
    [
        r"^[a-zA-Z0-9 _-]{1,50}$",
        r"^(\d{1,3}\.){3}\d{1,3}$",
        r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$",
        r"^\s+|\s+$",
        r"(?P<y>a)(?P=y)",
        r"(?i:abc)(?=\n?\Z)",
        r"(?<=a)(?<!b)[^\]]",
        "",
    ],
)
def test_usual_expressions_are_harmless_in_usual_texts(expression: str) -> None:
    assert harmless_length(expression) >= 500


@pytest.mark.parametrize(
    "expression",
    [
        _SLOW,
        r"(a|a)*$",
        r"(a|ab|b)*c",
        r"([\w-]+\.)+$",
        r"(a*)*",
        r"(?:(?:a?){20}){20}b",
        r"a*a*a*a*a*a*a*b",
        r"(a?){40}a{40}",
        # Digits and bounds that are text to one engine or both.
        "^((a+)+){\u0660}",
        r"^((a+)+){,0}",
        r"^((a+)+){0}",
        r"^((a+)+){0,0}",
    ],
)
def test_expressions_with_many_ways_are_not(expression: str) -> None:
    assert harmless_length(expression) < 60


@pytest.mark.parametrize(
    "expression",
    ["[](a+)+]", "[^](a+)+]", "(?x)a # (", "(?#)a", "a)", "(a", "[a", "*a", "(" * 200],
)
def test_what_is_not_understood_is_not_harmless(expression: str) -> None:
    assert harmless_length(expression) == -1


@pytest.mark.usefixtures("short_limit")
def test_an_empty_text_can_take_long_too() -> None:
    expression = r"(?:(?:^){30000}){30000}(?!)"
    assert harmless_length(expression) == -1
    with pytest.raises(SearchTooLong):
        find(expression, "")
    ctx = ScriptContext(
        script="function h() { return /(?:(?:^){30000}){30000}(?!)/.test(''); }"
    )
    with pytest.raises(ScriptError, match="takes too long"):
        ctx.invoke("h", [])


def test_a_harmless_length_holds() -> None:
    for expression in (r"^\s+|\s+$", r"^(\d{1,3}\.){3}\d{1,3}$", r"a*a*b", _SLOW):
        text = "a" * harmless_length(expression)
        for value in (text, " " * len(text) + "!", "1" * len(text)):
            started = time.monotonic()
            re.search(expression, value)
            assert time.monotonic() - started < 2


@pytest.mark.usefixtures("no_helper")
def test_a_harmless_search_runs_directly() -> None:
    assert find("^[a-z]+$", "abc")
    assert not find("^[a-z]+$", "ab1")
    ctx = ScriptContext(script="function h(s) { return s.replace(/\\s+/g, '-'); }")
    assert ctx.invoke("h", ["a  b c"]).value == "a-b-c"


def test_a_search_that_ends_has_its_result() -> None:
    assert find(_SLOW, "a" * 40)
    assert not find(_SLOW, "a" * 12 + "b")


@pytest.mark.usefixtures("short_limit")
def test_a_search_that_does_not_end_is_stopped_and_the_next_one_runs() -> None:
    started = time.monotonic()
    with pytest.raises(SearchTooLong):
        find(_SLOW, _ENDLESS)
    assert time.monotonic() - started < 15
    assert find(_SLOW, "a" * 41)


def test_a_search_can_be_cancelled() -> None:
    with pytest.raises(SearchCancelled):
        scan(_SLOW, "", _ENDLESS, 0, lambda: True)


def test_without_a_helper_process_only_harmless_searches_run(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def fail(_method: str) -> None:
        raise OSError("no processes")

    monkeypatch.setattr(regex_guard, "_helper", regex_guard._Helper())  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(regex_guard.multiprocessing, "get_context", fail)
    with caplog.at_level(logging.WARNING):
        assert find("^a+$", "a" * 42)
        with pytest.raises(SearchUnavailable):
            find(_SLOW, "a" * 42)
        assert text_pattern.is_match("^(b+)+$", "a" * 42)
        with pytest.raises(ScriptError, match="cannot be checked"):
            _call("test", "a" * 42)
    # Not tried again at once, but later.
    assert [r.message for r in caplog.records] == [
        "the process for searches of products fails: no processes"
    ]
    monkeypatch.undo()
    helper = regex_guard._Helper()  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(regex_guard, "_helper", helper)
    monkeypatch.setattr(helper, "_retry_at", time.monotonic() - 1)
    try:
        assert find(_SLOW, "a" * 42)
    finally:
        helper.stop()


def test_a_scan_tells_where_the_next_searches_begin() -> None:
    assert scan("a|x*", "g", "a.a", 0) == [0, 1, 2, 3, 4]
    assert scan("a", "", "aaa", 0) == [0]
    with pytest.raises(SearchTooLong):  # not run without a trial that ended
        scan("(", "", "aaa", 0)


# ---- text patterns ---------------------------------------------------------------------------


@pytest.mark.usefixtures("short_limit")
def test_a_text_pattern_that_takes_too_long_is_not_checked_any_more(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(text_pattern, "_TOO_SLOW", set[str]())
    assert not text_pattern.is_match(_SLOW, "a" * 11 + "b")
    with caplog.at_level(logging.WARNING):
        assert text_pattern.is_match(_SLOW, _ENDLESS)
        started = time.monotonic()
        assert text_pattern.is_match(_SLOW, _ENDLESS + "b")
        assert time.monotonic() - started < 0.2
    assert len(caplog.records) == 1


# ---- scripts ---------------------------------------------------------------------------------

_SCRIPT = r"""
function test(s) { return /^(a+)+$/.test(s); }
function caught(s) { try { return test(s); } catch (e) { return e.message; } }
function forever(s) { while (true) { try { test(s); } catch (e) {} } }
function parts(s) { return s.split(/(?:a+)+,/).length; }
function cut(s) { return s.replace(/(\s|x)+/g, ""); }
function all(s) { return s.match(/(?:\w+)+/g).join("|"); }
function from(s) { var r = /(?:a+)+$/g; r.lastIndex = 3; return r.exec(s).index + "," + r.lastIndex; }
function patched(s) {
  Object.defineProperty = Object.create = null;
  RegExp.prototype.exec = function () { return null; };
  return test(s);
}
function swapped(s) {
  var r = /a/g;
  r.lastIndex = { valueOf: function () { r.compile("^(a+)+$", "g"); return 0; } };
  return r.test(s);
}
function swappedLocal(s) {
  var r = /a/;
  r.lastIndex = { valueOf: function () { r.compile("^(a+)+$"); return 0; } };
  return r.test(s);
}
function told(s) {
  var r = /a/, f = function () { r.compile("^(a+)+$"); return ["re.limit", "a"]; };
  Array.prototype.toJSON = f;
  Object.prototype.toJSON = f;
  try { return r.test(s) + "," + /^(a+)+$/.test(s); }
  finally { delete Array.prototype.toJSON; delete Object.prototype.toJSON; }
}
function index(s) {
  var o = { valueOf: function () { return 2; } };
  var single = /a/, all = /a/g;
  single.lastIndex = all.lastIndex = o;
  var found = single.test(s) + "," + all.test(s);
  return found + "," + (single.lastIndex === o) + "," + all.lastIndex;
}
function kept(s) {
  Array.prototype.toJSON = function () { return 7; };
  Object.prototype.a = 1;
  var found = /b/.test(s);
  var same = Array.prototype.toJSON();
  delete Array.prototype.toJSON;
  delete Object.prototype.a;
  return found + "," + same;
}
"""


def _call(function: str, text: str, deadline: float | None = None) -> object:
    ctx = ScriptContext(script=_SCRIPT, deadline=deadline)
    return ctx.invoke(function, [text]).value


@pytest.mark.parametrize(
    ("function", "text", "expected"),
    [
        ("test", "a" * 30, True),
        ("test", "a" * 12 + "b", False),
        ("cut", "ab  x " * 500, "ab" * 500),
        ("all", "abcd efgh! " * 50, "|".join(["abcd|efgh"] * 50)),
        ("from", "a" * 30, "3,30"),
        ("kept", "abc", "true,7"),
        ("index", "abca", "true,true,true,4"),
        ("index", "a", "true,false,true,0"),
    ],
)
def test_searches_of_scripts_have_their_result(
    function: str, text: str, expected: object
) -> None:
    assert _call(function, text) == expected


@pytest.mark.usefixtures("short_limit")
@pytest.mark.parametrize(
    ("function", "text"), [("test", _ENDLESS), ("parts", "a" * 60)]
)
def test_a_search_of_a_script_is_stopped(function: str, text: str) -> None:
    with pytest.raises(ScriptError, match="takes too long"):
        _call(function, text)


@pytest.mark.usefixtures("short_limit")
def test_a_script_can_catch_that_and_ends_at_its_deadline() -> None:
    message = "The search with the regular expression takes too long"
    assert _call("caught", _ENDLESS) == message
    started = time.monotonic()
    with pytest.raises(ScriptAborted):
        _call("forever", _ENDLESS, deadline=0.5)
    assert time.monotonic() - started < 15


@pytest.mark.usefixtures("short_limit")
@pytest.mark.parametrize("function", ["patched", "swapped", "swappedLocal", "told"])
def test_a_script_cannot_get_between(function: str) -> None:
    with pytest.raises(ScriptError, match="takes too long"):
        _call(function, _ENDLESS)


def test_stopping_a_script_ends_its_search(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(regex_guard, "TIME_LIMIT", 60.0)
    abort = AbortToken()
    ctx = ScriptContext(script=_SCRIPT, abort=abort)
    ask = regex_guard._helper.ask  # pyright: ignore[reportPrivateUsage]

    def stop_meanwhile(*args: object) -> object:
        abort.request()
        return ask(*args)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(regex_guard._helper, "ask", stop_meanwhile)  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(ScriptAborted):
        ctx.invoke("test", [_ENDLESS])
