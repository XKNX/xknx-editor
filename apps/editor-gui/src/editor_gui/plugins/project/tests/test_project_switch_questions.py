"""Another project opened while a question, a file dialog or a window of the one before is open:
nothing of it reaches the new project. Both projects use the same ids for different things."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.project_switch_support import (
    _FIRST,
    _SECOND,
    Editor,
    _frames,
    _popup_open,
)
from editor_gui.plugins.project.tests.project_switch_support import editor as editor
from editor_gui.plugins.project.tests.project_switch_support import files as files
from xknxeditor.app.plugins.connection.service import DeviceCertificateRequired
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import DownloadTarget, QueueItem
from xknxeditor.proj.core.fdsk import Fdsk

_SERIAL = bytes.fromhex("00fa12345678")
_CODE = Fdsk(_SERIAL, bytes(range(16))).label


def _save_as(editor: Editor) -> None:
    editor.project.save_as(editor.folder / "copy.xknx")


# --- device certificates -----------------------------------------------------------------------


def test_a_certificate_entered_for_another_project_is_not_added(editor: Editor) -> None:
    editor.plugin._add_project_certificate()
    editor.open("B")
    editor.project.set_project_password("test")
    assert editor.plugin._add_certificate(_CODE) == S.PROJECT_CHANGED_MEANWHILE
    assert editor.project.device_certificate_list() == []


def test_a_certificate_is_added_after_save_as(editor: Editor) -> None:
    editor.project.set_project_password("test")
    editor.plugin._add_project_certificate()
    _save_as(editor)
    assert editor.plugin._add_certificate(_CODE) is None
    assert editor.project.device_certificate_list() == [(_SERIAL, "")]


def test_a_certificate_of_another_project_is_not_removed(editor: Editor) -> None:
    device = editor.project.find_device_by_node_id(_FIRST)
    editor.plugin._ask_certificate_for(device)
    editor.open("B")
    editor.project.set_project_password("test")
    editor.project.add_device_certificate(_CODE)
    assert not editor.plugin._certificate_dialog._on_remove(_SERIAL)
    assert editor.project.device_certificate_list() == [(_SERIAL, "")]
    assert editor.told == [S.PROJECT_CHANGED_MEANWHILE]


def test_a_certificate_is_removed_from_its_own_project(editor: Editor) -> None:
    editor.project.set_project_password("test")
    editor.project.add_device_certificate(_CODE)
    editor.plugin._ask_certificate_for(editor.project.find_device_by_node_id(_FIRST))
    assert editor.plugin._certificate_dialog._on_remove(_SERIAL)
    assert editor.project.device_certificate_list() == []


def _failed_download(editor: Editor) -> tuple[Any, QueueItem]:
    """A download to the first device, as it is queued."""
    device = editor.project.find_device_by_node_id(_FIRST)
    assert device is not None
    target = DownloadTarget.capture(editor.project, device)
    item = QueueItem(_FIRST, "1.1.1", "", None, download_target=target)
    item.generation = editor.project.download_generation
    return device, item


@pytest.mark.parametrize("switched", [False, True], ids=["same", "other project"])
def test_a_failed_download_asks_for_the_certificate_only_in_its_project(
    editor: Editor, switched: bool
) -> None:
    _device, item = _failed_download(editor)
    asked: list[str] = []
    operations = editor.plugin.operations
    operations.ask_certificate = lambda device, _item: asked.append(device.name)
    if switched:
        editor.open("B")
    error = DeviceCertificateRequired("1.1.1")
    assert operations._describe_program_error(item, error) is None
    assert asked == ([] if switched else ["A device 1"])


def test_a_certificate_asked_for_just_before_the_switch_opens_no_dialog(
    editor: Editor,
) -> None:
    device, item = _failed_download(editor)
    waiting: list[Callable[[], None]] = []
    editor.plugin._on_main = waiting.append
    editor.plugin._ask_certificate(device, item)
    editor.open("B")
    waiting[0]()
    _frames(editor.plugin.render_overlays)
    assert not _popup_open()


# --- dialogs -----------------------------------------------------------------------------------


def _project_certificate(editor: Editor) -> None:
    editor.plugin._add_project_certificate()


def _device_certificate(editor: Editor) -> None:
    editor.plugin._ask_certificate_for(editor.project.find_device_by_node_id(_FIRST))


def _insecure(editor: Editor) -> None:
    editor.plugin._secure_commissioning_dialog.open(
        "A device 1", ["1/1/1"], [], lambda: pytest.fail("confirmed")
    )


def _read_device(editor: Editor) -> None:
    editor.plugin._read_device_dialog.open(_FIRST, "A device 1")


_DIALOGS = pytest.mark.parametrize(
    "ask", [_project_certificate, _device_certificate, _insecure, _read_device]
)


@_DIALOGS
@pytest.mark.parametrize("drawn", [True, False], ids=["open", "not drawn yet"])
def test_a_dialog_closes_with_its_project(
    editor: Editor, ask: Callable[[Editor], None], drawn: bool
) -> None:
    overlays = editor.plugin.render_overlays
    _frames(overlays)
    ask(editor)
    if drawn:
        _frames(overlays)
        assert _popup_open()
    editor.open("B")
    _frames(overlays)
    assert not _popup_open()
    # It can be asked again in the new project.
    ask(editor)
    _frames(overlays)
    assert _popup_open()


@_DIALOGS
def test_a_dialog_stays_open_over_save_as(
    editor: Editor, ask: Callable[[Editor], None]
) -> None:
    _frames(editor.plugin.render_overlays)
    ask(editor)
    _frames(editor.plugin.render_overlays)
    _save_as(editor)
    _frames(editor.plugin.render_overlays)
    assert _popup_open()


# --- group address import ----------------------------------------------------------------------


class _Chosen:
    """A file dialog in which the user chooses ``path`` at once."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def ready(self, timeout: int = 0) -> bool:
        return True

    def result(self) -> list[str]:
        return [str(self._path)]


