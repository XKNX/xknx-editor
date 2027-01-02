"""Exercise the MDT panel without a vendor project or a KNX connection."""

from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import mdt_dca
from packages.vendor.tests.mdt_symbol_resources_support import symbol_archive
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.vendor.mdt.symbols import (
    encode_symbol,
    export_symbol_image,
    import_symbol_image,
)

from .mdt_panel import frame as frame
from .mdt_panel import project as project


def choose_file(monkeypatch, path):
    dialog = SimpleNamespace(ready=lambda: True, result=lambda: [str(path)])
    monkeypatch.setattr(mdt_dca.file_dialogs, "open_file", Mock(return_value=dialog))


def test_select_import_export_and_remove_symbol(project, frame, tmp_path, monkeypatch):
    node = project.devices[0].node_id
    path = tmp_path / "input.png"
    pixels = bytes(range(256)) * 16
    path.write_bytes(export_symbol_image(pixels))
    choose_file(monkeypatch, path)
    monkeypatch.setattr(
        imgui, "selectable", lambda label, *_args, **_kw: (label == "##symbol_3", False)
    )
    texts = frame(S.MDT_IMPORT_SYMBOL)
    assert project.mdt_symbols(node)["slot_info"][3]["name"] in texts
    assert S.MDT_SYMBOL_UNAVAILABLE in texts
    assert S.MDT_SYMBOL_UNAVAILABLE not in frame()
    assert project.mdt_symbol_payload(node) == {3: encode_symbol(pixels)}
    output = tmp_path / "out.png"
    dialog = SimpleNamespace(ready=lambda: True, result=lambda: str(output))
    monkeypatch.setattr(mdt_dca.file_dialogs, "save_file", Mock(return_value=dialog))
    frame(S.MDT_EXPORT_SYMBOL)
    frame(S.PLUGIN_PARAMS_REMOVE)
    assert import_symbol_image(output.read_bytes()).grayscale == pixels
    assert not project.mdt_symbols(node)["symbols"]
    assert project.undo()
    assert project.mdt_symbol_payload(node) == {3: encode_symbol(pixels)}


def test_library_preserves_overrides_and_import_rejects_conflict(
    project, frame, tmp_path, monkeypatch
):
    node = project.devices[0].node_id
    project.set_mdt_symbol(node, 0, "ff" * 4096)
    monkeypatch.setattr(mdt_dca, "collapsing_header", lambda *_: True)
    path = tmp_path / "resources.zip"
    path.write_bytes(symbol_archive(application=project.devices[0].app.id))
    choose_file(monkeypatch, path)
    assert S.MDT_LIBRARY_MISSING in frame(M.MDT_ADD_DEFAULT_LIBRARY)
    assert S.MDT_LIBRARY_MISSING not in frame()
    white = encode_symbol(b"\xff" * 4096)
    black = encode_symbol(bytes(4096))
    assert project.mdt_symbol_payload(node) == {0: white}
    frame(S.MDT_RESTORE_SYMBOL)
    assert project.mdt_symbol_payload(node) == {0: black}
    frame(M.MDT_LOAD_DEFAULTS)
    assert not project.mdt_symbols(node)["symbols"]

    library = tmp_path / "symbols.zip"
    dialog = SimpleNamespace(ready=lambda: True, result=lambda: str(library))
    monkeypatch.setattr(mdt_dca.file_dialogs, "save_file", Mock(return_value=dialog))
    frame(S.MDT_EXPORT_LIBRARY)
    frame()
    choose_file(monkeypatch, library)
    frame(M.MDT_IMPORT_LIBRARY)
    project.set_mdt_symbol(node, 2, "ff" * 4096)
    assert S.MDT_IMPORT_STALE in frame()
    assert project.mdt_symbol_payload(node) == {2: white}

    monkeypatch.setattr(
        mdt_dca,
        "checkbox",
        lambda label, value: (
            (True, True) if label == S.MDT_INVERT_LIBRARY else (False, value)
        ),
    )
    frame(M.MDT_IMPORT_LIBRARY)
    assert S.MDT_IMPORT_STALE not in frame()
    assert project.mdt_symbol_payload(node) == {
        i: black if i % 2 else white for i in range(20)
    }
    assert project.undo()
    assert project.mdt_symbol_payload(node) == {2: white}


def test_stroke_commits_on_release_and_undo_removes_it(project, frame, monkeypatch):
    node = project.devices[0].node_id
    monkeypatch.setattr(imgui, "is_item_active", lambda: True)
    monkeypatch.setattr(imgui, "is_mouse_down", lambda _: True)
    monkeypatch.setattr(imgui, "get_mouse_pos", lambda: imgui.get_item_rect_min())
    frame()
    assert not project.mdt_symbols(node)["symbols"]
    monkeypatch.setattr(imgui, "is_mouse_down", lambda _: False)
    frame()
    assert project.mdt_symbol_payload(node) == {
        0: encode_symbol(b"\x00" + b"\xff" * 4095)
    }
    assert project.undo()
    assert not project.mdt_symbols(node)["symbols"]


