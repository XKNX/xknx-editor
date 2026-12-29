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
from editor_gui.plugins.project.ui import e64pro as e64pro_ui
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
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    app_id: str,
    saved: tuple[bytes | None, bytes | None] = SAVED,
    channels: int = 2,
) -> Iterator[ProjectService]:
    app = _application(app_id, channels)
    project = _project(tmp_path, monkeypatch, app)
    try:
        project.add_device("P-1", "HP-1", "Gateway", app)
        for name, data in zip(NAMES, saved, strict=True):
            if data is not None:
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


def _template(data: bytes, number: int) -> ET.Element:
    return dca.document(data, dca.GC16).findall("templates/Tpl")[number - 1]


def _actions(data: bytes, number: int, field: str) -> list[str | None]:
    return [c.get(field) for c in _template(data, number).findall("Commands/TplCmd")]


def _show_template(window: Gc16Window, number: int) -> None:
    window.show("templates")
    assert window.choose(S.E64_TIME_CONTROL, str(number))
    window.settle()


@pytest.mark.parametrize("channel", [1, 2])
def test_the_actions_of_a_template_are_planned_for_the_channel_shown(
    window: Gc16Window, channel: int
) -> None:
    window.show_channel(channel)
    _show_template(window, 3)
    before, cursor = window.saved, window.project.cursor

    def actions(field: str) -> list[str | None]:
        return _actions(window.saved[channel - 1], 3, field)

    window.click(S.E64_ADD_COMMAND)
    window.enter("##time", "20:00")
    window.click(S.E64_COPY)
    window.enter("##time", "07:30", 1)
    window.click("##day6", 1)  # Sunday
    window.click(S.E64_INSERT, 1)
    assert actions("time") == ["20:00", "00:00", "07:30"]
    window.click(S.E64_SORT_TIME)
    assert actions("time") == ["00:00", "07:30", "20:00"]
    assert actions("weekdays") == ["1111111", "0111111", "1111111"]
    window.click(S.E64_REMOVE)
    window.enter("##value", "40", 1)
    assert actions("value") == ["0", "40"]
    assert window.project.cursor == cursor + 9
    assert window.saved[2 - channel] == before[2 - channel]
    window.click(S.E64_CLEAR_COMMANDS)
    assert actions("time") == []
    for _ in range(10):
        window.project.undo()
    assert window.saved == before


def test_the_members_of_a_template_are_groups_and_ecgs_of_no_group(
    window: Gc16Window,
) -> None:
    root = ET.fromstring(SAVED[0].decode("utf-16-le"))
    for ecg, group in zip(root.findall("ecgs/*"), ("16", "2"), strict=False):
        ecg.set("groupindex", group)
    data = ET.tostring(root, encoding="unicode").encode("utf-16-le")
    window.project.persist_device_blob(window.device, NAMES[0], data)
    _show_template(window, 2)

    def label(key: str) -> str | None:
        return next((k for k in window._rects if k.endswith(f"##{key}")), None)

    group, single = label("groups:4"), label("ecgs:0")
    assert group is not None and single is not None
    assert label("ecgs:1") is None  # in group 3
    window.click(group)
    window.enter("##target_search", f"{M.E64_ECG} 1")  # brings it into view
    window.click(single)
    window.enter("##target_search", "")
    members = _template(window.saved[0], 2).findall("Members/TplItem")
    assert [(m.get("itemtype"), m.get("itemindex")) for m in members] == [
        ("Dali.DcaApp.Group", "4"),
        ("Dali.DcaApp.ECG", "0"),
    ]
    window.click(group)
    assert len(_template(window.saved[0], 2).findall("Members/TplItem")) == 1


