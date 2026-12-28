"""The time control of a gc16 backup is edited in the form its known files show."""

from __future__ import annotations

import re
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from xknxeditor.app.plugin_blob_readers.dali_backup import (
    apply_edit,
    nested_leaves,
    read,
)
from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro import (
    GC16,
    GC16_FUNCTIONS,
    TEMPLATE_COLOURS,
    Edit,
    apply,
    document,
    template_functions,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.dali.configuration import (
    FUNCTIONS,
    color_bytes,
    template_command,
    templates_from_xml,
)

FIXTURES = (
    next(p for p in Path(__file__).parents if (p / "packages/dali").exists())
    / "packages/dali/tests/fixtures"
)
COLOUR = (FIXTURES / "mdt_dali_backup_ch0_colour.dat").read_bytes()  # ColourHSV
CHANNEL_2 = (FIXTURES / "mdt_dali_backup_ch1.dat").read_bytes()  # ColourTemp 1000
FILES = sorted(FIXTURES.glob("mdt_dali_backup_*.dat"))
GROUP, ECG = "Dali.DcaApp.Group", "Dali.DcaApp.ECG"
DEFAULT = {
    "func": "SetValue",
    "value": "0",
    "fadeIn": "VFadeIn0",
    "time": "00:00",
    "weekdays": "1111111",
}


def _slot(data: bytes, index: str) -> ET.Element:
    return document(data, GC16).findall("templates/Tpl")[int(index)]


def _commands(data: bytes, index: str = "1") -> list[dict[str, str]]:
    return [dict(c.attrib) for c in _slot(data, index).findall("Commands/TplCmd")]


def _edit(data: bytes, *edits: Edit, types: dict[int, int] | None = None) -> bytes:
    for edit in edits:
        data = apply(data, edit, GC16, types)
    templates_from_xml(document(data, GC16))  # the programming code takes it
    return data


def _with_ecg(groupindex: str, member: bool = False) -> bytes:
    """ECG 1 in the group given, and a member of template 1 if ``member``."""
    root = ET.fromstring(COLOUR.decode("utf-16-le"))
    root.findall("ecgs/*")[0].set("groupindex", groupindex)
    if member:
        parent = root.find("templates/Tpl/Members")
        assert parent is not None
        ET.SubElement(parent, "TplItem", itemtype=ECG, itemindex="0")
    return ET.tostring(root, encoding="unicode").encode("utf-16-le")


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_an_edit_changes_nothing_but_its_template(path: Path) -> None:
    before = path.read_bytes()
    after = _edit(
        before,
        Edit("templates", "4", "member", value="True", target="groups", index="7"),
        Edit("templates", "4", "add"),
    )
    old, new = before.decode("utf-16-le"), after.decode("utf-16-le")
    slot = re.search(r'<Tpl index="4".*?</Tpl>', old)
    assert slot is not None
    changed = (
        slot[0]
        .replace('isDirty="False"', 'isDirty="True"')
        .replace(
            "<Members />",
            f'<Members><TplItem itemtype="{GROUP}" itemindex="7" /></Members>',
        )
        .replace(
            "<Commands />",
            '<Commands><TplCmd func="SetValue" value="0" fadeIn="VFadeIn0" '
            'time="00:00" weekdays="1111111" /></Commands>',
        )
    )
    assert new == old.replace(slot[0], changed)


def test_the_unknown_is_kept() -> None:
    text = COLOUR.decode("utf-16-le").replace(
        '<TplCmd func="ColourHSV"',
        '<!-- kept --><New a="b" /><TplCmd x="y" func="ColourHSV"',
    )
    after = _edit(
        text.encode("utf-16-le"),
        Edit("templates", "0", "set", 0, "time", "07:15"),
        Edit("templates", "0", "add"),
        Edit("templates", "0", "sort_time"),
    ).decode("utf-16-le")
    assert '<!-- kept --><New a="b" />' in after and 'x="y" func="ColourHSV"' in after


def test_actions_are_inserted_copied_sorted_and_removed() -> None:
    data = _edit(
        COLOUR,
        Edit("templates", "1", "add"),
        Edit("templates", "1", "set", 0, "time", "20:00"),
        Edit("templates", "1", "copy", 0),
        Edit("templates", "1", "set", 1, "time", "06:30"),
        Edit("templates", "1", "set", 1, "weekdays", "0011111"),
        Edit("templates", "1", "insert", 1),
        Edit("templates", "1", "set", 1, "func", "ColourTemp"),
        Edit("templates", "1", "set", 1, "time", "21:00"),
    )
    morning = {**DEFAULT, "time": "06:30", "weekdays": "0011111"}
    evening = {**DEFAULT, "time": "20:00"}
    colour = {
        "func": "ColourTemp",
        "value": "3000",
        "fadeIn": "CFadeIn1",
        "time": "21:00",
        "weekdays": "1111111",
    }
    assert _commands(data) == [evening, colour, morning]
    # The fields stand in the order of the known files.
    assert {tuple(c) for c in _commands(data)} == {tuple(DEFAULT)}
    by_time = _edit(data, Edit("templates", "1", "sort_time"))
    assert _commands(by_time) == [morning, evening, colour]
    by_function = _edit(
        by_time,
        Edit("templates", "1", "set", 2, "time", "00:00"),
        Edit("templates", "1", "sort_function"),
    )
    assert [c["func"] for c in _commands(by_function)] == [
        "SetValue",
        "SetValue",
        "ColourTemp",
    ]
    assert len(_commands(_edit(data, Edit("templates", "1", "remove", 1)))) == 2
    assert _commands(_edit(data, Edit("templates", "1", "clear"))) == []


@pytest.mark.parametrize("func", GC16_FUNCTIONS)
def test_each_function_starts_with_a_value_that_can_be_programmed(func: str) -> None:
    data = _edit(COLOUR, Edit("templates", "0", "set", 0, "func", func))
    (command,) = _commands(data, "0")
    assert list(command) == list(DEFAULT)
    assert command["func"] == func and "." not in command["value"]
    item = _slot(data, "0").find("Commands/TplCmd")
    assert item is not None
    assert template_command(item).func == FUNCTIONS[func]


@pytest.mark.parametrize(
    ("func", "value", "expected"),
    [
        ("ColourRGBW", "1;2;3;4", bytes((1, 2, 3, 4))),
        ("ColourTemp", "2700", bytes((0x8C, 0x0A, 0, 0))),
        ("ColourXY", "0.5000;0.2500;1.0000", bytes((0x00, 0x80, 0x00, 0x40))),
        ("ColourHSV", "0.5000;1.0000;0.2000", bytes((128, 255, 51, 0))),
        ("ColourRGB", "255;128;7;0", bytes((255, 128, 7, 0))),
    ],
)
def test_a_saved_color_is_programmed_as_the_bytes_meant(
    func: str, value: str, expected: bytes
) -> None:
    data = _edit(
        COLOUR,
        Edit("templates", "1", "add"),
        Edit("templates", "1", "set", 0, "func", func),
        Edit("templates", "1", "set", 0, "value", value),
    )
    (command,) = _commands(data)
    assert command["value"] == value.replace(".", ",")
    assert color_bytes(int(TEMPLATE_COLOURS[func]), command["value"]) == expected


@pytest.mark.parametrize("typed", ["0.4000;0.3300;1.0000", "0,4000;0,3300;1,0000"])
@pytest.mark.parametrize("stored", [",", "."])
def test_a_changed_color_keeps_its_separator(typed: str, stored: str) -> None:
    old = "0,0000;1,0000;1,0000"
    text = COLOUR.decode("utf-16-le")
    assert old in text
    data = text.replace(old, old.replace(",", stored)).encode("utf-16-le")
    after = _edit(data, Edit("templates", "0", "set", 0, "value", typed))
    assert _commands(after, "0")[0]["value"] == typed.replace(".", ",").replace(
        ",", stored
    )
    same = Edit("templates", "0", "set", 0, "value", "0.0000;1.0000;1.0000")
    assert apply(data, same, GC16) == data


def test_only_the_colors_of_the_members_are_offered() -> None:
    root = document(COLOUR, GC16)
    first, second = root.findall("templates/Tpl")[:2]  # members: groups 1 to 3; none
    levels = {"SetValue", "SetMinValue", "SetMaxValue", "SetMaxOnValue"}
    primary = {"ColourRGB", "ColourRGBW", "ColourHSV"}

    def offered(slot: ET.Element, types: dict[int, int] | None) -> set[str]:
        return set(template_functions(root, slot, GC16, types))

    everything = levels | primary | {"ColourTemp", "ColourXY"}
    assert offered(second, {0: 4}) == everything
    assert offered(first, None) == offered(first, {0: 4, 1: 4}) == everything
    assert offered(first, {0: 4, 1: 0, 2: 6}) == {*levels, "ColourTemp", *primary}
    assert offered(first, {0: 0, 1: 0, 2: 0}) == levels
    # RGBW, RGB, HSV and HSVW mix the primary colors, alone and with a color temperature.
    for kind in (6, 7, 8, 9):
        assert offered(first, {0: kind, 1: 0, 2: 0}) == levels | primary
    for kind in (10, 11, 12, 13):
        with_kelvin = {*levels, "ColourTemp", *primary}
        assert offered(first, {0: kind, 1: 0, 2: 0}) == with_kelvin
    assert offered(first, {0: 4, 1: 5, 2: 0}) == {*levels, "ColourTemp", "ColourXY"}


def test_the_color_the_app_saved_can_be_planned_anew() -> None:
    types = {0: 6, 1: 5, 2: 6}  # RGBW and XY, as in the scenes of the file
    data = _edit(
        COLOUR,
        Edit("templates", "0", "add"),
        Edit("templates", "0", "set", 1, "func", "ColourHSV"),
        types=types,
    )
    saved, planned = _commands(data, "0")
    assert planned["func"] == saved["func"] == "ColourHSV"


@pytest.mark.parametrize(
    ("func", "value", "changed", "message"),
    [
        ("CallScene", "3", "5", S.E64_UNSUPPORTED_OPERATION),
        (
            "ColourHSVW",
            "0,5000;1,0000;0,2000;9",
            "0,2500;1,0000;0,2000;9",
            S.E64_INVALID_COLOR,
        ),
    ],
)
def test_an_action_the_manual_does_not_name_is_only_kept(
    func: str, value: str, changed: str, message: str
) -> None:
    for types in (None, {0: 9, 1: 9, 2: 9}):
        with pytest.raises(ValueError, match=re.escape(message)):
            apply(COLOUR, Edit("templates", "0", "set", 0, "func", func), GC16, types)
    root = ET.fromstring(COLOUR.decode("utf-16-le"))
    command = root.find("templates/Tpl/Commands/TplCmd")
    assert command is not None
    command.set("func", func)
    command.set("value", value)
    command.set("fadeIn", "VFadeIn0" if func == "CallScene" else "CFadeIn1")
    data = ET.tostring(root, encoding="unicode").encode("utf-16-le")
    after = _edit(
        data,
        Edit("templates", "0", "set", 0, "func", func),
        Edit("templates", "0", "set", 0, "time", "08:00"),
    )
    (kept,) = _commands(after, "0")
    assert (kept["func"], kept["value"], kept["time"]) == (func, value, "08:00")
    after = _edit(after, Edit("templates", "0", "set", 0, "value", changed))
    assert _commands(after, "0")[0]["value"] == changed
    # The list of all data shows it, too.
    (row,) = [
        p
        for section in read(data)
        for p in section.parameters
        if p.label.endswith(": Function")
    ]
    assert func in {key for key, _ in row.choices}


def test_a_color_no_member_has_is_refused() -> None:
    types = {0: 4, 1: 4, 2: 0}
    with pytest.raises(ValueError, match=re.escape(S.E64_INVALID_COLOR)):
        apply(COLOUR, Edit("templates", "0", "set", 0, "func", "ColourXY"), GC16, types)
    after = _edit(
        COLOUR, Edit("templates", "0", "set", 0, "func", "ColourTemp"), types=types
    )
    assert _commands(after, "0")[0]["value"] == "3000"
    # What is there stays, also when the members cannot do it any more.
    after = _edit(
        COLOUR, Edit("templates", "0", "set", 0, "time", "08:00"), types=types
    )
    assert _commands(after, "0")[0]["func"] == "ColourHSV"


def test_the_color_type_of_a_single_ecg_counts() -> None:
    data = _edit(
        _with_ecg("16"),
        Edit("templates", "1", "member", value="True", target="ecgs", index="0"),
    )
    slot = _slot(data, "1")
    functions = template_functions(document(data, GC16), slot, GC16, {0: 4, 16: 5})
    assert [f for f in functions if f in TEMPLATE_COLOURS] == ["ColourXY"]


@pytest.mark.parametrize("group", ["16", "255"])
def test_an_ecg_in_no_group_can_be_a_member(group: str) -> None:
    add = Edit("templates", "1", "member", value="True", target="ecgs", index="0")
    data = _edit(_with_ecg(group), add)
    (member,) = _slot(data, "1").findall("Members/TplItem")
    assert dict(member.attrib) == {"itemtype": ECG, "itemindex": "0"}
    assert apply(data, add, GC16) == data
    removed = _edit(
        data, Edit("templates", "1", "member", value="False", target="ecgs", index="0")
    )
    assert not _slot(removed, "1").findall("Members/TplItem")


def test_an_ecg_of_a_group_can_only_be_taken_out() -> None:
    add = Edit("templates", "1", "member", value="True", target="ecgs", index="0")
    with pytest.raises(ValueError, match=re.escape(S.E64_INVALID_SELECTION)):
        apply(_with_ecg("2"), add, GC16)
    data = _with_ecg("2", member=True)
    kept = apply(data, Edit("templates", "0", "add"), GC16)
    assert len(_slot(kept, "0").findall("Members/TplItem")) == 4
    remove = Edit("templates", "0", "member", value="False", target="ecgs", index="0")
    assert len(_slot(_edit(data, remove), "0").findall("Members/TplItem")) == 3


def test_a_name_is_kept_as_an_empty_text_when_it_is_deleted() -> None:
    named = _edit(COLOUR, Edit("templates", "1", "description", value="ä" * 20))
    assert _slot(named, "1").get("description") == "ä" * 20
    emptied = _edit(named, Edit("templates", "1", "header", field="description"))
    assert (
        '<Tpl index="1" mode="Enabled" isDirty="True" isOverwritable="False" '
        'description=""><Members /><Commands /></Tpl>'
    ) in emptied.decode("utf-16-le")


def test_a_longer_name_that_is_there_is_kept() -> None:
    data = CHANNEL_2.decode("utf-16-le")
    old = 'isOverwritable="False" description=""'
    data = data.replace(old, old.replace('""', f'"{"x" * 40}"'), 1).encode("utf-16-le")
    after = _edit(
        data, Edit("templates", "0", "header", field="mode", value="Controlled")
    )
    assert _slot(after, "0").get("description") == "x" * 40
    assert _slot(after, "0").get("mode") == "Controlled"


def test_the_actions_of_a_channel_are_limited() -> None:
    root = ET.fromstring(COLOUR.decode("utf-16-le"))
    parent = root.findall("templates/Tpl/Commands")[5]
    for _ in range(298):
        ET.SubElement(parent, "TplCmd", DEFAULT)
    data = ET.tostring(root, encoding="unicode").encode("utf-16-le")
    full = _edit(data, Edit("templates", "1", "add"))
    for edit in (
        Edit("templates", "2", "add"),
        Edit("templates", "0", "copy", 0),
        Edit("templates", "0", "insert", 0),
    ):
        with pytest.raises(ValueError, match=re.escape(S.E64_COMMAND_LIMIT)):
            apply(full, edit, GC16)


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (
            Edit("templates", "0", "header", field="resetOnMidnight", value="False"),
            S.E64_UNSUPPORTED_OPERATION,
        ),
        (
            Edit("templates", "0", "set", 0, "scaleMode", "ScaleNormal"),
            S.E64_UNSUPPORTED_OPERATION,
        ),
        (
            Edit("templates", "0", "set", 0, "func", "CallEffect"),
            S.E64_UNSUPPORTED_OPERATION,
        ),
        (Edit("templates", "0", "set", 0, "func", "None"), S.E64_UNSUPPORTED_OPERATION),
        (
            Edit("templates", "0", "import", value="<Tpl />"),
            S.E64_UNSUPPORTED_OPERATION,
        ),
        (Edit("templates", "0", "set", 0, "value", "50"), S.E64_INVALID_COLOR),
        (Edit("templates", "0", "set", 0, "time", "24:00"), S.E64_TIME_FORMAT),
        (Edit("templates", "0", "set", 0, "weekdays", "111"), S.E64_WEEKDAYS_FORMAT),
        (Edit("templates", "0", "set", 0, "fadeIn", "VFadeIn1"), S.E64_INVALID_VALUE),
        (
            Edit("templates", "0", "header", field="mode", value="On"),
            S.E64_INVALID_VALUE,
        ),
        (
            Edit("templates", "0", "description", value="x" * 21),
            S.E64_DESCRIPTION_LIMIT.format(maximum=20),
        ),
        (
            Edit("templates", "0", "member", value="True", target="groups", index="16"),
            S.E64_INVALID_SELECTION,
        ),
        (Edit("templates", "0", "remove", 1), S.E64_INVALID_SELECTION),
    ],
)
def test_what_the_format_does_not_allow_is_refused(edit: Edit, message: str) -> None:
    with pytest.raises(ValueError, match=re.escape(message)):
        apply(COLOUR, edit, GC16)


