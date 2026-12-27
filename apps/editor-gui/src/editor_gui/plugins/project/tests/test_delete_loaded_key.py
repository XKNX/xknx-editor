"""Deleting a device downloaded with KNX Secure deletes the key it holds: every question before it
says so, and only then. Tested with the panels of the real plugin and a real project."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.loaded_key_text import loaded_key_text
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests import (
    project_switch_support as test_project_switch,
)
from editor_gui.plugins.project.ui import spaces, topology
from xknxeditor.app.plugins.project.messages import S as M

from ._clicks import Clicks
from .project_switch_support import _FIRST, _SECOND, Editor, _frames, _popup_open

files = test_project_switch.files
editor = test_project_switch.editor


@pytest.fixture
def texts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The wrapped texts drawn, in order."""
    drawn: list[str] = []
    real = imgui.text_wrapped

    def text_wrapped(text: str) -> None:
        drawn.append(text)
        real(text)

    monkeypatch.setattr(imgui, "text_wrapped", text_wrapped)
    return drawn


def _secure(editor: Editor, *node_ids: int, loaded: bool = True) -> None:
    """Commission the devices securely; ``loaded``: they were downloaded so."""
    project = editor.project
    project.set_project_password("test")
    for node_id in node_ids:
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        assert project.set_secure_commissioning(device, True)
        if loaded:
            stored = project.device_keys(device)
            assert stored is not None and stored.tool_key is not None
            project.set_tool_key_loaded(device, stored.tool_key)


def _hint(count: int) -> str:
    return M.DELETE_LOADED_KEYS(count).format(count=count)


def _keys(editor: Editor, node_id: int) -> Any:
    device = editor.project.find_device_by_node_id(node_id)
    assert device is not None
    return editor.project.device_keys(device)


def _line(editor: Editor) -> Any:
    """The line both devices are on, with its area."""
    project = editor.project
    segment = project.device_segments()[_FIRST]
    for area in editor.plugin._get_areas():
        for line in editor.plugin._get_lines(area.id):
            if line.main_segment_id == segment:
                return area, line
    raise AssertionError("no line")


def test_a_key_counts_from_the_download_until_a_reset(editor: Editor) -> None:
    project = editor.project
    assert project.loaded_key_ids() == frozenset()
    _secure(editor, _FIRST, loaded=False)
    assert project.loaded_key_ids() == frozenset()
    _secure(editor, _FIRST)
    assert project.loaded_key_ids() == {_FIRST}
    # Commissioned in the clear again, the device keeps using its key until the next download.
    device = project.find_device_by_node_id(_FIRST)
    assert device is not None
    assert project.set_secure_commissioning(device, False)
    assert project.loaded_key_ids() == {_FIRST}
    project.record_factory_reset(device)
    assert project.loaded_key_ids() == frozenset()


def test_the_text_counts_only_the_devices_deleted() -> None:
    assert loaded_key_text([1, 2], {3}) == ""
    assert loaded_key_text([1, 2], {2, 3}) == _hint(1)
    assert loaded_key_text([1, 2, 3], {2, 3}) == _hint(2)
    assert _hint(1) != _hint(2)


@pytest.mark.parametrize(
    ("secured", "loaded", "deleted", "expected"),
    [
        ([_FIRST], True, [_FIRST], 1),
        ([_FIRST], True, [_FIRST, _SECOND], 1),
        ([_FIRST, _SECOND], True, [_FIRST, _SECOND], 2),
        ([_FIRST], True, [_SECOND], 0),
        ([_FIRST, _SECOND], False, [_FIRST, _SECOND], 0),
    ],
)
def test_devices_deleted_in_the_topology(
    editor: Editor,
    monkeypatch: pytest.MonkeyPatch,
    texts: list[str],
    secured: list[int],
    loaded: bool,
    deleted: list[int],
    expected: int,
) -> None:
    _secure(editor, *secured, loaded=loaded)
    clicks = Clicks(monkeypatch, topology)
    panel = editor.topology
    _frames(panel.render)
    panel._ask_delete_devices(
        [editor.project.find_device_by_node_id(node) for node in deleted]
    )
    _frames(panel.render)
    hints = {text for text in texts if text in (_hint(1), _hint(2))}
    assert hints == ({_hint(expected)} if expected else set())
    # The key itself is never shown.
    keys = [_keys(editor, node) for node in secured]
    assert not any(k.tool_key.hex() in text for k in keys for text in texts)
    clicks.button = S.CONTEXT_DELETE
    _frames(panel.render)
    left = {device.node_id for device in editor.project.devices}
    assert left == {_FIRST, _SECOND} - set(deleted)


def _remove_area(editor: Editor) -> tuple[str, str]:
    area, _line_of = _line(editor)
    return f"##area_ctx_{area.id}", "area"


def _remove_line(editor: Editor) -> tuple[str, str]:
    _area, line = _line(editor)
    return f"##line_ctx_{line.id}", "line"


def _remove_segment(editor: Editor) -> tuple[str, str]:
    _area, line = _line(editor)
    project = editor.project
    segment = project.add_segment(line.id, "Annex", "MT-0")
    assert segment is not None
    for node_id in (_FIRST, _SECOND):
        project.move_device_to_segment(node_id, segment)
    return f"##segment_ctx_{segment}", "segment"


