"""The scenes of a gateway with one gc16 backup per DALI channel, planned in the window without a
bus, and what this changes in the project."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import pytest

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import plugin_params_panel
from xknxeditor.app.device import Device
from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro as dca
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.recover.tests.dali_recover_support import (
    _application,
    _project,
)
from xknxeditor.proj import export_knxproj, import_knxproj

from .e64pro_window import E64Window, imgui_screen

FIXTURES = (
    next(p for p in Path(__file__).parents if (p / "packages/dali").exists())
    / "packages/dali/tests/fixtures"
)
NAMES = ("DaliGC16-Backup-Store", "DaliGC16-Backup-Store.1")
SAVED = (
    (FIXTURES / "mdt_dali_backup_ch0_colour.dat").read_bytes(),
    (FIXTURES / "mdt_dali_backup_ch1.dat").read_bytes(),
)
MDT = "M-0083_A-0154-40-0000"
ONLY_READ = "M-0064_A-7313-11-A4B6"


class Gc16Window(E64Window):
    """The Plugin Config panel of a gateway with two channels."""

    def __init__(self, project: ProjectService, monkeypatch: pytest.MonkeyPatch):
        super().__init__(project, monkeypatch)
        self.panel._mapping_for = project.plugin_mapping
        self.panel._sections_for = project.plugin_sections
        monkeypatch.setattr(plugin_params_panel, "combo", self._combo)

    @property
    def saved(self) -> tuple[bytes, bytes]:
        first, second = (
            self.project.device_binary_data(self.device, name) for name in NAMES
        )
        assert first is not None and second is not None
        return first, second

    def show_channel(self, number: int) -> None:
        assert self.choose(M.DALI_CHANNEL, M.DALI_CHANNEL_N.format(n=number))
        self.settle()

    def show_scene(self, number: int) -> None:
        root = dca.document(self.saved[0], dca.GC16)
        name = root.findall("scenes/Scene")[number - 1].get("description", "")
        assert self.choose(S.E64_SCENES, f"{number}  {name}".strip())
        self.settle()


def _items(data: bytes, scene: int) -> list[dict[str, str]]:
    slot = dca.document(data, dca.GC16).findall("scenes/Scene")[scene - 1]
    return [dict(item.attrib) for item in slot]


def _set_types(project: ProjectService, *types: str) -> None:
    """Give group 1 of each channel a colour type with its parameter."""
    device = project.devices[0]
    ui = device.dynamic_ui
    assert ui is not None and device.app is not None
    definitions = device.app.tree_builder().idx.module_defs
    groups = [
        instance
        for instance, ref in ui.get_module_instances()
        if (definitions[ref].name or "").startswith("ModuleGRP")
    ]
    for instance, value in zip(groups, types, strict=True):
        ref = ui.find_parameter_ref("name", "DCA1-CC-ColourControlType", instance)
        assert ref is not None
        project.set_param(project.devices[0], ref, value)


@contextmanager
def _open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_id: str
) -> Iterator[ProjectService]:
    app = _application(app_id, 2)
    project = _project(tmp_path, monkeypatch, app)
    try:
        project.add_device("P-1", "HP-1", "Gateway", app)
        for name, data in zip(NAMES, SAVED, strict=True):
            project.persist_device_blob(project.devices[0], name, data)
        yield project
    finally:
        project.close()


@pytest.fixture(name="project")
def _mdt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[ProjectService]:
    with _open(tmp_path, monkeypatch, MDT) as project:
        yield project


@pytest.fixture(name="window")
def _window(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Gc16Window]:
    with imgui_screen():
        window = Gc16Window(project, monkeypatch)
        window.settle()
        yield window


@pytest.mark.parametrize("channel", [1, 2])
def test_a_group_is_added_to_a_scene_of_the_channel_shown(
    window: Gc16Window, channel: int
) -> None:
    _set_types(window.project, "1", "2")
    window.show_channel(channel)
    window.show_scene(4)
    before, cursor = window.saved, window.project.cursor
    group = f"{S.E64_GROUP} 1  "
    label = next(k for k in window._rects if k.startswith(group.rstrip()))
    window.click(label)
    colour = {1: ("2", "3000"), 2: ("4", "0;0;0;0")}[channel]
    assert _items(window.saved[channel - 1], 4) == [
        {
            "itemtype": "Dali.DcaApp.Group",
            "itemindex": "0",
            "value": "0",
            "setting": "0",
            "color-type": colour[0],
            "color": colour[1],
        }
    ]
    assert window.saved[2 - channel] == before[2 - channel]
    assert window.project.cursor == cursor + 1
    window.project.undo()
    assert window.saved == before


def test_a_scene_is_named_dimmed_and_emptied(window: Gc16Window) -> None:
    window.show_scene(1)
    cursor = window.project.cursor
    window.enter(S.E64_DESCRIPTION, "Cinema")
    window.enter(S.E64_KNX_SCENE, "33")
    window.enter("##value", "40", 1)
    scene = dca.document(window.saved[0], dca.GC16).findall("scenes/Scene")[0]
    assert (scene.get("description"), scene.get("knxScene")) == ("Cinema", "33")
    assert scene[1].get("value") == "40"
    window.click(S.E64_REMOVE, 1)
    window.click(S.E64_REMOVE, 0)
    assert _items(window.saved[0], 1) == []
    assert window.project.cursor == cursor + 5
    assert window.saved[1] == SAVED[1]


def test_a_value_outside_the_limits_is_refused_with_the_range(
    window: Gc16Window,
) -> None:
    window.show_scene(1)
    before = window.saved
    for label, typed, limits in (
        ("##value", "101", (0, 100)),
        (S.E64_KNX_SCENE, "65", (1, 64)),
    ):
        texts = window.enter(label, typed)
        minimum, maximum = limits
        message = M.E64_NUMBER_RANGE.format(minimum=minimum, maximum=maximum)
        assert any(message in text for text in texts)
        assert window.saved == before


def test_a_name_that_is_too_long_is_refused_with_the_limit(window: Gc16Window) -> None:
    window.show_scene(1)
    before = window.saved
    texts = window.enter(S.E64_DESCRIPTION, "x" * 21)
    message = M.E64_DESCRIPTION_LIMIT.format(maximum=20)
    assert any(message in text for text in texts)
    assert window.saved == before


def test_a_colour_with_a_decimal_comma_is_changed_with_the_picker(
    window: Gc16Window,
) -> None:
    window.show_scene(1)
    window.click("x 0.3300  y 0.3300##colour")
    window.settle()
    assert window.choose("x", 0.5)
    window.click(S.E64_APPLY)
    item = _items(window.saved[0], 1)[1]
    assert (item["color-type"], item["color"]) == ("1", "0,5000;0,3300;1,0000")


def test_a_colour_of_another_type_than_the_group_has_now_is_replaced(
    window: Gc16Window,
) -> None:
    # Scene 1 has RGBW for group 1, its parameter says colour temperature.
    window.show_scene(1)
    window.click("R 255  G 0  B 0  W 255##colour")
    window.settle()
    window.choose("##kelvin", 2700)
    window.click(S.E64_APPLY)
    item = _items(window.saved[0], 1)[0]
    assert (item["color-type"], item["color"]) == ("2", "2700")


def test_flags_no_file_shows_are_shown_but_not_changed(window: Gc16Window) -> None:
    data = SAVED[0].decode("utf-16-le")
    old = 'setting="0" color-type="1"'
    assert old in data
    data = data.replace(old, old.replace("0", "4", 1))
    window.project.persist_device_blob(
        window.device, NAMES[0], data.encode("utf-16-le")
    )
    window.show_scene(1)
    before = window.saved
    window.click("##keepValue", 1)
    window.click("##keepColor", 1)
    window.click("x 0.3300  y 0.3300##colour")
    assert not window.drawn(S.E64_APPLY)
    assert window.saved == before


def test_only_groups_are_offered_and_the_other_data_stays_reachable(
    window: Gc16Window,
) -> None:
    window.show_scene(1)
    assert M.E64_ECG not in window.texts
    assert not any(k.startswith(f"{M.E64_ECG} ") for k in window._rects)
    assert not window.drawn(M.E64_IMPORT_XML)
    window.show("raw")
    assert window.drawn("##plugin_params_filter")


def test_damaged_data_of_one_channel_does_not_hide_the_other(
    window: Gc16Window,
) -> None:
    window.project.persist_device_blob(window.device, NAMES[0], b"damaged")
    assert M.E64_INVALID_CONFIGURATION in window.settle()
    window.show_channel(2)
    assert M.E64_INVALID_CONFIGURATION not in window.texts
    assert window.drawn(S.E64_DESCRIPTION)


def test_a_gateway_that_is_only_read_shows_its_scenes_without_editing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _open(tmp_path, monkeypatch, ONLY_READ) as project, imgui_screen():
        window = Gc16Window(project, monkeypatch)
        window.show_channel(1)
        window.show_scene(1)
        assert S.DALI_READ_ONLY in window.texts
        window.click(S.E64_REMOVE)
        window.click("x 0.3300  y 0.3300##colour")
        assert not window.drawn(S.E64_APPLY)
        assert not any(k.startswith(f"{S.E64_GROUP} ") for k in window._rects)
        assert window.saved == SAVED
        with pytest.raises(ValueError, match=re.escape(M.E64_UNSUPPORTED_OPERATION)):
            project.edit_e64pro(
                window.device, SAVED[0], dca.Edit("scenes", "0", "remove", 0)
            )


def test_an_edit_needs_the_state_it_was_made_for(project: ProjectService) -> None:
    device = project.devices[0]
    edit = dca.Edit("scenes", "0", "remove", 0)
    with pytest.raises(ValueError, match=re.escape(M.E64_CONFIGURATION_CHANGED)):
        project.edit_e64pro(device, SAVED[0], edit, 1)  # the data of the other channel
    with pytest.raises(ValueError, match=re.escape(M.E64_CONFIGURATION_CHANGED)):
        project.edit_e64pro(device, SAVED[0], edit, 2)  # no such channel


def test_the_colour_types_follow_the_parameters(project: ProjectService) -> None:
    def types(channel: int) -> dict[int, int]:
        return project.dali_color_types(project.devices[0], channel)

    assert (types(0)[0], types(1)[0]) == (4, 4)
    _set_types(project, "3", "4")
    assert (types(0)[0], types(1)[0]) == (6, 5)


def test_planned_scenes_survive_the_export(
    project: ProjectService, tmp_path: Path
) -> None:
    planned: list[bytes] = []
    for channel, data in enumerate(SAVED):
        add = dca.Edit("scenes", "3", "add", target="groups", index="0")
        name = dca.Edit("scenes", "3", "description", value=f"Größe {channel}")
        edits = [add, name]
        planned.append(project.edit_e64pro(project.devices[0], data, edits, channel))
    path = project.working_path
    assert path is not None
    export_knxproj(path, tmp_path / "copy.knxproj")
    import_knxproj(tmp_path / "copy.knxproj", tmp_path / "copy.xknx")
    project.open(tmp_path / "copy.xknx")
    copied: Device = project.devices[0]
    assert [project.device_binary_data(copied, name) for name in NAMES] == planned
    names: list[Any] = [ET.fromstring(d.decode("utf-16-le")) for d in planned]
    assert [r.findall("scenes/Scene")[3].get("description") for r in names] == [
        "Größe 0",
        "Größe 1",
    ]
