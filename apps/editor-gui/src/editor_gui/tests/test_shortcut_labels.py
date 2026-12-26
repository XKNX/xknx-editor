"""Shortcut labels as the platform writes them: Ctrl on Windows/Linux, Cmd on a Mac (the browser's
platform in the browser view)."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from editor_gui import web
from editor_gui.plugins.bus_diagram.strings import S as BUS_DIAGRAM_S
from editor_gui.plugins.monitor.strings import S as MONITOR_S
from editor_gui.shortcuts import SHORTCUT, delete_key, modifier_key, shortcut
from editor_gui.strings import get_locale, set_locale


@pytest.mark.parametrize(
    ("platform", "expected"),
    [("win32", "Ctrl+E"), ("linux", "Ctrl+E"), ("darwin", "Cmd+E")],
)
def test_native_labels(
    monkeypatch: pytest.MonkeyPatch, platform: str, expected: str
) -> None:
    monkeypatch.setattr(web, "active_hub", None)
    monkeypatch.setattr(sys, "platform", platform)
    label = SHORTCUT.EXPORT
    assert label == expected


@pytest.mark.parametrize("server", ["win32", "darwin"])
@pytest.mark.parametrize(
    ("mac", "expected"), [(False, "Ctrl+Y"), (True, "Cmd+Shift+Z")]
)
def test_browser_labels_follow_the_browser(
    monkeypatch: pytest.MonkeyPatch, server: str, mac: bool, expected: str
) -> None:
    monkeypatch.setattr(web, "active_hub", SimpleNamespace(client_mac=mac))
    monkeypatch.setattr(sys, "platform", server)
    label = SHORTCUT.REDO
    assert label == expected
    assert delete_key() == ("Delete" if mac else "Del")
    assert shortcut("0").endswith("+0")


def test_labels_in_texts_and_the_comment_editor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(web, "active_hub", None)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert "(Cmd+C)" in MONITOR_S.TOOL_COPY_HINT.format(shortcut=SHORTCUT.COPY)
    assert (SHORTCUT.BOLD, SHORTCUT.PASTE) == ("Cmd+B", "Cmd+V")
    for hint in (BUS_DIAGRAM_S.BUS_DIAGRAM_HINT, BUS_DIAGRAM_S.BUS_DIAGRAM_LINKS_HINT):
        text = hint.format(key=modifier_key())
        assert "Cmd+scroll" in text and "Ctrl" not in text
    monkeypatch.setattr(sys, "platform", "win32")
    assert "(Ctrl+C)" in MONITOR_S.TOOL_COPY_HINT.format(shortcut=SHORTCUT.COPY)
    for hint in (BUS_DIAGRAM_S.BUS_DIAGRAM_HINT, BUS_DIAGRAM_S.BUS_DIAGRAM_LINKS_HINT):
        text = hint.format(key=modifier_key())
        assert "Ctrl+scroll" in text and "Cmd" not in text


def test_ctrl_is_named_in_the_ui_language(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "active_hub", None)
    monkeypatch.setattr(sys, "platform", "win32")
    previous = get_locale()
    try:
        set_locale("de")
        assert (shortcut("E"), SHORTCUT.UNDERLINE) == ("Strg+E", "Strg+U")
        assert "(Strg+C)" in MONITOR_S.TOOL_COPY_HINT.format(shortcut=SHORTCUT.COPY)
        assert "Strg+Scrollen" in BUS_DIAGRAM_S.BUS_DIAGRAM_HINT.format(
            key=modifier_key()
        )
        monkeypatch.setattr(sys, "platform", "darwin")
        assert shortcut("E") == "Cmd+E"
    finally:
        set_locale(previous)