def _addresses_file(editor: Editor) -> Path:
    path = editor.folder / "in.csv"
    path.write_bytes("Küche;5/0/1\n".encode("cp1252"))
    return path


@pytest.mark.parametrize("switched", [False, True], ids=["same", "other project"])
def test_group_addresses_are_imported_only_into_the_project_asked_for(
    editor: Editor, monkeypatch: pytest.MonkeyPatch, switched: bool
) -> None:
    path = _addresses_file(editor)
    monkeypatch.setattr(file_dialogs, "open_file", lambda *_a, **_k: _Chosen(path))
    editor.plugin.import_group_addresses()
    if switched:
        editor.open("B")
    before = editor.addresses()
    _frames(editor.plugin.render_overlays)
    assert _popup_open()
    dialog = editor.plugin.group_address_import
    assert (editor.addresses() == before) is switched
    assert (dialog.message == S.PROJECT_CHANGED_MEANWHILE) is switched


def test_another_encoding_is_not_imported_into_another_project(editor: Editor) -> None:
    dialog = editor.plugin.group_address_import
    dialog.import_file(_addresses_file(editor))
    _frames(editor.plugin.render_overlays)
    assert dialog.code_page is not None and _popup_open()
    editor.open("B")
    before = editor.addresses()
    dialog.choose_code_page("cp1251")
    assert editor.addresses() == before
    _frames(editor.plugin.render_overlays)
    assert not _popup_open()


# --- history -----------------------------------------------------------------------------------


@pytest.mark.parametrize("switched", [False, True], ids=["same", "other project"])
def test_restore_does_not_rewind_another_project(
    editor: Editor, monkeypatch: pytest.MonkeyPatch, switched: bool
) -> None:
    panel = editor.plugin._history_panel
    _frames(panel.render)
    panel.selected = editor.project.history()[-1].id
    if switched:
        editor.open("B")
        assert panel.selected in {step.id for step in editor.project.history()}
    cursor = editor.project.cursor
    button = imgui.button

    def clicked(label: str, *args: Any) -> bool:
        button(label, *args)
        return label == S.HISTORY_REVERT

    monkeypatch.setattr(imgui, "button", clicked)
    _frames(panel.render, count=1)
    assert (editor.project.cursor == cursor) is switched


def test_the_menu_of_a_step_closes_with_its_project(
    editor: Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = editor.plugin._history_panel
    step = editor.project.history()[-1].id
    real = imgui.begin_popup_context_item
    opened: list[str] = []

    def context(name: str, *args: Any) -> bool:
        if name == f"##history_menu_{step}" and not opened:
            opened.append(name)
            imgui.open_popup(name)
        return real(name, *args)

    monkeypatch.setattr(imgui, "begin_popup_context_item", context)
    _frames(panel.render, count=3)
    assert opened and _popup_open()
    editor.open("B")
    _frames(panel.render)
    assert not _popup_open()


# --- memory preview ----------------------------------------------------------------------------


def _preview(editor: Editor) -> Any:
    window = editor.plugin._memory_preview
    window.open(editor.project.find_device_by_node_id(_SECOND))
    _frames(window.render)
    assert window._show and window._device.node_id == _SECOND
    return window


def test_the_memory_preview_closes_with_its_project(editor: Editor) -> None:
    window = _preview(editor)
    editor.open("B")
    _frames(window.render)
    assert not window._show
    # Opened before the next frame, it stays.
    editor.open("A")
    window.open(editor.project.find_device_by_node_id(_SECOND))
    _frames(window.render)
    assert window._show and window._device.node_id == _SECOND


def test_the_memory_preview_keeps_its_device_over_save_as(editor: Editor) -> None:
    window = _preview(editor)
    _save_as(editor)
    _frames(window.render)
    assert window._show and window._device.node_id == _SECOND


# --- caches ------------------------------------------------------------------------------------


def test_latest_values_go_with_the_project(editor: Editor) -> None:
    from xknxeditor.app.runtime.wiring import build_monitor

    monitor, _log = build_monitor(editor.api)
    # A write of 1 to 3/0/32.
    monitor.on_raw_cemi(bytes.fromhex("2900BCE0102F1820010081"))
    _save_as(editor)
    assert monitor.latest("3/0/32") is not None
    version = monitor.values_version
    editor.project.close()
    assert monitor.latest("3/0/32") is None
    assert monitor.values_version != version


def test_a_failed_check_names_no_devices_of_another_project(
    editor: Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.project import operations_service

    monkeypatch.setattr(operations_service, "compare_mismatch", lambda _e: object())
    monkeypatch.setattr(operations_service, "matching_devices", lambda _m, found: found)
    _device, item = _failed_download(editor)
    describe = editor.plugin.operations._describe_program_error
    named = describe(item, ValueError())
    assert named is not None and "A device 2" in named
    assert named.startswith(M.PROGRAM_COMPARE_MATCHES.split("{")[0])
    editor.open("B")
    assert describe(item, ValueError()) is None