def test_the_list_of_all_data_uses_the_same_checks() -> None:
    slot = "dali_backup:DaliGC16-Backup-Store:templates:0:"
    root = ET.fromstring(COLOUR.decode("utf-16-le"))
    template = root.find("templates/Tpl")
    command = root.find("templates/Tpl/Commands/TplCmd")
    assert template is not None and command is not None
    leaf = f"{slot}leaf:{nested_leaves(template).index(command)}:"
    # The value goes with the function, so that both fit.
    after = apply_edit(COLOUR, leaf + "func", "SetMaxOnValue")
    assert _commands(after, "0") == [
        {**DEFAULT, "func": "SetMaxOnValue", "value": "100"}
    ]
    for ref, value, message in (
        (leaf + "time", "7:00", S.E64_TIME_FORMAT),
        (leaf + "value", "50", S.E64_INVALID_COLOR),
        (slot + "description", "x" * 21, S.E64_DESCRIPTION_LIMIT.format(maximum=20)),
    ):
        with pytest.raises(ValueError, match=re.escape(message)):
            apply_edit(COLOUR, ref, value)
    with pytest.raises(ValueError, match=re.escape(S.E64_INVALID_COLOR)):
        apply_edit(COLOUR, leaf + "func", "ColourXY", colour_types={0: 4, 1: 4, 2: 4})
    (row,) = [
        p
        for section in read(COLOUR)
        for p in section.parameters
        if p.label.endswith(": Function")
    ]
    assert {key for key, _ in row.choices} == set(GC16_FUNCTIONS)