_ELEMENTS = pytest.mark.parametrize(
    "element", [_remove_area, _remove_line, _remove_segment]
)


@_ELEMENTS
@pytest.mark.parametrize("by_key", [False, True], ids=["menu", "Delete key"])
def test_an_area_line_or_segment_with_a_loaded_key_asks(
    editor: Editor,
    monkeypatch: pytest.MonkeyPatch,
    texts: list[str],
    element: Callable[[Editor], tuple[str, str]],
    by_key: bool,
) -> None:
    _secure(editor, _FIRST)
    menu, kind = element(editor)
    key = _keys(editor, _FIRST).loaded_tool_key
    panel = editor.topology
    clicks = Clicks(monkeypatch, topology)

    def delete() -> None:
        if by_key:
            editor.project.select_element(kind, int(menu.rsplit("_", 1)[1]))
            _frames(panel.render, 1)
            panel._shortcut_row.on_delete()
        else:
            _frames(panel.render)
            clicks.context = menu
            _frames(panel.render)
            clicks.items.add(S.CONTEXT_DELETE)
        texts.clear()
        _frames(panel.render, 3)

    before = editor.project.history()
    delete()
    assert _hint(1) in texts and _hint(2) not in texts
    assert _popup_open()
    clicks.button = S.BTN_CANCEL
    _frames(panel.render)
    assert not _popup_open()
    assert editor.project.history() == before
    delete()
    clicks.button = S.CONTEXT_DELETE
    _frames(panel.render)
    assert not _popup_open()
    assert editor.devices() == []
    # One undo step brings the devices back, with the key.
    editor.project.undo()
    assert editor.devices() == ["A device 1", "A device 2"]
    assert _keys(editor, _FIRST).loaded_tool_key == key


@_ELEMENTS
def test_an_area_line_or_segment_without_one_is_deleted_right_away(
    editor: Editor,
    monkeypatch: pytest.MonkeyPatch,
    element: Callable[[Editor], tuple[str, str]],
) -> None:
    _secure(editor, _FIRST, _SECOND, loaded=False)
    menu, _kind = element(editor)
    panel = editor.topology
    clicks = Clicks(monkeypatch, topology)
    _frames(panel.render)
    clicks.context = menu
    _frames(panel.render)
    clicks.items.add(S.CONTEXT_DELETE)
    _frames(panel.render)
    assert not _popup_open()
    assert editor.devices() == []


def test_a_key_on_another_line_does_not_ask(editor: Editor) -> None:
    _secure(editor, _FIRST)
    area, line = _line(editor)
    other = editor.project.create_line(area.id, line.number + 1, medium_type="MT-0")
    target = editor.project.find_line(other)
    assert target is not None and target.main_segment_id is not None
    editor.project.move_device_to_segment(_FIRST, target.main_segment_id)
    panel = editor.topology
    _frames(panel.render)
    panel._delete_line(area, _line_with(editor, _SECOND))
    _frames(panel.render)
    assert not _popup_open()
    assert editor.devices() == ["A device 1"]


def _line_with(editor: Editor, node_id: int) -> Any:
    segment = editor.project.device_segments()[node_id]
    return next(
        line
        for area in editor.plugin._get_areas()
        for line in editor.plugin._get_lines(area.id)
        if line.main_segment_id == segment
    )


def test_the_question_about_a_line_closes_with_its_project(
    editor: Editor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _secure(editor, _FIRST)
    panel = editor.topology
    clicks = Clicks(monkeypatch, topology)
    _frames(panel.render)
    panel._delete_line(*_line(editor))
    _frames(panel.render)
    assert _popup_open()
    editor.open("B")
    clicks.button = S.CONTEXT_DELETE
    _frames(panel.render)
    assert not _popup_open()
    assert editor.devices() == ["B device 1", "B device 2"]


@pytest.mark.parametrize("loaded", [True, False])
def test_a_device_deleted_in_the_buildings(
    editor: Editor,
    monkeypatch: pytest.MonkeyPatch,
    texts: list[str],
    loaded: bool,
) -> None:
    _secure(editor, _FIRST, loaded=loaded)
    panel = editor.plugin._spaces_panel
    clicks = Clicks(monkeypatch, spaces)
    _frames(panel.render)
    (device,) = (d for d in panel._view.unassigned if d.id == _FIRST)
    panel._ask_delete_device(device)
    _frames(panel.render)
    assert (_hint(1) in texts) is loaded
    clicks.button = S.CONTEXT_DELETE
    _frames(panel.render)
    assert editor.devices() == ["A device 2"]


@pytest.mark.parametrize("loaded", [True, False])
def test_a_device_replaced_in_the_tools(
    editor: Editor,
    texts: list[str],
    loaded: bool,
) -> None:
    _secure(editor, _FIRST, loaded=loaded)
    panel = editor.plugin._tools_panel
    _frames(panel._render_replace_tab)
    panel._repl_template_node = _SECOND
    _frames(panel._render_replace_tab)
    assert _hint(1) not in texts  # no device to replace chosen yet
    panel._repl_target_node = _FIRST
    _frames(panel._render_replace_tab)
    assert (_hint(1) in texts) is loaded
    # The template stays: its key is no reason for the text.
    texts.clear()
    panel._repl_target_node, panel._repl_template_node = _SECOND, _FIRST
    _frames(panel._render_replace_tab)
    assert _hint(1) not in texts
