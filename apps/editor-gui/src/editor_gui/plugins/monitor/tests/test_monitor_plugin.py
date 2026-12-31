"""The monitor plugin between the connection, the project and the window: where the frames of the
bus monitor go, and whose names the monitors show."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.app.palette_places import menu_items, tab_items
from editor_gui.app.palette_search import PaletteItem, PaletteSearch
from editor_gui.plugins.monitor import table
from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.tests.saved_with_project_support import (
    Editor,
    _telegram,
)
from editor_gui.plugins.monitor.tests.screen import Screen
from editor_gui.strings import set_locale
from xknxeditor.app import settings
from xknxeditor.app.plugins.connection.busmonitor import build_busmon_ind, encode_tp1
from xknxeditor.app.plugins.connection.service import BusmonitorState
from xknxeditor.app.plugins.monitor import persistence
from xknxeditor.app.plugins.monitor.formatting import raw_reason
from xknxeditor.app.plugins.monitor.raw_reason import RawReason
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.service import MonitorKind

# pyright: reportPrivateUsage=false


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


def _project(editor: Editor) -> Any:
    return editor.plugin._api.project


def _device(address: str, name: str) -> Any:
    return SimpleNamespace(
        node_id=1,
        individual_address=address,
        display_name=name,
        name=name,
        description="",
    )


def test_the_bus_monitors_frames_reach_its_own_log(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    editor = Editor(monkeypatch, persist=False)
    connection = editor.plugin._api.connection
    connection.set_busmonitor_state(BusmonitorState.STARTING)
    connection.set_busmonitor_state(BusmonitorState.RUNNING)
    connection.dispatch_busmonitor_cemi(
        build_busmon_ind(
            encode_tp1(source=0x1101, destination=0x0A03, group=True, tpdu=b"\0\x81")
        )
    )
    connection.dispatch_link_state(False)
    connection.set_busmonitor_state(BusmonitorState.OFF)
    log = editor.plugin.service.channel(MonitorKind.BUS).log
    assert [record.kind for record in log.snapshot()] == [
        RecordKind.START,
        RecordKind.TELEGRAM,
        RecordKind.CONNECTION_LOST,
        RecordKind.STOP,
    ]
    assert len(editor.log) == 0


def test_the_names_follow_the_project(monkeypatch: pytest.MonkeyPatch) -> None:
    editor = Editor(monkeypatch, persist=False)
    project = _project(editor)
    project.devices = [_device("1.1.1", "Switch")]
    first = editor.plugin._project_index()
    assert first.devices[0x1101].name == "Switch"
    assert editor.plugin._project_index() is first
    # Renamed: not before the project is complete again.
    project.devices = [_device("1.1.1", "Dimmer")]
    project.revision, project.loading = 2, True
    assert editor.plugin._project_index() is first
    project.loading = False
    assert editor.plugin._project_index().devices[0x1101].name == "Dimmer"
    project.is_open = False
    assert editor.plugin._project_index().devices == {}


def test_a_project_without_group_addresses_is_not_no_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    editor = Editor(monkeypatch, persist=False)
    project = _project(editor)
    record = _telegram(0)

    def reason() -> RawReason | None:
        return raw_reason(record, editor.plugin._project_index())

    assert reason() is RawReason.NOT_IN_PROJECT
    ga = SimpleNamespace(
        id=7, address="3/0/32", name="", datapoint_type=None, raw=0x1820, description=""
    )
    project.group_addresses = [ga]
    project.revision += 1
    assert reason() is RawReason.NO_TYPE
    project.addresses_with_differing_objects = lambda: frozenset({7})
    project.revision += 1
    assert reason() is RawReason.OBJECTS_DIFFER
    project.is_open, project.group_addresses = False, []
    assert reason() is None


def test_the_filtered_rows_stay_while_the_project_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In the panel, filtered for the name of the sender."""
    editor = Editor(monkeypatch, persist=False)
    project = _project(editor)
    api: Any = editor.plugin._api
    api.late_view = lambda _name: True
    # The senders of the telegrams: 1.0.47 and, in every second one, 1.1.1.
    project.devices = [_device("1.0.47", "Switch"), _device("1.1.1", "Dimmer")]
    other = bytes.fromhex("2900BCE011011820010081")
    for ticks in range(1000):
        record = _telegram(ticks)
        if ticks % 2:
            record.raw = other
        editor.log.append(record)
    view = editor.plugin._panel._views[MonitorKind.GROUP]
    view.filter = "switch"
    editor.screen.frame()
    while view.filtering:
        editor.screen.frame()
    switch = [r for r in editor.log.snapshot() if r.raw != other and r.is_telegram]
    assert view.view == switch and len(switch) == 500
    monkeypatch.setattr(table, "_FILTER_BUDGET", -1.0)
    # A parameter was changed: the names are the same.
    project.revision += 1
    editor.screen.frame()
    assert view.filtering
    while view.filtering:
        assert view.view == switch
        editor.screen.frame()
    assert view.view == switch
    project.devices = [_device("1.0.47", "Sensor"), _device("1.1.1", "Switch")]
    project.revision += 1
    editor.screen.frame()
    assert view.filtering and view.view == switch
    while view.filtering:
        editor.screen.frame()
    assert view.view == [r for r in editor.log.snapshot() if r.raw == other]


