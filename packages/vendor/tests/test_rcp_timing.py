"""Timer and clock edits preserve packed values, dependent fields and bounds."""

from pathlib import Path

import pytest

from packages.vendor.tests.rcp_fixtures import local_raw_projects
from packages.vendor.tests.rcp_timing_support import timing_database
from xknxeditor.vendor.rcp.compiler import compile_project
from xknxeditor.vendor.rcp.defaults import create_project
from xknxeditor.vendor.rcp.edit import Editor
from xknxeditor.vendor.rcp.pdb import read_database
from xknxeditor.vendor.rcp.project import Project
from xknxeditor.vendor.rcp.timing import (
    clock_text,
    parse_clock,
    parse_duration,
    quantize_duration,
)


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


@pytest.mark.parametrize("text", ["1,5 s", "1.5 s", "1,5s", " 1,5 "])
def test_duration_takes_a_comma_or_a_point(text):
    assert parse_duration(text) == 1_500_000


@pytest.mark.parametrize("text", ["1.000,5 s", "1_0 s", "abc", ""])
def test_duration_refuses_other_text(text):
    with pytest.raises(ValueError, match="Duration must be"):
        parse_duration(text)


def test_duration_outside_its_range_names_the_bounds_in_seconds():
    database = timing_database()
    editor = Editor(create_project(database, 7), database)
    edit = {"action": "parameter", "channel": "Device+Channel", "parameter": "Delay"}
    with pytest.raises(ValueError, match="at least 0 s and at most 25 s"):
        editor.apply([{**edit, "value": "25,5 s"}])
    editor.apply([{**edit, "value": "0,3 s"}])
    assert editor.field(editor.channel("Device+Channel"), "Delay").value == "0.3 s"
    saved = Editor(Project(editor.project.stream()), database)
    for same in ("0,3 s", "0.30 s"):
        saved.apply([{**edit, "value": same}])
        assert not saved.project.changed
