"""With Persist Group Monitor Telegrams on (off by default), what empties or replaces the Group
Monitor does the same to the project's file: the window asks first, and an unreadable file is kept."""

from __future__ import annotations

import math
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui

from editor_gui import settings
from editor_gui.plugins.base import PluginAPI
from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.monitor import persistence, table
from editor_gui.plugins.monitor.messages import S as M
from editor_gui.plugins.monitor.plugin import MonitorPlugin
from editor_gui.plugins.monitor.records import MonitorRecord, RecordKind
from editor_gui.plugins.monitor.service import MonitorKind
from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.tests.screen import Screen
from editor_gui.plugins.monitor.xmlio import export_xml
from editor_gui.runtime.wiring import build_monitor

_RAW = bytes.fromhex("2900BCE0102F1820010081")


def _telegram(ticks: int = 0) -> MonitorRecord:
    return MonitorRecord(kind=RecordKind.TELEGRAM, ticks=ticks, raw=_RAW)


class Editor:
    """The monitor plugin with a project open."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, persist: bool) -> None:
        connection = ConnectionService()
        connection.set_logger(MagicMock())
        self.told: list[str] = []
        project = SimpleNamespace(
            is_open=True,
            loading=False,
            revision=1,
            path=None,
            devices=[],
            unloaded_devices=[],
            group_addresses=[],
            group_address_style=None,
            get_space_tree=list,
            get_project_metadata=lambda: SimpleNamespace(name="House"),
            ensure_guid=lambda: "guid-a",
            subscribe=lambda _event, _callback: lambda: None,
        )
        api = SimpleNamespace(
            connection=connection,
            project=project,
            log=MagicMock(),
            tell_refused=self.told.append,
        )
        plugin_api = cast(PluginAPI, api)
        service, self.recording = build_monitor(plugin_api)
        self.plugin = MonitorPlugin(plugin_api, service, self.recording)
        self.recording.set_persist(persist)
        self.log = self.plugin.service.channel(MonitorKind.GROUP).log
        self.file = persistence.group_file("guid-a", "House")
        self.screen = Screen(monkeypatch, self.plugin.panels[0].render)

    def autosave(self) -> None:
        """A frame in which a save is due, and its end."""
        self.recording._last_autosave = -math.inf  # pyright: ignore[reportPrivateUsage]
        self.recording.autosave_tick()
        thread = self.recording._saver._thread  # pyright: ignore[reportPrivateUsage]
        if thread is not None:
            thread.join(30)

    @property
    def saved(self) -> int:
        return len(persistence.load(self.file))

    def press(self, icon: str, name: str) -> None:
        self.screen.click(f"{icon}##{name}_{MonitorKind.GROUP.value}")


@pytest.fixture(autouse=True)
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for module in (settings, persistence):
        monkeypatch.setattr(module, "config_dir", lambda: tmp_path)
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def test_clear_after_an_automatic_save_asks(monkeypatch: pytest.MonkeyPatch) -> None:
    editor = Editor(monkeypatch, persist=True)
    for ticks in range(500):
        editor.log.append(_telegram(ticks))
    editor.autosave()
    assert editor.saved == 500 and not editor.log.has_unsaved
    editor.press(table.ICON_CLEAR, S.MONITOR_CLEAR)
    assert editor.screen.shows(S.QUESTION_CLEAR_SAVED)
    editor.screen.click(S.BTN_NO)
    editor.autosave()
    assert len(editor.log) == editor.saved == 500
    # Yes: the emptied recording is saved, as intended.
    editor.press(table.ICON_CLEAR, S.MONITOR_CLEAR)
    editor.screen.click(S.BTN_YES)
    editor.autosave()
    assert len(editor.log) == editor.saved == 0


def test_the_question_before_an_import_names_the_saved_telegrams(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    editor = Editor(monkeypatch, persist=True)
    editor.plugin.service.stop(MonitorKind.GROUP)
    for ticks in range(3):
        editor.log.append(_telegram(ticks))
    editor.autosave()
    # Also with the recording stopped, where nothing else is asked about.
    editor.press(table.ICON_IMPORT, S.TOOL_IMPORT)
    assert editor.screen.shows(S.QUESTION_IMPORT_SAVED)
    editor.screen.click(S.BTN_NO)
    assert not editor.screen.opening
    assert editor.saved == 3
    editor.press(table.ICON_IMPORT, S.TOOL_IMPORT)
    editor.screen.click(S.BTN_YES)
    path = tmp_path / "log.xml"
    path.write_bytes(export_xml([_telegram()]))
    editor.screen.opening[-1].choose(path)
    editor.screen.frame()
    editor.autosave()
    assert len(editor.log) == editor.saved == 1


def test_without_saved_telegrams_nothing_is_said_about_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    editor = Editor(monkeypatch, persist=False)
    editor.log.append(_telegram())
    editor.press(table.ICON_CLEAR, S.MONITOR_CLEAR)
    assert editor.screen.shows(S.QUESTION_CLEAR_UNSAVED)
    editor.screen.click(S.BTN_NO)
    editor.log.mark_saved()
    editor.press(table.ICON_CLEAR, S.MONITOR_CLEAR)
    assert len(editor.log) == 0
    # Persisted, but only the start of a recording and no telegram: nothing to lose.
    editor.recording.set_persist(True)
    editor.log.append(MonitorRecord(kind=RecordKind.START, ticks=0))
    editor.press(table.ICON_CLEAR, S.MONITOR_CLEAR)
    assert len(editor.log) == 0


def test_the_user_is_told_about_a_damaged_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    file = persistence.group_file("guid-a", "House")
    file.parent.mkdir(parents=True)
    file.write_bytes(b"<CommunicationLog><Tel")
    editor = Editor(monkeypatch, persist=True)
    editor.log.append(_telegram())
    editor.autosave()
    assert editor.saved == 1
    [kept] = [path for path in file.parent.iterdir() if path != file]
    assert kept.read_bytes() == b"<CommunicationLog><Tel"
    assert editor.told == [M.SAVED_UNREADABLE.format(path=kept)]
    editor.recording.autosave_tick()
    assert len(editor.told) == 1
