"""The scenes of a gc16 backup are edited in the form its known files show."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from xknxeditor.app.plugin_blob_readers.dali_backup import apply_edit, read
from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro import (
    E64PRO,
    GC16,
    Edit,
    apply,
    colour_modes,
    document,
    group_colours,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.dali.configuration import color_bytes, scenes_from_xml

FIXTURES = (
    next(p for p in Path(__file__).parents if (p / "packages/dali").exists())
    / "packages/dali/tests/fixtures"
)
COLOUR = (FIXTURES / "mdt_dali_backup_ch0_colour.dat").read_bytes()
CHANNEL_2 = (FIXTURES / "mdt_dali_backup_ch1.dat").read_bytes()
FILES = sorted(FIXTURES.glob("mdt_dali_backup_*.dat"))
# RGBW, color temperature, XY, HSV, RGB, none, color temperature with RGBW, and HSVW.
TYPES = {0: 6, 1: 4, 2: 5, 3: 8, 4: 7, 5: 0, 6: 10, 7: 9}


def _edit(
    data: bytes, edit: Edit, types: dict[int, int] | None = TYPES
) -> tuple[bytes, list[dict[str, str]]]:
    after = apply(data, edit, GC16, types)
    slot = document(after, GC16).findall("scenes/Scene")[int(edit.slot)]
    return after, [dict(item.attrib) for item in slot]


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_an_edit_changes_nothing_but_its_scene(path: Path) -> None:
    before = path.read_bytes()
    after = apply(before, Edit("scenes", "4", "add", target="groups", index="7"), GC16)
    old, new = before.decode("utf-16-le"), after.decode("utf-16-le")
    entry = (
        '<SceneItem itemtype="Dali.DcaApp.Group" itemindex="7" value="0" setting="0" />'
    )
    scene = '<Scene index="4" isDirty="False" fadeTime="0" knxScene="5" />'
    assert old.count(scene) == 1
    changed = scene.replace("False", "True").replace(" />", f">{entry}</Scene>")
    assert new == old.replace(scene, changed)


def test_the_unknown_is_kept() -> None:
    text = COLOUR.decode("utf-16-le")
    text = text.replace("<scenes>", '<scenes future="1"><!-- kept --><New a="b" />')
    text = text.replace(
        'setting="0" color-type="8"', 'setting="0" x="y" color-type="8"'
    )
    after, _ = _edit(text.encode("utf-16-le"), Edit("scenes", "0", "remove", 1))
    out = after.decode("utf-16-le")
    assert '<scenes future="1"><!-- kept --><New a="b" />' in out
    assert 'setting="0" x="y" color-type="8"' in out


@pytest.mark.parametrize(
    ("group", "colour"),
    [
        ("0", {"color-type": "8", "color": "0;0;0;0"}),
        ("1", {"color-type": "2", "color": "3000"}),
        ("2", {"color-type": "1", "color": "0,3300;0,3300;1,0000"}),
        ("3", {"color-type": "16", "color": "0,0000;0,0000;0,0000"}),
        ("4", {"color-type": "4", "color": "0;0;0;0"}),
        ("7", {"color-type": "32", "color": "0,0000;0,0000;0,0000;0"}),
        ("5", {}),
        ("6", {}),  # color temperature and RGBW together
    ],
)
def test_a_new_group_gets_the_color_its_parameters_allow(
    group: str, colour: dict[str, str]
) -> None:
    after, items = _edit(
        COLOUR, Edit("scenes", "1", "add", target="groups", index=group)
    )
    expected = {
        "itemtype": "Dali.DcaApp.Group",
        "itemindex": group,
        "value": "0",
        "setting": "0",
        **colour,
    }
    assert items == [expected]
    assert list(items[0]) == list(expected)
    # The programming code reads it.
    assert len(scenes_from_xml(document(after, GC16))[1].values) == 1


def test_without_a_known_type_a_group_keeps_to_the_colors_it_has() -> None:
    root = document(COLOUR, GC16)
    item = ET.Element("SceneItem", itemtype="Dali.DcaApp.Group", itemindex="2")
    assert colour_modes(root, item, GC16) == ("1",)
    assert colour_modes(root, item, GC16, {0: 6}) == ("1",)
    assert colour_modes(root, item, GC16, {2: 0}) == ()
    item.set("itemindex", "9")
    assert colour_modes(root, item, GC16) == ()
    item.set("itemindex", "16")  # no such group
    assert colour_modes(root, item, GC16, {16: 4}) == ()
    item.set("itemtype", "Dali.DcaApp.ECG")
    item.set("itemindex", "1")
    assert colour_modes(root, item, GC16, {1: 4, 17: 5}) == ("1",)


@pytest.mark.parametrize(
    ("group", "mode", "value", "expected"),
    [
        ("0", "8", "1;2;3;4", bytes((1, 2, 3, 4))),
        ("1", "2", "2700", bytes((0x8C, 0x0A, 0, 0))),
        ("2", "1", "0.5000;0.2500;1.0000", bytes((0x00, 0x80, 0x00, 0x40))),
        ("3", "16", "0.5000;1.0000;0.2000", bytes((128, 255, 51, 0))),
        ("4", "4", "255;128;7;0", bytes((255, 128, 7, 0))),
        ("7", "32", "0.5000;1.0000;0.2000;9", bytes((128, 255, 51, 9))),
    ],
)
def test_a_saved_color_is_programmed_as_the_bytes_meant(
    group: str, mode: str, value: str, expected: bytes
) -> None:
    after, _ = _edit(COLOUR, Edit("scenes", "1", "add", target="groups", index=group))
    _, items = _edit(after, Edit("scenes", "1", "colour", 0, mode, value))
    assert items[0]["color"] == value.replace(".", ",")
    assert color_bytes(int(items[0]["color-type"]), items[0]["color"]) == expected


def test_a_color_kept_as_bytes_does_not_make_rgbw_offered() -> None:
    # A scene read from a gateway whose color type was not known then has the type 8.
    root = document(COLOUR, GC16)
    assert group_colours(root, "0", GC16, None) == ("8",)
    assert group_colours(root, "0", GC16, {0: 8}) == ("16",)
    _, items = _edit(
        COLOUR, Edit("scenes", "0", "colour", 0, "16", "0.5000;1.0000;1.0000"), {0: 8}
    )
    assert items[0]["color-type"] == "16"


def test_the_name_typed_in_the_window_is_the_same_edit() -> None:
    header = Edit("scenes", "1", "header", field="description", value="Cinema")
    named = apply(COLOUR, header, GC16)
    assert named == apply(
        COLOUR, Edit("scenes", "1", "description", value="Cinema"), GC16
    )
    emptied = apply(
        named, Edit("scenes", "1", "header", field="description"), GC16
    ).decode("utf-16-le")
    assert '<Scene index="1" isDirty="True" fadeTime="0"' in emptied


def test_the_list_of_all_data_keeps_a_color_that_fits_its_type() -> None:
    ref = "dali_backup:DaliGC16-Backup-Store:scenes:0:leaf:1:"
    data = apply_edit(COLOUR, ref + "color", "0.4000;0.3300;1.0000")
    assert 'color="0,4000;0,3300;1,0000"' in data.decode("utf-16-le")
    for value in ("1;2;3;4", "2000", "red"):
        with pytest.raises(ValueError, match=re.escape(S.E64_INVALID_COLOR)):
            apply_edit(COLOUR, ref + "color", value)
    with pytest.raises(ValueError, match=re.escape(S.E64_UNSUPPORTED_OPERATION)):
        apply_edit(COLOUR, ref + "setting", "1")
    rows = [p for section in read(COLOUR) for p in section.parameters]
    settings = [p for p in rows if p.label.endswith(": Setting")]
    assert settings and not any(p.writable for p in settings)


SCENE_REF = "dali_backup:DaliGC16-Backup-Store:scenes:0:"


@pytest.mark.parametrize(
    ("field", "edit", "values", "limits"),
    [
        (
            "leaf:0:value",
            Edit("scenes", "0", "set", 0, "value"),
            ("101", "150", "-1", "abc", "", "5.5"),
            (0, 100),
        ),
        (
            "knxScene",
            Edit("scenes", "0", "header", field="knxScene"),
            ("0", "65", "99", "abc", ""),
            (1, 64),
        ),
    ],
)
def test_the_list_of_all_data_takes_only_numbers_in_range(
    field: str, edit: Edit, values: tuple[str, ...], limits: tuple[int, int]
) -> None:
    minimum, maximum = limits
    message = S.E64_NUMBER_RANGE.format(minimum=minimum, maximum=maximum)
    for value in values:
        with pytest.raises(ValueError, match=re.escape(message)):
            apply_edit(COLOUR, SCENE_REF + field, value)
    # Neither limit is stored yet, so that both are a change.
    clean = apply(COLOUR, replace(edit, value="7"), GC16).replace(
        'isDirty="True"'.encode("utf-16-le"), 'isDirty="False"'.encode("utf-16-le")
    )
    for limit in limits:
        changed = apply_edit(clean, SCENE_REF + field, str(limit))
        assert changed == apply(clean, replace(edit, value=str(limit)), GC16)
        scene = document(changed, GC16).findall("scenes/Scene")[0]
        element = scene[0] if ":" in field else scene
        assert element.get(edit.field) == str(limit)
        assert scene.get("isDirty") == "True"
        scenes_from_xml(document(changed, GC16))


def test_the_list_of_all_data_takes_only_known_fade_times() -> None:
    edit = Edit("scenes", "0", "header", field="fadeTime", value="9")
    changed = apply_edit(COLOUR, SCENE_REF + "fadeTime", "9")
    assert changed == apply(COLOUR, edit, GC16) != COLOUR
    for value in ("10", "abc", ""):
        with pytest.raises(ValueError, match=re.escape(S.E64_INVALID_VALUE)):
            apply_edit(COLOUR, SCENE_REF + "fadeTime", value)


def test_a_number_out_of_range_that_is_there_is_kept() -> None:
    text = COLOUR.decode("utf-16-le")
    scene = re.search(r'<Scene index="0"[^>]*>', text)
    assert scene is not None
    odd = re.sub(r'knxScene="[0-9]+"', 'knxScene="99"', scene[0])
    data = text.replace(scene[0], odd).encode("utf-16-le")
    assert apply_edit(data, SCENE_REF + "knxScene", "99") is data
    assert 'knxScene="99"' in apply_edit(data, SCENE_REF + "fadeTime", "9").decode(
        "utf-16-le"
    )


@pytest.mark.parametrize("typed", ["0.4000;0.3300;1.0000", "0,4000;0,3300;1,0000"])
@pytest.mark.parametrize("stored", [",", "."])
def test_a_changed_color_keeps_its_separator(typed: str, stored: str) -> None:
    text = COLOUR.decode("utf-16-le")
    old = "0,3300;0,3300;1,0000"
    data = text.replace(old, old.replace(",", stored)).encode("utf-16-le")
    _, items = _edit(data, Edit("scenes", "0", "set", 1, "color", typed))
    assert items[1]["color"] == "0,4000;0,3300;1,0000".replace(",", stored)
    same = Edit("scenes", "0", "set", 1, "color", "0.3300;0.3300;1.0000")
    assert apply(data, same, GC16, TYPES) == data


def test_a_new_color_takes_the_separator_used_in_the_data() -> None:
    add = Edit("scenes", "1", "add", target="groups", index="2")
    text = COLOUR.decode("utf-16-le")
    scene = 'color="0,3300;0,3300;1,0000"'
    points = text.replace(scene, scene.replace(",", ".")).replace(
        'value="0,0000;1,0000;1,0000"', 'value="0.0000;1.0000;1.0000"'
    )
    _, items = _edit(points.encode("utf-16-le"), add)
    assert items[0]["color"] == "0.3300;0.3300;1.0000"
    _, items = _edit(CHANNEL_2, add)  # no decimals in this file
    assert items[0]["color"] == "0,3300;0,3300;1,0000"


def test_type_and_value_change_together() -> None:
    types = {**TYPES, 0: 4}
    after, items = _edit(COLOUR, Edit("scenes", "0", "colour", 0, "2", "2700"), types)
    assert items[0] == {
        "itemtype": "Dali.DcaApp.Group",
        "itemindex": "0",
        "value": "0",
        "setting": "0",
        "color-type": "2",
        "color": "2700",
    }
    # A value of the type before does not fit any more.
    with pytest.raises(ValueError):
        apply(after, Edit("scenes", "0", "set", 0, "color", "1;2;3;4"), GC16, types)
    # Neither does a type the group does not have by its parameters.
    with pytest.raises(ValueError, match=re.escape(S.E64_INVALID_COLOR)):
        apply(after, Edit("scenes", "0", "colour", 0, "8", "1;2;3;4"), GC16, types)


@pytest.mark.parametrize("setting", ["1", "2", "3"])
def test_the_flags_are_kept(setting: str) -> None:
    text = COLOUR.decode("utf-16-le").replace(
        'setting="0" color-type="8"', f'setting="{setting}" color-type="8"'
    )
    _, items = _edit(
        text.encode("utf-16-le"), Edit("scenes", "0", "set", 0, "value", "40")
    )
    assert (items[0]["value"], items[0]["setting"]) == ("40", setting)
    _, items = _edit(
        text.encode("utf-16-le"), Edit("scenes", "0", "set", 0, "color", "1;2;3;4")
    )
    assert (items[0]["color"], items[0]["setting"]) == ("1;2;3;4", setting)


def test_a_color_beside_a_temperature_is_not_changed() -> None:
    text = COLOUR.decode("utf-16-le").replace(
        'setting="0" color-type="8"', 'setting="4" color-type="8"'
    )
    edit = Edit("scenes", "0", "set", 0, "color", "1;2;3;4")
    with pytest.raises(ValueError, match=re.escape(S.E64_UNSUPPORTED_OPERATION)):
        apply(text.encode("utf-16-le"), edit, GC16, TYPES)


def test_an_ecg_in_a_scene_can_be_kept_changed_and_removed_but_not_added() -> None:
    text = COLOUR.decode("utf-16-le").replace(
        'Dali.DcaApp.Group" itemindex="2" value', 'Dali.DcaApp.ECG" itemindex="2" value'
    )
    data = text.encode("utf-16-le")
    _, items = _edit(data, Edit("scenes", "0", "set", 1, "value", "30"))
    assert (items[1]["itemtype"], items[1]["value"]) == ("Dali.DcaApp.ECG", "30")
    _, items = _edit(data, Edit("scenes", "0", "remove", 1))
    assert len(items) == 1
    with pytest.raises(ValueError, match=re.escape(S.E64_INVALID_SELECTION)):
        apply(data, Edit("scenes", "0", "add", target="ecgs", index="5"), GC16)


def test_the_name_of_a_scene_is_where_the_app_writes_it() -> None:
    named = apply(COLOUR, Edit("scenes", "1", "description", value="Cinema"), GC16)
    assert (
        '<Scene index="1" description="Cinema" isDirty="True" fadeTime="0" knxScene="2" />'
        in named.decode("utf-16-le")
    )
    emptied = apply(named, Edit("scenes", "1", "description"), GC16)
    assert (
        '<Scene index="1" isDirty="True" fadeTime="0" knxScene="2" />'
        in emptied.decode("utf-16-le")
    )


NAME_REF = "dali_backup:DaliGC16-Backup-Store:scenes:1:description"


def _named(data: bytes, name: str) -> bytes:
    text = data.decode("utf-16-le")
    assert text.count('<Scene index="1" ') == 1
    return text.replace(
        '<Scene index="1" ', f'<Scene index="1" description="{name}" '
    ).encode("utf-16-le")


@pytest.mark.parametrize("name", ["x" * 20, "ä" * 20])
def test_a_scene_can_have_a_name_of_20_characters(name: str) -> None:
    for data in (
        apply(COLOUR, Edit("scenes", "1", "description", value=name), GC16),
        apply_edit(COLOUR, NAME_REF, name),
    ):
        scene = document(data, GC16).findall("scenes/Scene")[1]
        assert scene.get("description") == name


def test_a_longer_name_of_a_scene_is_refused_with_the_limit() -> None:
    message = re.escape(S.E64_DESCRIPTION_LIMIT.format(maximum=20))
    name = "x" * 21
    for edit in (
        Edit("scenes", "1", "description", value=name),
        Edit("scenes", "1", "header", field="description", value=name),
    ):
        with pytest.raises(ValueError, match=message):
            apply(COLOUR, edit, GC16)
    with pytest.raises(ValueError, match=message):
        apply_edit(COLOUR, NAME_REF, name)


def test_a_longer_name_that_is_there_is_kept() -> None:
    name = "x" * 40
    data = _named(COLOUR, name)
    assert apply(data, Edit("scenes", "1", "description", value=name), GC16) == data
    assert apply_edit(data, NAME_REF, name) == data
    edits = (
        Edit("scenes", "1", "header", field="knxScene", value="9"),
        Edit("scenes", "1", "add", target="groups", index="7"),
    )
    for edit in edits:
        changed = apply(data, edit, GC16)
        assert changed != data
        scene = document(changed, GC16).findall("scenes/Scene")[1]
        assert scene.get("description") == name
    changed = apply_edit(data, NAME_REF.replace("description", "knxScene"), "9")
    assert f'description="{name}"' in changed.decode("utf-16-le")


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (
            Edit("scenes", "0", "add", target="groups", index="0"),
            S.E64_DUPLICATE_TARGET,
        ),
        (
            Edit("scenes", "0", "add", target="groups", index="16"),
            S.E64_INVALID_SELECTION,
        ),
        (
            Edit("scenes", "16", "add", target="groups", index="0"),
            S.E64_INVALID_SELECTION,
        ),
        (Edit("scenes", "0", "remove", 2), S.E64_INVALID_SELECTION),
        (
            Edit("scenes", "0", "set", 0, "value", "101"),
            S.E64_NUMBER_RANGE.format(minimum=0, maximum=100),
        ),
        (
            Edit("scenes", "0", "header", field="knxScene", value="65"),
            S.E64_NUMBER_RANGE.format(minimum=1, maximum=64),
        ),
        (
            Edit("scenes", "0", "header", field="fadeTime", value="1"),
            S.E64_INVALID_VALUE,
        ),
        (Edit("scenes", "0", "set", 0, "setting", "1"), S.E64_UNSUPPORTED_OPERATION),
        (
            Edit("scenes", "0", "set", 0, "keepValue", "True"),
            S.E64_UNSUPPORTED_OPERATION,
        ),
        (Edit("scenes", "0", "import", value="<Scene />"), S.E64_UNSUPPORTED_OPERATION),
        (Edit("effects", "0", "add"), S.E64_UNSUPPORTED_OPERATION),
    ],
)
def test_what_the_format_does_not_allow_is_refused(edit: Edit, message: str) -> None:
    with pytest.raises(ValueError, match=re.escape(message)):
        apply(COLOUR, edit, GC16, TYPES)


def test_a_backup_is_read_only_in_its_own_format() -> None:
    e64 = (FIXTURES / "ipas_e64pro_backup.dat").read_bytes()
    for data, fmt in ((COLOUR, E64PRO), (e64, GC16)):
        with pytest.raises(ValueError, match=re.escape(S.E64_INVALID_CONFIGURATION)):
            document(data, fmt)
