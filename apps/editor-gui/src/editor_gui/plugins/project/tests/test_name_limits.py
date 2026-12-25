"""Every name field of a project takes at most as many characters as the KNX project schema
allows, also when pasting, and shows a longer name of an import whole until it is changed."""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui

from editor_gui.app.project_files import ProjectFilesMixin
from editor_gui.device import ComObject, ComObjectFlags, Device
from editor_gui.dpt import DPT_UNKNOWN
from editor_gui.main import KnxGuiApp
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.ui import mass_linker
from editor_gui.plugins.project.ui.add_dialog import AddDialog, AddRow
from editor_gui.plugins.project.ui.project_info import ProjectInfoPanel
from editor_gui.plugins.project.ui.space_details import SpaceDetailsPanel
from editor_gui.widgets import limited_text
from editor_gui.widgets.group_objects_widgets import GroupObjectsTable
from editor_gui.widgets.strings import S as WIDGET_S
from editor_gui.widgets.tests._field_input import Fields, fields
from editor_gui.widgets.toasts import Toasts
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.text_limits import MAX_NAME, MAX_PROJECT_NAME

from .test_bulk_undo import (
    _device,  # pyright: ignore[reportPrivateUsage]
    _plugin,  # pyright: ignore[reportPrivateUsage]
    proj,
)
from .test_device_name_field import (
    _panel as _configure_panel,  # pyright: ignore[reportPrivateUsage]
)
from .test_element_details_actions import (
    _panel as _details_panel,  # pyright: ignore[reportPrivateUsage]
)
from .test_mass_linker_suggestions import (
    _object,  # pyright: ignore[reportPrivateUsage]
)
from .test_mass_linker_suggestions import (
    _panel as _linker_panel,  # pyright: ignore[reportPrivateUsage]
)

__all__ = ["fields", "proj"]


class _Field:
    """A name field: its item, what draws it and what the project has as the name."""

    def __init__(
        self,
        item: str,
        draw: Callable[[], object],
        stored: Callable[[], str],
        store: Callable[[str], object] | None = None,
        limit: int = MAX_NAME,
        leave: imgui.Key = imgui.Key.enter,
    ) -> None:
        self.item = item
        self.draw = draw
        self.stored = stored
        # Gives it a name as an import does; None for a field of a dialog, which begins empty.
        self.store = store
        self.limit = limit
        # The key that leaves the field; in a dialog Enter would confirm it.
        self.leave = leave


def _element(
    project: ProjectService, kind: str, element_id: int, field: str = "name"
) -> _Field:
    panel = _details_panel(project)

    def details() -> Any:
        found = project.element_details(kind, element_id)
        assert found is not None
        return found

    def store(text: str) -> None:
        if field == "number":
            project.set_trade_field(element_id, "number", text)
        else:
            project.rename_element(kind, element_id, text)

    return _Field(
        f"##element_{field}",
        lambda: panel.render(details()),
        lambda: getattr(details(), field),
        store,
    )


def _space(project: ProjectService, field: str) -> _Field:
    space_id = project.get_space_tree()[0].id
    panel = SpaceDetailsPanel(
        on_rename=project.rename_space,
        on_set_description=project.set_space_description,
        on_set_number=project.set_space_number,
    )

    def space() -> Any:
        found = project.find_space(space_id)
        assert found is not None
        return found

    setter = project.rename_space if field == "name" else project.set_space_number
    return _Field(
        f"##space_{field}",
        lambda: panel.render(space()),
        lambda: getattr(space(), field),
        lambda text: setter(space_id, text),
    )


def _project_name(project: ProjectService) -> _Field:
    panel = ProjectInfoPanel(
        project.get_project_metadata, on_rename=project.set_project_name
    )

    def name() -> str:
        info = project.get_project_metadata()
        assert info is not None
        return info.name

    return _Field(
        "##project_name", panel.render, name, project.set_project_name, MAX_PROJECT_NAME
    )


def _device_name() -> _Field:
    renamed: list[str] = []
    panel: Any = _configure_panel(renamed)
    device = cast(
        Any,
        SimpleNamespace(node_id=1, name="", product_name="Actuator", app=None),
    )

    def rename(_device: Any, _old: str, name: str) -> None:
        device.name = name

    panel._on_name_change = rename
    return _Field(
        "##name",
        lambda: panel._name_input(device),
        lambda: device.name,
        lambda text: setattr(device, "name", text),
    )


