"""Another project opened in the same window: what was copied and what is selected belong to the
project they come from. Database ids start again in every project, so an id kept over the switch
would mean another device or group address. Both projects here use the same ids for different
things."""

from __future__ import annotations

import shutil
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.base import Logger
from editor_gui.plugins.bus_diagram.flow import Scope
from editor_gui.plugins.bus_diagram.plugin import BusDiagramPlugin
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.application_update import ApplicationChangeLoss
from editor_gui.plugins.project.button_runner import ButtonRun
from editor_gui.plugins.project.messages import S as M
from editor_gui.plugins.project.paste import PasteTarget
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import (
    add_dialog,
    config_dialog,
    configure,
    group_addresses,
    group_value,
    paste_special,
    project_info,
    topology,
)
from editor_gui.plugins.project.ui.mdt_dca import _LayoutState  # pyright: ignore[reportPrivateUsage]
from editor_gui.plugins.project.ui.paste_special import ShortcutRow
from editor_gui.plugins.project.ui.tree_drag import Dragged
from editor_gui.runtime import RuntimeHooks, build_runtime
from editor_gui.widgets.strings import S as WIDGETS_S
from xknxeditor.prod import MasterData
from xknxeditor.prod.parser_v2.ui import UiButton
from xknxeditor.prod.script import AbortToken

from ._clicks import Clicks
from .test_device_config_copy_paste import _APP_ID, _add, _com_object, _fixture
from .test_tree_keys_and_links import _focus_tree

_OBJECT = "_M-200_MI-1_O-2-0_R-1"
_PARAMETER = f"{_APP_ID}_MD-1_M-100_MI-1_P-149_R-142"
# The devices and group addresses of both projects.
_FIRST, _SECOND = 1, 2


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Projects A and B: two devices each and the group addresses 1/1/0 and 1/1/1; the first
    device's object sends on the second group address. Only the names differ."""
    folder = tmp_path_factory.mktemp("projects")
    catalog = CatalogService(folder / "c.xknxcatalog")
    catalog.import_knxprod(_fixture())
    project = ProjectService(catalog)
    project.set_logger(Logger(LogService(), "project"))
    for letter in "AB":
        project.new(folder / f"{letter}.xknx")
        devices = [_add(project, catalog, f"{letter} device {n}") for n in (1, 2)]
        addresses = [
            project.create_group_address_value(0x0900 + n, f"{letter} address {n}")
            for n in (1, 2)
        ]
        assert devices == addresses == [_FIRST, _SECOND]
        com_object = _com_object(project, _FIRST, _OBJECT).db_id
        assert com_object is not None
        project.link_com_object_to_ga(com_object, _SECOND, is_sending=True)
    project.close()
    return folder


class Editor:
    """The project plugin with project A open; as in the app, it stays the same one when another
    project is opened."""

    def __init__(self, files: Path, folder: Path) -> None:
        for name in ("A.xknx", "B.xknx", "c.xknxcatalog"):
            shutil.copy(files / name, folder / name)
        self.folder = folder
        self.told: list[str] = []
        runtime = build_runtime(
            folder / "c.xknxcatalog",
            RuntimeHooks(warn=self.told.append),
            master=MasterData(None),
        )
        self.api = runtime.api
        self.project = runtime.project
        self.plugin: Any = ProjectPlugin(self.api)
        self.open("A")

    def open(self, letter: str) -> None:
        self.project.open(self.folder / f"{letter}.xknx")

    @property
    def topology(self) -> Any:
        return self.plugin._topology_panel

    @property
    def group_addresses(self) -> Any:
        return self.plugin._group_addresses_panel

    @property
    def configure(self) -> Any:
        panel = self.plugin._configure_panel
        # Pictures need a graphics context.
        panel._get_icon = panel._get_picture = None
        return panel

    @property
    def table(self) -> Any:
        return self.plugin._configure_panel._group_objects_table

    def links(self, node_id: int) -> list[int]:
        com_object = _com_object(self.project, node_id, _OBJECT).db_id
        assert com_object is not None
        return [
            link.group_address_id
            for link in self.project.get_links_for_com_object(com_object)
        ]

    def devices(self) -> list[str]:
        return [device.name for device in self.project.devices]

    def addresses(self) -> list[tuple[str, str]]:
        return [(ga.address, ga.name) for ga in self.project.group_addresses]

    def segment(self) -> PasteTarget:
        return PasteTarget("segment", self.project.device_segments()[_SECOND])

    def render_table(self) -> None:
        device = self.project.find_device_by_node_id(_SECOND)
        assert device is not None
        self.table.render(
            device,
            [_com_object(self.project, _SECOND, _OBJECT)],
            self.plugin._links_for_com_object,
            list,
        )