def test_a_template_gets_a_color_its_members_have(
    window: Gc16Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only group 1 is known to have a color, a color temperature, in the made-up application.
    others = [
        dca.Edit("templates", "0", "member", -1, "", "False", "groups", index)
        for index in ("1", "2")
    ]
    window.project.edit_e64pro(window.device, SAVED[0], others)
    _show_template(window, 1)
    offered: dict[str, list[str]] = {}

    def combo(label: str, current: int, options: list[str]) -> tuple[bool, int]:
        offered[label] = options
        return window._combo(label, current, options)

    monkeypatch.setattr(e64pro_ui, "combo", combo)
    window.settle()
    colours = {dca.COLOURS[mode] for mode in dca.TEMPLATE_COLOURS.values()}
    # The one that is there is shown too.
    assert colours & set(offered["##func"]) == {dca.COLOURS["16"]}
    assert M.E64_COLOR_TEMPERATURE in offered["##func"]
    stored = e64pro_ui.Colour.parse("16", "0.0000;1.0000;1.0000")
    assert stored is not None
    window.click(f"{stored.summary}##colour")  # saved with a decimal comma
    window.click(S.E64_CANCEL)
    assert window.choose("##func", M.E64_COLOR_TEMPERATURE)
    window.settle()
    window.click("3000 K##colour")
    window.settle()
    assert window.choose("##kelvin", 2700)
    window.click(S.E64_APPLY)
    (command,) = _template(window.saved[0], 1).findall("Commands/TplCmd")
    assert dict(command.attrib) == {
        "func": "ColourTemp",
        "value": "2700",
        "fadeIn": "CFadeIn1",
        "time": "00:00",
        "weekdays": "1111111",
    }


def test_a_template_shows_only_what_the_gateway_has(window: Gc16Window) -> None:
    _show_template(window, 1)
    assert window.drawn(S.E64_MANUAL_OVERRIDE)
    assert not window.drawn(S.E64_MIDNIGHT_RESET)
    window.click(S.E64_MANUAL_OVERRIDE)
    assert window.choose(S.E64_MODE, S.E64_CONTROLLED)
    template = _template(window.saved[0], 1)
    assert (template.get("isOverwritable"), template.get("mode")) == (
        "True",
        "Controlled",
    )
    assert "resetOnMidnight" not in template.attrib
    before = window.saved
    texts = window.enter("##time", "25:00")
    assert any(M.E64_TIME_FORMAT in text for text in texts)
    assert window.saved == before


def test_the_time_control_of_a_gateway_that_is_only_read_is_not_edited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _open(tmp_path, monkeypatch, ONLY_READ) as project, imgui_screen():
        window = Gc16Window(project, monkeypatch)
        _show_template(window, 1)
        window.click(S.E64_ADD_COMMAND)
        window.click(S.E64_CLEAR_COMMANDS)
        assert not any(k.endswith("##groups:4") for k in window._rects)
        assert window.saved == SAVED
        with pytest.raises(ValueError, match=re.escape(M.E64_UNSUPPORTED_OPERATION)):
            project.edit_e64pro(
                window.device, SAVED[0], dca.Edit("templates", "0", "add")
            )


def test_a_planned_time_control_survives_the_export(
    project: ProjectService, tmp_path: Path
) -> None:
    planned: list[bytes] = []
    for channel, data in enumerate(SAVED):
        edits = [
            dca.Edit("templates", "3", "description", value=f"Früh {channel}"),
            dca.Edit("templates", "3", "member", -1, "", "True", "groups", "5"),
            dca.Edit("templates", "3", "add"),
            dca.Edit("templates", "3", "set", 0, "time", f"0{channel}:15"),
        ]
        planned.append(project.edit_e64pro(project.devices[0], data, edits, channel))
    path = project.working_path
    assert path is not None
    export_knxproj(path, tmp_path / "copy.knxproj")
    import_knxproj(tmp_path / "copy.knxproj", tmp_path / "copy.xknx")
    project.open(tmp_path / "copy.xknx")
    copied: Device = project.devices[0]
    assert [project.device_binary_data(copied, name) for name in NAMES] == planned
    assert [_actions(data, 4, "time") for data in planned] == [["00:15"], ["01:15"]]


def _stored(project: ProjectService) -> list[bytes | None]:
    return [project.device_binary_data(project.devices[0], name) for name in NAMES]


@pytest.mark.parametrize("channel", [1, 2])
def test_a_gateway_without_saved_data_is_planned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, channel: int
) -> None:
    with (
        _open(tmp_path, monkeypatch, MDT, (None, None)) as project,
        imgui_screen(),
    ):
        window = Gc16Window(project, monkeypatch)
        cursor = project.cursor
        assert S.DALI_NOTHING_SAVED in window.settle()
        window.show_channel(channel)
        for view in ("templates", "raw", "scenes"):
            window.show(view)
        # Looking at it changes nothing.
        assert (project.cursor, _stored(project)) == (cursor, [None, None])

        window.click(next(k for k in window._rects if k.startswith(S.E64_GROUP)))
        first = _stored(project)[channel - 1]
        assert first is not None and _stored(project)[2 - channel] is None
        assert [item["itemindex"] for item in _items(first, 1)] == ["0"]
        assert S.DALI_NOTHING_SAVED not in window.settle()
        assert window.values[M.DALI_CHANNEL] == [M.DALI_CHANNEL_N.format(n=channel)]

        _show_template(window, 2)
        window.click(S.E64_ADD_COMMAND)
        second = _stored(project)[channel - 1]
        assert second is not None and len(_actions(second, 2, "time")) == 1
        assert project.cursor == cursor + 2
        window.show_channel(3 - channel)
        assert S.DALI_NOTHING_SAVED in window.settle()

        project.undo()
        assert _stored(project)[channel - 1] == first
        project.undo()
        assert _stored(project) == [None, None]
        project.redo()
        assert _stored(project)[channel - 1] == first