def _additional_name() -> _Field:
    panel: Any = _configure_panel([])
    names = [""]

    def change(_device: Any, _index: int, field: str, value: str) -> None:
        assert field == "name"
        names[0] = value

    panel._on_additional_address_change = change
    return _Field(
        "##additional_name:0",
        lambda: panel._additional_input(cast(Any, None), 0, "name", names[0]),
        lambda: names[0],
        lambda text: names.__setitem__(0, text),
    )


def _add_row() -> _Field:
    dialog = AddDialog("test")

    def add(_row: AddRow) -> None:
        return None

    dialog.open("Add Lines", "1.0", add)
    return _Field(
        "##name",
        dialog.render,
        lambda: dialog.request.rows[0].name,
        leave=imgui.Key.tab,
    )


def _new_group_address() -> _Field:
    table: Any = GroupObjectsTable(
        lambda *_: None,
        lambda *_: None,
        lambda *_: None,
        on_create_and_link=lambda *_: None,
    )
    device = Device(node_id=1, name="Button", app=None, individual_address="1.1.1")
    co = ComObject("o", "Switch", DPT_UNKNOWN, ComObjectFlags())
    return _Field(
        "##newname",
        lambda: table._render_create_new(device, co),
        lambda: table._create_name,
    )


def _mass_linker_name() -> _Field:
    row = mass_linker._Row(  # pyright: ignore[reportPrivateUsage]
        "Device", _object("A"), target_co=_object("B")
    )
    return _Field(
        "##ganame0",
        lambda: mass_linker.MassLinkerPanel._ga_field(  # pyright: ignore[reportPrivateUsage]
            "##ganame0", row, "ga_name", "A"
        ),
        lambda: row.ga_name,
    )


def _new_project() -> _Field:
    app: Any = SimpleNamespace(
        _new_project_requested=True,
        _new_project_name="",
        _new_project_style=GroupAddressStyle.THREE_LEVEL,
    )
    return _Field(
        "##new_project_name",
        lambda: ProjectFilesMixin._render_new_project_modal(app),  # pyright: ignore[reportPrivateUsage]
        lambda: app._new_project_name,
        limit=MAX_PROJECT_NAME,
        leave=imgui.Key.tab,
    )


def _made(value: int | None) -> int:
    assert value is not None
    return value


def _line(project: ProjectService) -> int:
    return _made(project.create_line(project.get_areas()[-1].id, 5, "Line"))


_FIELDS: dict[str, Callable[[ProjectService], _Field]] = {
    "area": lambda p: _element(p, "area", p.get_areas()[0].id),
    "line": lambda p: _element(p, "line", _line(p)),
    "segment": lambda p: _element(p, "segment", _made(p.add_segment(_line(p), "Part"))),
    "group range": lambda p: _element(
        p, "group_range", _made(p.create_group_range(None, "Main", 5))
    ),
    "group address": lambda p: _element(
        p, "group_address", _made(p.create_group_address("1/1/1", "Light"))
    ),
    "trade": lambda p: _element(p, "trade", _made(p.create_trade(None, "Trade"))),
    "trade number": lambda p: _element(
        p, "trade", _made(p.create_trade(None, "Trade")), "number"
    ),
    "function": lambda p: _element(
        p,
        "function",
        _made(p.create_function(p.get_space_tree()[0].id, "FT-0", "Function")),
    ),
    "space": lambda p: _space(p, "name"),
    "space number": lambda p: _space(p, "number"),
    "project": _project_name,
    "device": lambda _p: _device_name(),
    "additional address": lambda _p: _additional_name(),
    "add dialog": lambda _p: _add_row(),
    "new group address": lambda _p: _new_group_address(),
    "mass linker": lambda _p: _mass_linker_name(),
    "new project": lambda _p: _new_project(),
}


@pytest.fixture(autouse=True)
def _own_clipboard(fields: Fields) -> None:
    clipboard = [""]
    platform = imgui.get_platform_io()
    platform.platform_set_clipboard_text_fn = lambda _ctx, text: clipboard.__setitem__(
        0, text
    )
    platform.platform_get_clipboard_text_fn = lambda _ctx: clipboard[0]
    limited_text.take_notices()