def test_read_back_prompt_and_result(project, frame, monkeypatch):
    device = project.devices[0]
    queue = Mock(return_value=SimpleNamespace(ended=Future()))
    panel = mdt_dca.MdtDcaPanel(queue, connected=lambda: True)
    monkeypatch.setattr(mdt_dca, "dialog_buttons", lambda *_: 1)
    prompt = S.MDT_READ_SYMBOLS_CONFIRM.format(address=device.individual_address)
    assert prompt in frame(window=panel)
    assert prompt not in frame(window=panel)
    queue.assert_not_called()
    monkeypatch.setattr(mdt_dca, "dialog_buttons", lambda *_: 0)
    frame(S.MDT_READ_SYMBOLS_BUTTON, window=panel)
    queue.assert_called_once_with(device.node_id, "read_mdt_symbols")
    queue.return_value.ended.set_result(
        SimpleNamespace(message="Read timed out", result=None)
    )
    assert "Read timed out" in frame(window=panel)
    assert not project.mdt_symbols(device.node_id)["symbols"]


@pytest.mark.parametrize("synchronize", [False, True])
def test_transfer_and_comparison_after_edit(project, frame, monkeypatch, synchronize):
    node = project.devices[0].node_id
    project.import_mdt_default_library(
        node, symbol_archive(application=project.devices[0].app.id)
    )
    project.set_mdt_symbol(node, 0, "ff" * 4096)
    queue = Mock(return_value=SimpleNamespace(ended=Future()))
    panel = mdt_dca.MdtDcaPanel(queue)
    monkeypatch.setattr(mdt_dca, "wrapped_checkbox", lambda *_: (True, False))
    monkeypatch.setattr(mdt_dca, "dialog_buttons", lambda *_: 0)
    frame(
        M.MDT_SYNCHRONIZE_SYMBOLS if synchronize else M.MDT_PROGRAM_SYMBOLS,
        window=panel,
    )
    queue.assert_called_once_with(
        node,
        "mdt_symbols",
        writes=not synchronize,
        symbols=project.mdt_symbol_payload(node, include_defaults=synchronize),
        include_defaults=synchronize,
        synchronize=synchronize,
    )
    queue.return_value.ended.set_result(SimpleNamespace(message="", result={0: False}))
    name = project.mdt_symbols(node)["slot_info"][0]["name"]
    assert f"{name}: {S.MDT_SYMBOL_DIFFERS}" in frame(window=panel)
    project.set_mdt_symbol(node, 0, "00" * 4096)
    assert f"{name}: {S.MDT_SYMBOL_DIFFERS}" not in frame(window=panel)


def test_layout_edits_only_selected_page_on_save(project, frame, monkeypatch):
    node = project.devices[0].node_id
    pages = [
        dict(number=2, name="Room", orientation="H", tiles=(), status=False),
        dict(number=-1, name="", orientation="H", tiles=(), status=True),
    ]
    view = dict(
        height=1440,
        pages=pages,
        functions=[dict(number=7, name="Light")],
        status_functions=[dict(number=9, name="Night")],
    )
    monkeypatch.setattr(
        project, "mdt_dca_profile", lambda _: SimpleNamespace(kind="layout")
    )
    monkeypatch.setattr(project, "mdt_layout", lambda _: view)
    save = Mock(side_effect=[ValueError("Invalid tile"), None, None])
    monkeypatch.setattr(project, "set_mdt_layout", save)
    monkeypatch.setattr(
        mdt_dca,
        "combo",
        lambda label, index, choices: (
            (True, 1) if label == M.PANEL_FUNCTION else (False, index)
        ),
    )
    monkeypatch.setattr(imgui, "input_text", lambda *_: (True, "Hall"))
    frame(S.BTN_ADD)
    save.assert_not_called()
    assert pages[0]["tiles"] == () and pages[0]["name"] == "Room"
    assert "Invalid tile" in frame(S.BTN_SAVE)
    tile = dict(x=19, y=29, kind=2, function=7, transparency=255, color=0)
    save.assert_called_once_with(node, 2, "Hall", "H", [tile])
    frame(S.PLUGIN_PARAMS_REMOVE)
    assert "Invalid tile" not in frame(S.BTN_SAVE)
    save.assert_called_with(node, 2, "Hall", "H", [])
    monkeypatch.setattr(
        imgui,
        "slider_int",
        lambda label, value, *_: (
            (True, 2) if label == S.MDT_LAYOUT_FIELDS["page"] else (False, value)
        ),
    )
    assert S.MDT_STATUS_NIGHT in frame(S.BTN_ADD)
    frame(S.BTN_SAVE)
    save.assert_called_with(node, -1, "", "H", [dict(tile, function=9)])


