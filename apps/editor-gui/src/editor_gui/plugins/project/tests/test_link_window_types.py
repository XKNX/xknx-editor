"""The window for linking a group object of a real project shows the datapoint types of its group
addresses, named as in the master data, who uses them, and which of them have the size of the
object."""

from __future__ import annotations

from pathlib import Path

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project import plugin
from editor_gui.widgets import group_objects_widgets as widgets
from editor_gui.widgets.strings import S
from xknxeditor.app.plugins.project.tests.device_config_copy_paste_support import (
    _com_object,
)

from .project_switch_support import _OBJECT, _SECOND, Editor
from .project_switch_support import editor as editor
from .project_switch_support import files as files


def test_the_types_of_a_projects_addresses_are_shown(
    editor: Editor, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    names = {"DPST-5-1": "scaling by percent"}
    monkeypatch.setattr(plugin, "shown_master_names", lambda _master: names)
    drawn: list[str] = []
    monkeypatch.setattr(
        widgets, "_draw_text", lambda _at, _color, text: drawn.append(text)
    )
    monkeypatch.setattr(widgets, "_link_button", lambda *_: True)
    # Wide enough that no text is cut.
    monkeypatch.setattr(widgets, "_PICKER_WIDTH", 900.0)
    com_object = _com_object(editor.project, _SECOND, _OBJECT)
    size = com_object.object_size
    fitting, other = (
        ("DPST-5-1", "DPST-1-1") if size == "1 Byte" else ("DPST-1-1", "DPST-5-1")
    )
    assert size in ("1 Bit", "1 Byte")
    for address, token in ((1, fitting), (2, other)):
        editor.project.set_group_address_dpt(address, token)
    table = editor.table
    device = editor.project.find_device_by_node_id(_SECOND)
    table._render_add(device, com_object, com_object.db_id, [], list)
    # Every group is open while searching; the word is in both names.
    table._picker_filter = "address"

    def shown() -> list[str]:
        for _ in range(3):
            drawn.clear()
            imgui.new_frame()
            table._render_add_window(lambda _db_id: [], list)
            imgui.end_frame()
        return list(drawn)

    label = {"DPST-5-1": "5.001 Scaling by Percent", "DPST-1-1": "1.001 Switch"}
    first = ["1/1/1  A address 1", label[fitting], "Not linked yet"]
    second = ["1/1/2  A address 2", label[other], "Sender: 1.1.1  A device 1"]
    assert shown() == [*first, *second]

    def tick(text: str, value: bool) -> tuple[bool, bool]:
        ticked = text == S.GA_LINK_FITTING_ONLY
        return ticked, ticked or value

    monkeypatch.setattr(widgets, "checkbox", tick)
    assert shown() == first
