"""Links of other programs are opened by the system, never by a web browser."""

from __future__ import annotations

import subprocess
import sys
from typing import Any
from unittest.mock import Mock

import pytest

from editor_gui import os_open, web

_LINK = "cursor://anysphere.cursor-deeplink/mcp/install?name=x"


@pytest.fixture(autouse=True)
def _no_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "active_hub", None)
    monkeypatch.setattr(os_open.webbrowser, "open", Mock(side_effect=AssertionError))


@pytest.mark.parametrize(
    ("platform", "command"), [("darwin", "open"), ("linux", "xdg-open")]
)
@pytest.mark.parametrize(
    ("result", "opened"),
    [(0, True), (3, False), (subprocess.TimeoutExpired("x", 2), True)],
)
def test_the_exit_code_tells(
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
    command: str,
    result: Any,
    opened: bool,
) -> None:
    process = Mock()
    process.wait.side_effect = [result]
    popen = Mock(return_value=process)
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(subprocess, "Popen", popen)
    assert os_open.open_app_link(_LINK) is opened
    assert popen.call_args.args == ([command, _LINK],)
    process.kill.assert_not_called()


def test_a_system_without_the_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(subprocess, "Popen", Mock(side_effect=FileNotFoundError))
    assert not os_open.open_app_link(_LINK)


@pytest.mark.parametrize("error", [None, OSError("no program for it")])
def test_windows(monkeypatch: pytest.MonkeyPatch, error: OSError | None) -> None:
    start = Mock(side_effect=error)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os_open.os, "startfile", start, raising=False)
    assert os_open.open_app_link(_LINK) is (error is None)
    start.assert_called_once_with(_LINK)


def test_the_browser_ui_opens_it_on_the_users_computer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hub = Mock()
    monkeypatch.setattr(web, "active_hub", hub)
    assert os_open.open_app_link(_LINK)
    hub.open_url.assert_called_once_with(_LINK)
