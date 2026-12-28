"""The interface language at startup: the display language from Windows decides when there is
one, else the C library's locale. The tests never change the locale of the test process."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import locale

import pytest

from editor_gui import main


@pytest.fixture(autouse=True)
def _locale_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, str]]:
    """A C library that leaves the test process's locale alone and records setlocale."""
    calls: list[tuple[int, str]] = []

    def setlocale(category: int, value: str) -> str:
        calls.append((category, value))
        return "C"

    monkeypatch.setattr(locale, "setlocale", setlocale)
    monkeypatch.setattr(locale, "getlocale", lambda *_args: (None, None))
    return calls


@pytest.mark.parametrize(
    ("code", "language"),
    [
        ("pl_PL", "pl"),
        ("it_IT", "it"),
        ("nb_NO", "nb"),
        ("zh_CN", "zh"),
        # A language the editor lacks.
        ("ko_KR", "en"),
    ],
)
def test_the_display_language_decides(
    monkeypatch: pytest.MonkeyPatch, code: str, language: str
) -> None:
    monkeypatch.setattr(main, "os_language", lambda: code)
    monkeypatch.setattr(locale, "getlocale", lambda *_args: ("Polish_Poland", None))
    assert main._detect_locale() == language


@pytest.mark.parametrize("c_locale", ["Polish_Poland", "de_DE"])
def test_the_display_language_wins_over_the_region_format(
    monkeypatch: pytest.MonkeyPatch, c_locale: str
) -> None:
    monkeypatch.setattr(main, "os_language", lambda: "en_US")
    monkeypatch.setattr(locale, "getlocale", lambda *_args: (c_locale, None))
    assert main._detect_locale() == "en"


def test_without_a_display_language_getlocale_decides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(main, "os_language", lambda: "")
    monkeypatch.setattr(locale, "getlocale", lambda *_args: ("de_DE", "UTF-8"))
    assert main._detect_locale() == "de"


def test_setlocale_is_called_with_all_and_the_environment(
    monkeypatch: pytest.MonkeyPatch, _locale_calls: list[tuple[int, str]]
) -> None:
    monkeypatch.setattr(main, "os_language", lambda: "pl_PL")
    assert main._detect_locale() == "pl"
    assert _locale_calls == [(locale.LC_ALL, "")]


@pytest.mark.parametrize(
    ("code", "language"),
    [("it_IT", "it"), ("", "en")],
)
def test_a_failing_setlocale_keeps_the_display_language(
    monkeypatch: pytest.MonkeyPatch, code: str, language: str
) -> None:
    def fail(*_args: object) -> str:
        raise locale.Error("unsupported")

    monkeypatch.setattr(main, "os_language", lambda: code)
    monkeypatch.setattr(locale, "setlocale", fail)
    assert main._detect_locale() == language


@pytest.mark.parametrize(
    ("code", "language"),
    [("sv_SE", "sv"), ("", "en")],
)
def test_a_failing_getlocale_keeps_the_display_language(
    monkeypatch: pytest.MonkeyPatch, code: str, language: str
) -> None:
    def fail(*_args: object) -> tuple[None, None]:
        raise ValueError("unknown locale")

    monkeypatch.setattr(main, "os_language", lambda: code)
    monkeypatch.setattr(locale, "getlocale", fail)
    assert main._detect_locale() == language
