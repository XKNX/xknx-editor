"""The interface language at startup: the locale name from Windows decides when there is one,
else the C library's locale. The tests never change the locale of the test process."""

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
    ("name", "language"),
    [
        ("pl-PL", "pl"),
        ("it-IT", "it"),
        ("nb-NO", "nb"),
        ("zh-Hans-CN", "zh"),
        # A language the editor lacks.
        ("ko-KR", "en"),
    ],
)
def test_the_windows_name_decides(
    monkeypatch: pytest.MonkeyPatch, name: str, language: str
) -> None:
    monkeypatch.setattr(main, "os_locale_name", lambda: name)
    monkeypatch.setattr(locale, "getlocale", lambda *_args: ("Polish_Poland", None))
    assert main._detect_locale() == language


def test_without_a_windows_name_getlocale_decides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(main, "os_locale_name", lambda: "")
    monkeypatch.setattr(locale, "getlocale", lambda *_args: ("de_DE", "UTF-8"))
    assert main._detect_locale() == "de"


def test_setlocale_is_called_with_all_and_the_environment(
    monkeypatch: pytest.MonkeyPatch, _locale_calls: list[tuple[int, str]]
) -> None:
    monkeypatch.setattr(main, "os_locale_name", lambda: "pl-PL")
    assert main._detect_locale() == "pl"
    assert _locale_calls == [(locale.LC_ALL, "")]


@pytest.mark.parametrize(
    ("name", "language"),
    [("it-IT", "it"), ("", "en")],
)
def test_a_failing_setlocale_keeps_the_windows_name(
    monkeypatch: pytest.MonkeyPatch, name: str, language: str
) -> None:
    def fail(*_args: object) -> str:
        raise locale.Error("unsupported")

    monkeypatch.setattr(main, "os_locale_name", lambda: name)
    monkeypatch.setattr(locale, "setlocale", fail)
    assert main._detect_locale() == language


@pytest.mark.parametrize(
    ("name", "language"),
    [("sv-SE", "sv"), ("", "en")],
)
def test_a_failing_getlocale_keeps_the_windows_name(
    monkeypatch: pytest.MonkeyPatch, name: str, language: str
) -> None:
    def fail(*_args: object) -> tuple[None, None]:
        raise ValueError("unknown locale")

    monkeypatch.setattr(main, "os_locale_name", lambda: name)
    monkeypatch.setattr(locale, "getlocale", fail)
    assert main._detect_locale() == language