@pytest.fixture
def editor(files: Path, tmp_path: Path) -> Iterator[Editor]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    paste_special._Clipboard.copied = None  # pyright: ignore[reportPrivateUsage]
    made = Editor(files, tmp_path)
    yield made
    made.project.close()
    paste_special._Clipboard.copied = None  # pyright: ignore[reportPrivateUsage]
    imgui.destroy_context(context)


def _frames(
    render: Callable[[], object], count: int = 2, keys: tuple[imgui.Key, ...] = ()
) -> None:
    """Frames of a window rendering ``render``. With ``keys`` it has the keyboard and they are
    down in the last frame (a shortcut takes its keys from the frame after the first one)."""
    io = imgui.get_io()
    for index in range(count):
        for key in keys if index == count - 1 else ():
            io.add_key_event(key, True)
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(900, 700))
        if keys:
            imgui.set_next_window_focus()
        imgui.begin("Panel")
        render()
        imgui.end()
        imgui.end_frame()
    for key in keys:
        io.add_key_event(key, False)


_PASTE = (imgui.Key.reserved_for_mod_ctrl, imgui.Key.v)


def _popup_open() -> bool:
    return bool(imgui.get_current_context().open_popup_stack)


# --- what goes on in the same session ----------------------------------------------------------


def _same_project(editor: Editor) -> None:
    pass


def _saved_as(editor: Editor) -> None:
    editor.project.save_as(editor.folder / "copy.xknx")


def _undone(editor: Editor) -> None:
    editor.project.set_device_name(_SECOND, "A device 2", "Renamed")
    editor.project.undo()


_SAME_SESSION = pytest.mark.parametrize(
    "between", [_same_project, _saved_as, _undone], ids=["now", "save as", "undo"]
)


def _reopened(editor: Editor) -> None:
    # The file may have been changed meanwhile, by a restored backup or another editor.
    editor.open("A")


def _other_project(editor: Editor) -> None:
    editor.open("B")


_NEW_SESSION = pytest.mark.parametrize(
    "switch", [_other_project, _reopened], ids=["other project", "opened again"]
)


# --- the trees' clipboard ----------------------------------------------------------------------


def _copy(editor: Editor, copied: Dragged, *, cut: bool = False) -> None:
    editor.topology._paste_dialog._take(copied, cut=cut)


@_NEW_SESSION
@pytest.mark.parametrize("copied", [_FIRST, 99], ids=["id used", "id not used"])
def test_an_element_copied_in_another_project_is_not_pasted(
    editor: Editor, switch: Callable[[Editor], None], copied: int
) -> None:
    _copy(editor, Dragged("device", (copied,)))
    switch(editor)
    before = editor.devices()
    target = editor.segment()
    editor.topology._paste_dialog.paste(lambda _c: target)
    assert editor.devices() == before
    assert editor.told == [S.PASTE_OTHER_PROJECT]


def test_an_element_cut_in_another_project_is_not_moved(editor: Editor) -> None:
    _copy(editor, Dragged("group_address", (_FIRST,)), cut=True)
    editor.open("B")
    main = editor.project.create_group_range(None, "Main", 5)
    middle = editor.project.create_group_range(main, "Middle", 1)
    target = PasteTarget("group_range", middle)
    row = ShortcutRow(None, lambda _c: target)
    dialog = editor.group_addresses._paste_dialog
    _frames(lambda: dialog.handle_shortcuts(row), keys=_PASTE)
    assert editor.addresses() == [("1/1/1", "B address 1"), ("1/1/2", "B address 2")]
    assert editor.told == [S.PASTE_OTHER_PROJECT]


@_SAME_SESSION
def test_an_element_is_pasted_in_its_own_project(
    editor: Editor, between: Callable[[Editor], None]
) -> None:
    _copy(editor, Dragged("device", (_FIRST,)))
    between(editor)
    target = editor.segment()
    editor.topology._paste_dialog.paste(lambda _c: target)
    assert sorted(editor.devices()) == ["A device 1", "A device 1", "A device 2"]
    assert editor.told == []