def test_visucontrol_files_and_lost_links(project, frame, tmp_path, monkeypatch):
    device = project.devices[0]
    monkeypatch.setattr(
        project, "mdt_dca_profile", lambda _: SimpleNamespace(kind="visucontrol")
    )
    load = Mock()
    save = Mock(side_effect=[ValueError("No configuration"), b"new configuration"])
    monkeypatch.setattr(project, "import_mdt_visucontrol", load)
    monkeypatch.setattr(project, "export_mdt_visucontrol", save)
    assert "No configuration" in frame(S.PLUGIN_NATIVE_EXPORT)
    path = tmp_path / "panel.etsvcp"
    path.write_bytes(b"old configuration")
    choose_file(monkeypatch, path)
    frame(S.PLUGIN_NATIVE_IMPORT)
    device.last_lost_links = [{"address": "1/2/3"}]
    texts = frame()
    load.assert_called_once_with(device.node_id, b"old configuration")
    assert "1/2/3" in texts and "No configuration" not in texts
    dialog = SimpleNamespace(ready=lambda: True, result=lambda: str(path))
    monkeypatch.setattr(mdt_dca.file_dialogs, "save_file", Mock(return_value=dialog))
    frame(S.PLUGIN_NATIVE_EXPORT)
    frame()
    assert path.read_bytes() == b"new configuration"


def test_visucontrol_import_after_a_change_is_refused(
    project, frame, tmp_path, monkeypatch
):
    node = project.devices[0].node_id
    monkeypatch.setattr(
        project, "mdt_dca_profile", lambda _: SimpleNamespace(kind="visucontrol")
    )
    load = Mock()
    monkeypatch.setattr(project, "import_mdt_visucontrol", load)
    path = tmp_path / "panel.etsvcp"
    path.write_bytes(b"configuration")
    choose_file(monkeypatch, path)
    frame(S.PLUGIN_NATIVE_IMPORT)
    # Changed while the file dialog is open, for example over MCP.
    project.set_device_description(node, "", "Changed")
    assert S.MDT_IMPORT_STALE in frame()
    load.assert_not_called()
    # Imported again, it knows the change.
    frame(S.PLUGIN_NATIVE_IMPORT)
    assert S.MDT_IMPORT_STALE not in frame()
    load.assert_called_once_with(node, b"configuration")


def test_symbol_import_after_a_change_is_refused(project, frame, tmp_path, monkeypatch):
    node = project.devices[0].node_id
    path = tmp_path / "input.png"
    pixels = bytes(range(256)) * 16
    path.write_bytes(export_symbol_image(pixels))
    choose_file(monkeypatch, path)
    frame(S.MDT_IMPORT_SYMBOL)
    project.set_mdt_symbol(node, 0, "ff" * 4096)
    assert S.MDT_IMPORT_STALE in frame()
    assert project.mdt_symbol_payload(node) == {0: encode_symbol(b"\xff" * 4096)}
    frame(S.MDT_IMPORT_SYMBOL)
    assert S.MDT_IMPORT_STALE not in frame()
    assert project.mdt_symbol_payload(node) == {0: encode_symbol(pixels)}


@pytest.mark.parametrize("project", [b"M-0083_A-008A-11"], indirect=True)
def test_read_back_displays_protected_symbol_until_undo(project, frame, monkeypatch):
    node = project.devices[0].node_id
    target = project.prepare_mdt_symbol_read(node)
    operation = SimpleNamespace(ended=Future())
    queue = Mock(return_value=operation)
    panel = mdt_dca.MdtDcaPanel(queue, connected=lambda: True)
    monkeypatch.setattr(mdt_dca, "dialog_buttons", lambda *_: 0)
    assert S.MDT_SYMBOL_UNAVAILABLE in frame(window=panel)
    queue.assert_called_once_with(node, "read_mdt_symbols")
    project.apply_mdt_symbol_read(
        target, dict.fromkeys(range(36), encode_symbol(bytes(4096)))
    )
    operation.ended.set_result(SimpleNamespace(message="", result=36))
    texts = frame(window=panel)
    assert S.MDT_SYMBOL_PROTECTED in texts
    assert S.MDT_SYMBOL_UNAVAILABLE not in texts
    assert S.MDT_LIBRARY_MISSING not in texts
    assert project.undo()
    assert S.MDT_SYMBOL_UNAVAILABLE in frame(window=panel)
    queue.assert_called_once()