def test_the_telegrams_go_to_the_file_of_their_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    editor = Editor(monkeypatch, persist=True)
    project = _project(editor)
    editor.log.append(_telegram(1))
    editor.recording.flush_current()
    project.ensure_guid = lambda: "guid-b"
    editor.recording.autosave_tick()
    assert len(editor.log) == 0
    editor.log.append(_telegram(2))
    editor.log.append(_telegram(3))
    editor.plugin.on_unload()
    assert editor.saved == 1
    assert len(persistence.load(persistence.group_file("guid-b", "House"))) == 2


def test_switching_persistence_off_and_on(monkeypatch: pytest.MonkeyPatch) -> None:
    editor = Editor(monkeypatch, persist=True)
    editor.log.append(_telegram())
    editor.recording.set_persist(False)
    assert editor.saved == 1  # written a last time
    editor.log.append(_telegram())
    editor.recording.flush_current()
    assert editor.saved == 1
    # Emptied meanwhile: what the file has comes back.
    editor.log.clear()
    editor.recording.set_persist(True)
    assert [r.kind for r in editor.log.snapshot()] == [RecordKind.TELEGRAM]
    editor.recording.set_persist(False)
    # Without a project there is no file to write to.
    _project(editor).is_open = False
    editor.recording.set_persist(True)
    editor.log.append(MonitorRecord(kind=RecordKind.TELEGRAM, ticks=0, raw=b"\x29"))
    editor.recording.flush_current()
    assert editor.saved == 1


def test_the_file_size_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    editor = Editor(monkeypatch, persist=True)
    editor.recording.set_max_file_mb(3)
    assert Editor(monkeypatch, persist=True).recording.max_file_mb == 3
    editor.recording.set_max_file_mb(-1)
    assert editor.recording.max_file_mb == 0


def test_the_folder_button_opens_the_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    editor = Editor(monkeypatch, persist=False)
    opened: list[Path] = []
    (folder,) = [
        s for s in editor.plugin.settings(opened.append) if s.key == "monitor_folder"
    ]
    assert folder.render is not None
    Screen(monkeypatch, folder.render).click(S.SETTING_OPEN_FOLDER)
    assert opened == [persistence.monitor_dir()] and opened[0].is_dir()


# --- the command palette ---


def test_recording_is_started_and_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    monitor = Editor(monkeypatch, persist=False)

    def offered() -> list[tuple[str, str]]:
        return [(a.label, a.section) for a in monitor.plugin.menu_actions()]

    service = monitor.plugin.service
    service.stop(MonitorKind.GROUP)
    service.stop(MonitorKind.ACTIVITY)
    assert offered() == [
        (S.TOOL_START, S.MONITOR_TAB_GROUP),
        (S.TOOL_START, S.MONITOR_TAB_ACTIVITY),
    ]
    monitor.plugin.menu_actions()[0].run()
    assert service.channels[MonitorKind.GROUP].recording
    assert not service.channels[MonitorKind.ACTIVITY].recording
    assert offered()[0] == (S.TOOL_STOP, S.MONITOR_TAB_GROUP)
    monitor.plugin.menu_actions()[0].run()
    assert not service.channels[MonitorKind.GROUP].recording


@pytest.mark.parametrize("locale", ["en", "de"])
def test_a_monitor_typed_in_the_palette_keeps_recording(
    monkeypatch: pytest.MonkeyPatch, locale: str
) -> None:
    """Enter runs the first entry: the tab of that name, not the end of its recording."""
    set_locale(locale)
    try:
        monitor = Editor(monkeypatch, persist=False)
        plugin, service = monitor.plugin, monitor.plugin.service
        (window,) = plugin.panels
        shown: list[str] = []
        entries = [
            *menu_items("", plugin.menu_actions()),
            PaletteItem(window.label, "Panels", lambda: shown.append("panel")),
            *tab_items(window.label, plugin.panel, lambda: shown.append("tab")),
        ]
        search = PaletteSearch()
        for name in (window.label, *(tab.label for tab in plugin.panel.tabs())):
            for typed in (name, name.lower(), name[:-1]):
                (first, *_) = search.find(typed, entries, (), 20).rows
                if typed != name[:-1]:
                    assert first.label == name
                first.action()
        assert set(shown) == {"panel", "tab"}
        assert service.channels[MonitorKind.GROUP].recording
        assert service.channels[MonitorKind.ACTIVITY].recording
        # Still found by the monitor's name.
        typed = f"{S.TOOL_STOP} {S.MONITOR_TAB_GROUP}"
        search.find(typed, entries, (), 20).rows[0].action()
        assert not service.channels[MonitorKind.GROUP].recording
    finally:
        set_locale("en")


def test_a_tab_asked_for_is_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    monitor = Editor(monkeypatch, persist=False)
    panel, screen = monitor.plugin.panel, monitor.screen
    screen.frame()
    screen.frame()
    assert not screen.shows(S.STATS_EMPTY)
    panel.open_tab("statistics")
    for _ in range(3):
        screen.frame()
    assert screen.shows(S.STATS_EMPTY)
    assert [tab.label for tab in panel.tabs()][-1] == S.MONITOR_TAB_STATISTICS