def test_a_new_plan_has_the_form_of_the_files_of_the_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every entry has the fields of those in the files, in the same order."""

    def form(root: ET.Element) -> dict[str, set[tuple[str, ...]]]:
        found: dict[str, set[tuple[str, ...]]] = {}
        for path in (
            *(".", "groups/Group", "devecgs/DevECG", "ecgs/ECG"),
            *("scenes/Scene", "templates/Tpl", "scenes/Scene/SceneItem"),
            *("templates/Tpl/Members/TplItem", "templates/Tpl/Commands/TplCmd"),
        ):
            found[path] = {tuple(e.attrib) for e in root.findall(path)}
        return found

    files = [
        form(dca.document(path.read_bytes(), dca.GC16))
        for path in sorted(FIXTURES.glob("mdt_dali_backup_*.dat"))
    ]
    assert len(files) == 4
    with _open(tmp_path, monkeypatch, MDT, (None, None)) as project:
        _set_types(project, "0", "0")
        entry = project.dali_channel_data(project.devices[0])
        assert entry is not None
        edits = [
            dca.Edit("scenes", "0", "add", target="groups", index="0"),
            dca.Edit("templates", "0", "add"),
            dca.Edit("templates", "0", "member", 0, "", "True", "groups", "0"),
        ]
        planned = project.edit_e64pro(project.devices[0], entry[1], edits)
    root = dca.document(planned, dca.GC16)
    for path, forms in form(root).items():
        assert forms and forms <= set().union(*(f[path] for f in files)), path
    assert [child.tag for child in root] == [
        *("groups", "devecgs", "ecgs", "scenes", "templates")
    ]


def test_a_new_plan_survives_the_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _open(tmp_path, monkeypatch, MDT, (None, None)) as project:
        planned: list[bytes] = []
        for channel in (0, 1):
            entry = project.dali_channel_data(project.devices[0], channel)
            assert entry is not None
            edit = dca.Edit("scenes", "3", "description", value=f"Größe {channel}")
            planned.append(
                project.edit_e64pro(project.devices[0], entry[1], edit, channel)
            )
        path = project.working_path
        assert path is not None
        export_knxproj(path, tmp_path / "copy.knxproj")
        import_knxproj(tmp_path / "copy.knxproj", tmp_path / "copy.xknx")
        project.open(tmp_path / "copy.xknx")
        assert _stored(project) == planned


def test_the_channel_with_saved_data_is_shown_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with (
        _open(tmp_path, monkeypatch, MDT, (None, SAVED[1])) as project,
        imgui_screen(),
    ):
        window = Gc16Window(project, monkeypatch)
        assert S.DALI_NOTHING_SAVED not in window.settle()
        assert window.values[M.DALI_CHANNEL] == [M.DALI_CHANNEL_N.format(n=2)]


def test_a_gateway_with_one_channel_starts_with_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with (
        _open(tmp_path, monkeypatch, MDT, (None, None), 1) as project,
        imgui_screen(),
    ):
        window = Gc16Window(project, monkeypatch)
        assert S.DALI_NOTHING_SAVED in window.settle()
        assert M.DALI_CHANNEL not in window.values
        assert project.dali_channel_data(project.devices[0], 1) is None


def test_no_plan_is_started_for_a_gateway_that_is_only_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with (
        _open(tmp_path, monkeypatch, ONLY_READ, (None, None)) as project,
        imgui_screen(),
    ):
        window = Gc16Window(project, monkeypatch)
        assert S.DALI_NOTHING_SAVED not in window.settle()
        assert project.dali_channels(project.devices[0]) == []
        assert project.dali_channel_data(project.devices[0]) is None
