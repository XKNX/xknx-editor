"""With Persist Group Monitor Telegrams on (off by default), what empties or replaces the Group
Monitor does the same to the project's file: the window asks first, and an unreadable file is kept."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.monitor import table
from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.tests.saved_with_project_support import (
    Editor,
    _telegram,
)
from xknxeditor.app import settings
from xknxeditor.app.plugins.monitor import persistence
from xknxeditor.app.plugins.monitor.messages import S as M
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.service import MonitorKind
from xknxeditor.app.plugins.monitor.xmlio import export_xml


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