def _replace(fields: Fields, field: _Field, text: str) -> None:
    """Paste ``text`` in place of the field's text and leave it."""
    fields.edit(field.item)
    fields.key(imgui.Key.a, imgui.Key.mod_ctrl)
    imgui.set_clipboard_text(text)
    fields.key(imgui.Key.v, imgui.Key.mod_ctrl)
    fields.key(field.leave)
    fields.frames(3)


@pytest.mark.parametrize("name", _FIELDS)
def test_a_pasted_name_is_cut_to_the_limit(
    fields: Fields, proj: ProjectService, name: str
) -> None:
    field = _FIELDS[name](proj)
    fields.draw = field.draw
    # A dialog moves to the middle first.
    fields.frames(12)
    longest = "ü" * (field.limit - 1) + "😀"
    _replace(fields, field, longest)
    assert field.stored() == longest
    assert limited_text.take_notices() == []
    _replace(fields, field, "a" + longest)
    assert field.stored() == ("a" + longest)[: field.limit]
    assert limited_text.take_notices() == [WIDGET_S.TEXT_CUT.format(limit=field.limit)]


@pytest.mark.parametrize("name", _FIELDS)
def test_a_name_too_long_before_stays_until_it_is_short_enough(
    fields: Fields, proj: ProjectService, name: str
) -> None:
    field = _FIELDS[name](proj)
    if field.store is None:
        # A dialog begins without a name.
        return
    long = "ü" * (field.limit + 20)
    field.store(long)
    fields.draw = field.draw
    fields.frames(3)
    # Entered and left.
    fields.edit(field.item)
    fields.key(field.leave)
    fields.frames(3)
    assert field.stored() == long
    assert limited_text.take_notices() == []
    # Shortened, but not enough.
    fields.edit(field.item)
    fields.key(imgui.Key.end)
    fields.key(imgui.Key.backspace)
    fields.key(field.leave)
    fields.frames(3)
    assert field.stored() == long
    assert limited_text.take_notices() == [
        WIDGET_S.TEXT_NOT_STORED.format(length=field.limit + 19, limit=field.limit)
    ]
    _replace(fields, field, "Short")
    assert field.stored() == "Short"


def test_what_a_field_tells_is_shown_as_a_toast(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app: Any = SimpleNamespace(
        _mirror_notice=None,
        _read_only_notice=None,
        _project_service=MagicMock(take_notices=list),
        _catalog_service=MagicMock(take_filled=lambda: None),
        _log_service=MagicMock(take_new=list),
        _toasts=Toasts(),
    )
    monkeypatch.setattr(app._toasts, "render", lambda: None)
    monkeypatch.setattr(limited_text, "_notices", ["Too long"])
    for _ in range(2):
        KnxGuiApp._render_toasts(app)  # pyright: ignore[reportPrivateUsage]
    assert [(t.text, t.level) for t in app._toasts.items] == [("Too long", "warning")]


def test_names_from_a_template_are_cut_and_told(proj: ProjectService) -> None:
    plugin: Any = _plugin(proj)
    told: list[str] = []
    plugin._api.tell_refused = told.append
    device = _device(proj)
    objects = [co for co in device.get_visible_com_objects() if co.db_id is not None]
    plugin.auto_create_gas(device, objects[:1], "", "x" * MAX_NAME)
    assert told == []
    plugin.auto_create_gas(device, objects[1:3], "", "y" * MAX_NAME + "{n}")
    assert told == [WIDGET_S.TEXT_CUT.format(limit=MAX_NAME)]
    assert {ga.name for ga in proj.group_addresses} == {"x" * 255, "y" * 255}


def test_the_mass_linker_suggests_names_within_the_limit() -> None:
    panel: Any = _linker_panel([])
    for _ in range(2):
        panel._rows2.append(
            mass_linker._Row(  # pyright: ignore[reportPrivateUsage]
                "Device", _object("A"), target_co=_object("B")
            )
        )
    panel._name_template = "n" * 300
    names = [name for _address, name in panel._co_suggestions().values()]
    assert names == ["n" * 255, "n" * 251 + " (2)"]
