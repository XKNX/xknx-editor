"""Timer and clock edits preserve packed values, dependent fields and bounds."""

from pathlib import Path
from uuid import UUID

import pytest

from packages.vendor.tests.rcp_fixtures import local_raw_projects
from packages.vendor.tests.test_rcp_defaults import product_database
from xknxeditor.vendor.rcp.compiler import compile_project
from xknxeditor.vendor.rcp.defaults import create_project
from xknxeditor.vendor.rcp.edit import Editor
from xknxeditor.vendor.rcp.pdb import read_database
from xknxeditor.vendor.rcp.pdb.model import Case, Definition, Expression, Method
from xknxeditor.vendor.rcp.project import Project
from xknxeditor.vendor.rcp.timing import (
    clock_text,
    parse_clock,
    parse_duration,
    quantize_duration,
)


def timing_database():
    database = product_database()
    prefix = "BJE.RCP.ProductDatabase."

    def add(name, base, kind="parameter", **fields):
        full = prefix + name
        fields = {
            "ItemID": Expression(
                "guid", (str(UUID(int=100 + len(database.definitions))),)
            ),
            **fields,
        }
        definition = Definition(
            full, "BJE.pp.ProductData." + base, kind, full.rsplit("+", 1)[0]
        )
        definition.fields = fields
        definition.methods["Create"] = Method(
            "Create",
            1,
            (),
            (Case((), Expression("instance", (full, tuple(fields.items())))),),
            (),
        )
        database.definitions[full] = definition

    add(
        "Unused+Delay",
        "Timer",
        Type=14,
        Init=258,
        Mask=65535,
        Size=2,
        Text="Delay",
        Visible=1,
        Range="Delay+Range",
        Factor="Delay+Factor",
        Variable="Duration",
    )
    add(
        "Unused+Delay+Range",
        "Parameter",
        Type=8,
        Init=1,
        Mask=255,
        Size=1,
        Variable="Ranges",
    )
    add(
        "Unused+Delay+Factor",
        "Parameter",
        Type=10,
        Init=2,
        Mask=255,
        Size=1,
        Variable="Factor",
    )
    add(
        "Unused+Clock",
        "Parameter",
        Type=17,
        Init=0,
        Mask=65535,
        Size=2,
        Text="Clock",
        Visible=1,
    )
    add(
        "Unused+Duration",
        "Variable_Timer",
        "variable",
        Min=0,
        Max=25_000_000,
        Step=1000,
        Format="%8.3tus",
    )
    add(
        "Unused+Ranges",
        "Variable_Enum",
        "variable",
        Options=((0, "Off"), (100_000, "Short"), (1_000_000, "Long")),
    )
    add("Unused+Factor", "Variable_UnSigned", "variable", Min=1, Max=25)
    add(
        "Unused+Text",
        "Parameter",
        Type=11,
        Init=0,
        Mask=0,
        Size=13,
        Text="Text",
        Visible=1,
        Variable="TextBounds",
    )
    add("Unused+TextBounds", "Variable_String", "variable", Init="", Length=13)
    for definition in database.definitions.values():
        definition.children = tuple(
            d.type_name
            for d in database.definitions.values()
            if d.parent == definition.type_name
        )
    return database


def test_duration_uses_largest_fitting_factor_and_later_tie():
    assert quantize_duration(12_500_000, (0, 100_000, 1_000_000), 1, 25) == (2, 12)
    assert quantize_duration(500_000, (0, 100_000, 100_000), 1, 25) == (2, 5)
    assert quantize_duration(0, (0, 100_000), 1, 25) == (0, 0)
    with pytest.raises(ValueError, match="cannot be represented"):
        quantize_duration(1, (100_000,), 1, 25)


@pytest.mark.parametrize("value", ["nan", "inf", "-1 s", "0.0000001", "00:30"])
def test_duration_rejects_invalid_values(value):
    with pytest.raises(ValueError, match="Duration"):
        parse_duration(value)