def test_what_is_copied_after_the_switch_is_pasted(editor: Editor) -> None:
    _copy(editor, Dragged("device", (_SECOND,)))
    editor.open("B")
    _copy(editor, Dragged("device", (_FIRST,)))
    target = editor.segment()
    editor.topology._paste_dialog.paste(lambda _c: target)
    assert sorted(editor.devices()) == ["B device 1", "B device 1", "B device 2"]


def test_the_menu_tells_why_nothing_is_pasted(
    editor: Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    items: list[tuple[str, bool]] = []
    tooltips: list[str] = []
    monkeypatch.setattr(
        imgui,
        "menu_item",
        lambda label, _key, _on, enabled=True: (
            items.append((label, enabled)) or (False, False)
        ),
    )
    monkeypatch.setattr(imgui, "is_item_hovered", lambda *_: True)
    monkeypatch.setattr(imgui, "set_tooltip", tooltips.append)
    target = editor.segment()
    dialog = editor.topology._paste_dialog

    def menu() -> None:
        dialog.render_paste_items(lambda _c: target)

    _copy(editor, Dragged("device", (_FIRST,)))
    _frames(menu, 1)
    assert items == [(S.CONTEXT_PASTE, True), (S.CONTEXT_PASTE_SPECIAL, True)]
    assert tooltips == []
    editor.open("B")
    items.clear()
    _frames(menu, 1)
    assert items == [(S.CONTEXT_PASTE, False), (S.CONTEXT_PASTE_SPECIAL, False)]
    assert tooltips == [S.PASTE_OTHER_PROJECT] * 2


# --- the device configuration ------------------------------------------------------------------


@_NEW_SESSION
def test_a_configuration_of_another_project_brings_no_links(
    editor: Editor, switch: Callable[[Editor], None]
) -> None:
    source = editor.project.find_device_by_node_id(_FIRST)
    assert source is not None
    editor.project.edit_params(source, [(_PARAMETER, "5")])
    editor.plugin._on_copy_config(_FIRST)
    switch(editor)
    assert editor.plugin._can_paste_config(_SECOND)
    editor.plugin._on_paste_config(_SECOND, True, True)
    assert editor.links(_SECOND) == []
    target = editor.project.find_device_by_node_id(_SECOND)
    assert target is not None
    assert target.get_param_value(_PARAMETER) == "5"


@_SAME_SESSION
def test_a_configuration_brings_its_links_in_its_own_project(
    editor: Editor, between: Callable[[Editor], None]
) -> None:
    editor.plugin._on_copy_config(_FIRST)
    between(editor)
    assert editor.plugin._why_no_pasted_links() == ""
    editor.plugin._on_paste_config(_SECOND, True, True)
    assert editor.links(_SECOND) == [_SECOND]


@pytest.mark.parametrize("other", [False, True], ids=["same project", "other project"])
def test_the_configuration_dialog_offers_the_links_in_their_project_only(
    editor: Editor, monkeypatch: pytest.MonkeyPatch, other: bool
) -> None:
    editor.plugin._on_copy_config(_FIRST)
    if other:
        editor.open("B")
    pasted: list[tuple[int, bool, bool, bool]] = []
    texts: list[str] = []
    real_text = imgui.text_wrapped
    monkeypatch.setattr(
        imgui, "text_wrapped", lambda text: (texts.append(text), real_text(text))
    )
    dialog = config_dialog.DeviceConfigDialog(
        "test",
        lambda *asked: pasted.append(asked),
        lambda *_: None,
        why_no_links=editor.plugin._why_no_pasted_links,
    )
    clicks = Clicks(monkeypatch, config_dialog)
    dialog.open(_SECOND, "Target", "paste")
    _frames(dialog.render)
    assert (S.CONFIG_NO_LINKS_OTHER_PROJECT in texts) is other
    clicks.button = S.CONFIG_PASTE_BTN
    _frames(dialog.render, 1)
    assert pasted == [(_SECOND, True, not other, True)]


# --- the group objects table -------------------------------------------------------------------


def _copy_object(editor: Editor) -> None:
    """Copy the first device's object, and check the second device's in the table."""
    com_object = _com_object(editor.project, _FIRST, _OBJECT)
    table = editor.table
    table._copy([table._capture(com_object, editor.plugin._links_for_com_object)])


def _check_object(editor: Editor) -> None:
    _frames(editor.render_table, 1)
    editor.table._selected = {_com_object(editor.project, _SECOND, _OBJECT).id}


@_NEW_SESSION
def test_links_copied_in_another_project_are_not_pasted(
    editor: Editor, monkeypatch: pytest.MonkeyPatch, switch: Callable[[Editor], None]
) -> None:
    _copy_object(editor)
    switch(editor)
    _check_object(editor)
    clicks = Clicks(monkeypatch)
    clicks.items.add(WIDGETS_S.GROUP_OBJECTS_PASTE_LINKS.format(count=1))
    _frames(editor.render_table)
    # Not even one object can be pasted: the button is there for none.
    assert clicks.items
    _frames(editor.render_table, keys=_PASTE)
    assert editor.links(_SECOND) == []
    assert editor.told == [WIDGETS_S.GROUP_OBJECTS_PASTE_OTHER_PROJECT]


@_SAME_SESSION
def test_links_are_pasted_in_their_own_project(
    editor: Editor, between: Callable[[Editor], None]
) -> None:
    _copy_object(editor)
    between(editor)
    _check_object(editor)
    _frames(editor.render_table, keys=_PASTE)
    assert editor.links(_SECOND) == [_SECOND]
    assert editor.told == []


def test_the_link_window_closes_with_its_project(editor: Editor) -> None:
    table = editor.table
    _frames(editor.render_table, 1)
    table._add_device = editor.project.find_device_by_node_id(_SECOND)
    table._add_co = _com_object(editor.project, _SECOND, _OBJECT)
    table._add_open = True
    editor.project.save_as(editor.folder / "copy.xknx")
    _frames(editor.render_table, 1)
    assert table._add_open
    editor.open("B")
    _frames(editor.render_table, 1)
    assert not table._add_open


# --- the selection -----------------------------------------------------------------------------


def _select_address(editor: Editor) -> Any:
    """Select the second group address with its folders open."""
    panel = editor.group_addresses
    editor.project.set_comment("group_address", _SECOND, "A comment")
    editor.project.request_group_address(_SECOND)
    _frames(panel.render)
    assert panel._selection.lead == _SECOND
    assert panel._selected_ga_text == "1/1/2  A address 2"
    assert panel._selected_ga_comment == "A comment"
    return panel


@_NEW_SESSION
def test_no_group_address_is_selected_in_another_project(
    editor: Editor, monkeypatch: pytest.MonkeyPatch, switch: Callable[[Editor], None]
) -> None:
    panel = _select_address(editor)
    _focus_tree(monkeypatch, group_addresses)
    switch(editor)
    before = editor.addresses()
    _frames(panel.render, keys=(imgui.Key.delete,))
    assert panel._selection.lead is None
    assert panel._selected_ga_text == panel._selected_ga_comment == ""
    assert panel._shortcut_row is None
    assert editor.addresses() == before


def test_the_delete_key_deletes_the_selected_group_address(
    editor: Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = _select_address(editor)
    _focus_tree(monkeypatch, group_addresses)
    _frames(panel.render, keys=(imgui.Key.delete,))
    assert editor.addresses() == [("1/1/1", "A address 1")]


def test_the_group_address_stays_selected_after_save_as(editor: Editor) -> None:
    panel = _select_address(editor)
    editor.project.save_as(editor.folder / "copy.xknx")
    _frames(panel.render)
    assert panel._selection.lead == _SECOND


def test_no_group_is_selected_in_another_project(editor: Editor) -> None:
    panel = editor.group_addresses
    _frames(panel.render, 1)
    panel._selected_range_id = 1
    editor.open("B")
    _frames(panel.render, 1)
    assert panel._selected_range_id is None


def test_a_group_address_requested_after_the_switch_is_selected(
    editor: Editor,
) -> None:
    panel = _select_address(editor)
    editor.open("B")
    editor.project.request_group_address(_FIRST)
    _frames(panel.render)
    assert panel._selection.lead == _FIRST
    assert panel._selected_ga_text == "1/1/1  B address 1"


@pytest.mark.parametrize("kind", ["_selected_function", "_selected_trade"])
def test_nothing_is_selected_in_the_buildings_of_another_project(
    editor: Editor, kind: str
) -> None:
    panel = editor.plugin._spaces_panel
    _frames(panel.render, 1)
    project = editor.project
    room = project.create_space(project.get_space_tree()[0].id, "Room", "Kitchen")
    assert room is not None
    function = project.create_function(room, "FT-1", "Light")
    assert function is not None
    selected = {
        "_selected_function": function,
        "_selected_trade": project.create_trade(None, "Lighting"),
    }[kind]
    link = project.add_function_group_address(function, _FIRST)
    setattr(panel, kind, selected)
    panel._selected_link = link
    project.save_as(editor.folder / "copy.xknx")
    _frames(panel.render, 1)
    assert (getattr(panel, kind), panel._selected_link) == (selected, link)
    editor.open("B")
    _frames(panel.render, 1)
    assert getattr(panel, kind) is None
    assert panel._selected_link is None


# --- the selected device, space or element ------------------------------------------------------


def _selected(editor: Editor) -> tuple[object, ...]:
    project = editor.project
    device = project.selected_device
    return (
        device.node_id if device is not None else None,
        project.selected_node_ids,
        project.selected_space_id,
        project.selected_element,
        project.comment_target,
    )


def _select_devices(editor: Editor) -> None:
    editor.project.set_multi_selection(_SECOND, [_FIRST, _SECOND])


def _select_space(editor: Editor) -> None:
    _select_devices(editor)
    editor.project.selected_space_id = editor.project.get_space_tree()[0].id


def _select_element(editor: Editor) -> None:
    _select_devices(editor)
    editor.project.select_element("group_address", _SECOND)


@pytest.mark.parametrize(
    "select",
    [_select_devices, _select_space, _select_element],
    ids=["devices", "space", "group address"],
)
def test_the_selection_stays_after_save_as(
    editor: Editor, select: Callable[[Editor], None]
) -> None:
    select(editor)
    before = _selected(editor)
    editor.project.save_as(editor.folder / "copy.xknx")
    assert _selected(editor) == before
    _frames(editor.configure.render)
    assert _selected(editor) == before


@_NEW_SESSION
def test_no_device_is_selected_in_another_project(
    editor: Editor, switch: Callable[[Editor], None]
) -> None:
    _select_devices(editor)
    switch(editor)
    assert _selected(editor) == (None, set(), None, None, None)


def _backup(editor: Editor) -> Path:
    path = editor.folder / "backup.xknx"
    editor.project.copy_to(path)
    return path


def _select_device(editor: Editor, node_id: int) -> None:
    device = editor.project.find_device_by_node_id(node_id)
    assert device is not None
    editor.project.selected_device = device


_ONLY_SECOND = (_SECOND, {_SECOND}, None, None, ("device", _SECOND))
_NOTHING = (None, set[int](), None, None, None)


def test_the_device_stays_selected_after_restoring_a_backup(editor: Editor) -> None:
    backup = _backup(editor)
    editor.project.set_device_name(_SECOND, "A device 2", "Renamed")
    _select_device(editor, _SECOND)
    editor.project.replace_with(backup, None)
    assert _selected(editor) == _ONLY_SECOND
    _frames(editor.configure.render)
    assert _selected(editor) == _ONLY_SECOND
    assert "A device 2" in editor.devices()


def test_nothing_is_selected_after_a_restore_without_a_selection(
    editor: Editor,
) -> None:
    backup = _backup(editor)
    editor.project.replace_with(backup, None)
    assert _selected(editor) == _NOTHING


def test_a_device_with_another_address_in_the_backup_is_not_selected(
    editor: Editor,
) -> None:
    backup = _backup(editor)
    editor.project.set_device_individual_address(_SECOND, "1.1.2", "1.1.9")
    _select_device(editor, _SECOND)
    editor.project.replace_with(backup, None)
    assert _selected(editor) == _NOTHING


def test_a_device_the_backup_lacks_is_not_selected(editor: Editor) -> None:
    backup = _backup(editor)
    _select_device(editor, _add(editor.project, editor.api.catalog, "Later"))
    editor.project.replace_with(backup, None)
    assert _selected(editor) == _NOTHING


def test_another_product_with_the_id_in_the_backup_is_not_selected(
    editor: Editor,
) -> None:
    """An id is given again once the device that had it is undone."""
    project, catalog = editor.project, editor.api.catalog
    former = _add(project, catalog, "Former")
    backup = _backup(editor)
    project.undo()
    [product] = catalog.get_products()
    app = catalog.get_application(_APP_ID)
    assert app is not None
    other = project.add_device(
        f"{product.product_ref_id}-other", product.hardware2program_ref_id, "Other", app
    )
    assert other == former
    _select_device(editor, other)
    address = project.selected_device and project.selected_device.individual_address
    project.replace_with(backup, None)
    restored = project.find_device_by_node_id(former)
    assert restored is not None
    assert (restored.name, restored.individual_address) == ("Former", address)
    assert _selected(editor) == _NOTHING


def test_the_device_stays_selected_when_a_backup_cannot_be_restored(
    editor: Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    backup = _backup(editor)
    _select_device(editor, _SECOND)

    def full(*_args: object) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr(editor.project, "_copy_atomic", full)
    with pytest.raises(OSError, match="No space left on device"):
        editor.project.replace_with(backup, None)
    assert _selected(editor) == _ONLY_SECOND


# --- open dialogs ------------------------------------------------------------------------------


def test_the_question_whether_to_delete_a_device_closes(
    editor: Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = editor.topology
    clicks = Clicks(monkeypatch, topology)
    _frames(panel.render)
    panel._ask_delete_devices([editor.project.find_device_by_node_id(_FIRST)])
    _frames(panel.render)
    assert _popup_open()
    editor.open("B")
    clicks.button = S.CONTEXT_DELETE
    _frames(panel.render)
    assert not _popup_open()
    assert editor.devices() == ["B device 1", "B device 2"]


def test_the_question_whether_to_delete_a_group_closes(
    editor: Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = editor.group_addresses
    clicks = Clicks(monkeypatch, group_addresses)
    _frames(panel.render)
    panel._ask_delete_range(1)
    _frames(panel.render)
    assert _popup_open()
    editor.open("B")
    clicks.button = S.CONTEXT_DELETE
    _frames(panel.render)
    assert not _popup_open()
    assert len(editor.addresses()) == 2


@pytest.mark.parametrize("shown", [False, True], ids=["about to open", "open"])
def test_paste_special_closes(
    editor: Editor, monkeypatch: pytest.MonkeyPatch, shown: bool
) -> None:
    panel = editor.topology
    clicks = Clicks(monkeypatch, paste_special, config_dialog, add_dialog)
    _frames(panel.render)
    panel._paste_dialog.open("device", [_FIRST], editor.segment())
    if shown:
        _frames(panel.render)
        assert _popup_open()
    editor.open("B")
    clicks.button = S.BTN_OK
    _frames(panel.render)
    assert not _popup_open()
    assert editor.devices() == ["B device 1", "B device 2"]


def test_the_question_whether_to_program_closes(editor: Editor) -> None:
    panel = editor.configure
    _frames(panel.render)
    panel._confirm_program_open = True
    _frames(panel.render)
    assert _popup_open()
    editor.open("B")
    _frames(panel.render)
    assert not _popup_open()


@pytest.mark.parametrize("shown", [False, True], ids=["about to open", "open"])
def test_the_question_whether_to_change_the_application_closes(
    editor: Editor, monkeypatch: pytest.MonkeyPatch, shown: bool
) -> None:
    panel = editor.configure
    program = SimpleNamespace(id="P", application_name="Other", application_version=1)
    changed: list[Any] = []
    # Not loaded in the background.
    panel._application_ready = None
    panel._get_change_targets = lambda _device: [program]
    panel._on_change_application = lambda *change: changed.append(change)
    panel._get_change_loss = lambda _device: ApplicationChangeLoss(links=1)
    clicks = Clicks(monkeypatch, configure)
    _frames(panel.render_device)
    panel._request_application_change(
        editor.project.find_device_by_node_id(_FIRST), program
    )
    if shown:
        _frames(panel.render_device)
        assert _popup_open()
    editor.open("B")
    clicks.button = S.CHANGE_APPLICATION
    _frames(panel.render_device)
    assert not _popup_open()
    assert changed == []


def test_what_is_noted_for_a_device_ends_with_its_project(editor: Editor) -> None:
    panel = editor.configure
    _frames(panel.render, 1)
    panel._edit_plugin_params_override.add(_FIRST)
    # Another window of the panel shown for the first time changes nothing.
    _frames(panel.render_manufacturer, 1)
    assert panel._edit_plugin_params_override == {_FIRST}
    editor.open("B")
    _frames(panel.render, 1)
    assert panel._edit_plugin_params_override == set()


def _click(render: Callable[[], object], x: float, y: float) -> None:
    io = imgui.get_io()
    io.add_mouse_pos_event(x, y)
    _frames(render, 1)
    for down in (True, False):
        io.add_mouse_button_event(0, down)
        _frames(render, 1)


def _type_over_a_switch(
    editor: Editor, render: Callable[[], object], field: str, *, switch: bool
) -> None:
    """Type into the text field ``field``, open project B when ``switch``, then leave the
    field."""
    places: list[imgui.ImVec2] = []
    real = imgui.input_text, imgui.input_text_with_hint

    def placed(original: Any) -> Any:
        def draw(label: str, *args: Any) -> Any:
            result = original(label, *args)
            if label == field:
                places[:] = [imgui.get_item_rect_min()]
            return result

        return draw

    imgui.input_text, imgui.input_text_with_hint = map(placed, real)  # type: ignore[assignment]
    try:
        _frames(render)
        _click(render, places[0].x + 5, places[0].y + 5)
        for down in (True, False):
            imgui.get_io().add_key_event(imgui.Key.end, down)
            _frames(render, 1)
        imgui.get_io().add_input_characters_utf8("7")
        _frames(render)
        if switch:
            editor.open("B")
        _frames(render)
        _click(render, 890, 690)
        _frames(render)
    finally:
        imgui.input_text, imgui.input_text_with_hint = real


@pytest.mark.parametrize("switch", [False, True], ids=["same project", "other project"])
def test_an_address_being_typed_stays_in_its_project(
    editor: Editor, switch: bool
) -> None:
    panel = editor.configure
    _type_over_a_switch(
        editor, panel.render_device, "##individual_address", switch=switch
    )
    addresses = [d.individual_address for d in editor.project.devices]
    assert (addresses == ["1.1.1", "1.1.2"]) is switch


@pytest.mark.parametrize("switch", [False, True], ids=["same project", "other project"])
def test_a_project_name_being_typed_stays_in_its_project(
    editor: Editor, switch: bool
) -> None:
    panel = editor.plugin._project_info_panel
    info = editor.project.get_project_metadata()
    assert info is not None
    _type_over_a_switch(editor, panel.render, "##project_name", switch=switch)
    after = editor.project.get_project_metadata()
    assert after is not None
    assert (after.name == info.name) is switch


def test_the_password_dialog_closes(
    editor: Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = editor.plugin._project_info_panel
    clicks = Clicks(monkeypatch, project_info)
    _frames(panel.render)
    panel._password_dialog_open = True
    panel._password_form.password = panel._password_form.repeat = "of A"
    _frames(panel.render)
    assert _popup_open()
    editor.open("B")
    clicks.button = S.BTN_OK
    _frames(panel.render)
    assert not _popup_open()
    assert panel._password_form.password == ""
    info = editor.project.get_project_metadata()
    assert info is not None and not info.password_protected


def test_secure_commissioning_is_not_deactivated_in_another_project(
    editor: Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = editor.project
    deactivated: list[bool] = []
    asked: list[Callable[[], None]] = []
    monkeypatch.setattr(
        project,
        "secure_commissioning_impact",
        lambda _d: SimpleNamespace(
            unsecured=[_FIRST], removed_from=[], removed_assignments=[]
        ),
    )
    monkeypatch.setattr(
        project, "set_secure_commissioning", lambda _d, on: deactivated.append(on)
    )
    monkeypatch.setattr(
        editor.plugin._secure_commissioning_dialog,
        "open",
        lambda _label, _unsecured, _removed, confirm, _lost: asked.append(confirm),
    )
    device = project.find_device_by_node_id(_FIRST)
    editor.plugin._change_secure_commissioning(device, False)
    asked[0]()
    assert deactivated == [False]
    editor.open("B")
    asked[0]()
    assert deactivated == [False]


def test_no_value_is_written_for_another_project(
    editor: Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    clicks = Clicks(monkeypatch, group_value)
    actions = editor.plugin._object_group_value
    sent: list[str] = []
    actions._bus = SimpleNamespace(
        connected=lambda: True,
        formats=dict,
        names=dict,
        write=lambda address, _payload: sent.append(address),
    )
    actions._value = SimpleNamespace(
        error="",
        can_write=lambda *_: True,
        payload=lambda: 1,
        field_labels=lambda *_: [],
        render=lambda *_: False,
    )
    overlays = editor.plugin.render_overlays
    _frames(overlays)
    actions._address, actions._open = "1/1/1", True
    _frames(overlays)
    assert _popup_open()
    editor.open("B")
    clicks.button = S.GA_WRITE_BUTTON
    _frames(overlays)
    assert not _popup_open()
    assert sent == []


def _running_button(editor: Editor) -> ButtonRun:
    project = editor.project
    device = project.find_device_by_node_id(_FIRST)
    assert device is not None
    run = ButtonRun(
        device,
        UiButton(id="B-1", text="Run"),
        Future(),
        AbortToken(),
        time.monotonic(),
        project.parameter_driven_com_objects(device),
        project.download_generation,
        ended=Future(),
    )
    editor.plugin.operations.button_runner._run = run
    return run


def test_force_stop_requests_an_abort_after_ten_seconds(
    editor: Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _running_button(editor)
    clicks = Clicks(monkeypatch)
    clicks.items.add(S.SCRIPT_FORCE_STOP)
    _frames(editor.plugin.render_overlays)
    assert not run.abort.requested
    run.started -= 10
    _frames(editor.plugin.render_overlays)
    assert run.abort.requested


@pytest.mark.parametrize("switch", [False, True], ids=["same project", "other project"])
def test_a_button_still_running_stores_nothing_in_another_project(
    editor: Editor, switch: bool
) -> None:
    project = editor.project
    run = _running_button(editor)
    _frames(editor.plugin.render_overlays)
    assert _popup_open()
    assert run.device.set_param_value(_PARAMETER, "5") is not False
    if switch:
        editor.open("B")
    run.future.set_result({_PARAMETER: (None, "5")})
    entries = len(project.history())
    _frames(editor.plugin.render_overlays)
    assert not _popup_open()
    assert not editor.plugin.operations.button_runner.busy
    assert run.ended is not None
    assert (run.ended.result().error == M.DEVICE_CHANGED) is switch
    assert (len(project.history()) == entries) is switch


def test_reading_a_device_is_refused_in_another_project(
    editor: Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    read: list[int] = []
    monkeypatch.setattr(
        editor.plugin.operations,
        "queue_device_info",
        lambda node_id, _communication: read.append(node_id),
    )
    editor.plugin._open_read_dialog(_FIRST)
    editor.plugin._request_device_info(_FIRST, False)
    assert read == [_FIRST]
    editor.open("B")
    editor.plugin._request_device_info(_FIRST, False)
    assert read == [_FIRST]
    assert editor.told == [M.DEVICE_CHANGED]


# --- other panels ------------------------------------------------------------------------------


def test_the_mass_linker_forgets_its_rows(editor: Editor) -> None:
    panel = editor.plugin._mass_linker_panel
    _frames(panel.render, 1)
    panel._open_object_picker(panel._rows1)
    panel._pick_obj_selected = {_com_object(editor.project, _FIRST, _OBJECT).db_id}
    panel._add_selected_objects()
    editor.project.save_as(editor.folder / "copy.xknx")
    _frames(panel.render, 1)
    assert len(panel._rows1) == 1
    editor.open("B")
    _frames(panel.render, 1)
    assert panel._rows1 == []
    assert not _popup_open()


def test_a_comment_typed_in_another_project_is_not_stored(editor: Editor) -> None:
    panel = editor.plugin._comment_panel
    editor.project.select_comment_target("device", _FIRST)
    _frames(panel.render)
    panel._comment._doc.insert("typed in A")
    panel._comment._dirty = panel._comment._focused = True
    editor.open("B")
    editor.project.select_comment_target("device", _FIRST)
    _frames(panel.render)
    assert editor.project.comment("device", _FIRST) == ""


def test_the_bus_diagram_shows_the_whole_other_project(editor: Editor) -> None:
    diagram: Any = BusDiagramPlugin(editor.api)
    panel = diagram._panel
    editor.project.show_in_bus_diagram(_FIRST)
    _frames(panel.render, 1)
    assert panel._links._scope == Scope("device", _FIRST)
    editor.open("B")
    _frames(panel.render, 1)
    assert panel._links._scope == Scope("all")
    # One asked for in the new project is shown.
    editor.project.show_in_bus_diagram(_SECOND)
    _frames(panel.render, 1)
    assert panel._links._scope == Scope("device", _SECOND)


def test_connection_finds_the_device_in_the_current_project(editor: Editor) -> None:
    lookup = editor.api.connection.project_device
    assert lookup is not None
    first = lookup("1.1.1")
    assert first is not None and first is editor.project.devices[0]
    editor.open("B")
    assert lookup("1.1.1") is editor.project.devices[0] is not first


def test_unsaved_mdt_pages_of_a_deleted_device_are_dropped_with_no_device_shown(
    editor: Editor,
) -> None:
    """In the frame after the deletion, before a new device can get its id."""
    panel = editor.plugin._mdt_dca_panel
    device = editor.project.devices[0]
    panel.tick(editor.project)
    panel._layouts[device.node_id] = _LayoutState()
    _frames(editor.plugin.render_overlays, 1)
    assert device.node_id in panel._layouts
    editor.project.remove_device(device.node_id)
    _frames(editor.plugin.render_overlays, 1)
    assert panel._layouts == {}