@pytest.mark.parametrize("value", ["24:00", "12:60", "12:256", "-1:01", "1", "12.30"])
def test_clock_rejects_invalid_values(value):
    with pytest.raises(ValueError, match="Clock"):
        parse_clock(value)


def test_timer_and_clock_edit_round_trip_updates_hidden_components():
    database = timing_database()
    project = create_project(database, 7)
    editor = Editor(project, database)
    channel = editor.channel("Device+Channel")
    assert editor.field(channel, "Delay").value == "0.2 s"
    assert editor.field(channel, "Clock").value == "00:00"
    editor.apply(
        [
            {
                "action": "parameter",
                "channel": "Device+Channel",
                "parameter": "Delay",
                "value": "12.5 s",
            },
            {
                "action": "parameter",
                "channel": "Device+Channel",
                "parameter": "Clock",
                "value": "23:59",
            },
        ]
    )
    reloaded = Editor(Project(project.stream()), database)
    channel = reloaded.channel("Device+Channel")
    assert reloaded.field(channel, "Delay").value == "12 s"
    assert reloaded.field(channel, "Delay+Range").value == "2"
    assert reloaded.field(channel, "Delay+Factor").value == "12"
    assert reloaded.field(channel, "Clock").value == "23:59"
    assert parse_clock("23:59") == 0x173B
    assert clock_text(0x173B) == "23:59"
    with pytest.raises(ValueError, match="allowed range"):
        reloaded.apply(
            [
                {
                    "action": "parameter",
                    "channel": "Device+Channel",
                    "parameter": "Delay",
                    "value": "26 s",
                }
            ]
        )


def test_text_capacity_reserves_terminator_and_unicode_character_budget():
    database = timing_database()
    project = create_project(database, 7)
    editor = Editor(project, database)

    def change(value):
        editor.apply(
            [
                {
                    "action": "parameter",
                    "channel": "Device+Channel",
                    "parameter": "Text",
                    "value": value,
                }
            ]
        )

    change("Äößx")
    assert editor.field(editor.channel("Device+Channel"), "Text").value == "Äößx"
    with pytest.raises(ValueError, match="allowed length"):
        change("abcde")


@pytest.mark.parametrize("family", ["6136", "6936"])
def test_optional_original_timer_and_matrix_edit_compiles(family):
    root = next(p for p in Path(__file__).parents if (p / "apps").exists())
    sources = local_raw_projects(f"PDB_{family}_100C_102")
    databases = tuple(root.glob(f".*/rcp/bin/PDB_{family}_100C_102.dll"))
    if not sources or not databases:
        pytest.skip("Local panel inputs are absent")
    database = read_database(databases[0])
    original = Project(sources[0].read_bytes())
    editor = Editor(original, database)
    timer_channel = next(
        editor.text(c, "typeName")
        for d in editor.devices()
        for c in editor.tree(d, "prjChannels")
        if editor.context(c)[1].type_name.endswith(".App_BasicSettingsMacro")
    )
    editor.apply(
        [
            {
                "action": "parameter",
                "channel": "Prod_TimePrograms+Channel_SwitchChannel1",
                "parameter": "Matrix_SwitchTimes+Col_SwitchTime1+Par_Time",
                "value": "12:34",
            },
            {
                "action": "parameter",
                "channel": timer_channel,
                "parameter": "Timer_Telegramrate",
                "value": "1 s",
            },
        ]
    )
    stored = Project(original.stream())
    check = Editor(stored, database)
    assert (
        check.field(
            check.channel("Prod_TimePrograms+Channel_SwitchChannel1"),
            "Matrix_SwitchTimes+Col_SwitchTime1+Par_Time",
        ).value
        == "12:34"
    )
    result = compile_project(stored, database, individual_address=0x1101)
    assert (
        result.image.write()
        == compile_project(stored, database, individual_address=0x1101).image.write()
    )
