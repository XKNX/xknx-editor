"""What the user does in the Dali Control e64 Pro window, and what it changes in the project or
programs into the (simulated) gateway."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Iterator
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock
from xml.etree import ElementTree as ET

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import e64pro as ui
from editor_gui.plugins.project.ui import e64pro_bus
from editor_gui.plugins.project.ui.e64pro_bus import BusView
from editor_gui.strings import get_locale, set_locale
from editor_gui.widgets import tables
from xknxeditor.app.device import device_label
from xknxeditor.app.languages import LANGUAGES
from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro as dca
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import OperationState, ProgramQueue
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.dali.configuration import compile_configuration
from xknxeditor.dali.configuration_readback import merge_inputs
from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.inputs import InputDevice, InputInstance
from xknxeditor.prod import parse_application_xml
from xknxeditor.prod.application import Application
from xknxeditor.proj import ProjectWriteError, WriteProblem

from .e64pro_window import Change, E64Window, changes, dirty, imgui_screen, undone

ROOT = next(p for p in Path(__file__).parents if (p / "packages/dali").exists())
APP_ID = "M-00EF_A-DA11-22-A545"
GROUP = "Dalie64.DcaApp.Group"
KELVIN = f"{M.E64_COLOR_TEMPERATURE} (K)"
PROGRAM = S.E64_PROGRAM
# Errors whose own text tells the user what is wrong.
READABLE = [
    ValueError("The configuration was changed"),
    OSError("No access to the file"),
    DaliCommissioningError("incomplete groups slots"),
    ProjectWriteError(WriteProblem.FULL, "The disk is full"),
]


def _payload() -> bytes:
    """The recorded configuration with something in the second slot of each kind too."""
    data = (ROOT / "packages/dali/tests/fixtures/ipas_e64pro_backup.dat").read_bytes()
    free = InputInstance(10, 3, 0, 0, 10, 255, 0, 0, 0, 0)
    data = merge_inputs(data, (InputDevice(3, 0xABCDEF, 10, (free,)),))
    root = ET.fromstring(data.decode("utf-16le"))
    for index, colours in {4: "8", 5: "9", 6: "7", 7: "6"}.items():
        root.find(f"groups/Group[@index='{index}']").set("ctype", colours)
    for index in (0, 1):
        instances = root.find(f"gis/*[@index='{index}']/Instances")
        if instances is None:
            instances = ET.SubElement(
                root.find(f"gis/*[@index='{index}']"), "Instances"
            )
        for old in list(instances):
            instances.remove(old)
        ET.SubElement(
            instances,
            "EtsInstance",
            index="0",
            type="0",
            origin="-1",
            flags="1",
            **{"ref-idx": "-1"},
        )
    data = ET.tostring(root, encoding="unicode").encode("utf-16le")
    for section in ("scenes", "effects"):
        for group in ("2", "0", "4", "5", "6", "7"):
            data = dca.apply(
                data, dca.Edit(section, "1", "add", target="groups", index=group)
            )
    for _ in range(3):
        data = dca.apply(data, dca.Edit("templates", "1", "add"))
    for row, function in enumerate(("CallEffect", "ColourTemp")):
        data = dca.apply(data, dca.Edit("templates", "1", "set", row, "func", function))
    return data


PAYLOAD = _payload()


@pytest.fixture(name="application", scope="module")
def _application() -> Application:
    sample = parse_application_xml(
        (ROOT / "packages/download/tests/fixtures/powertool/21.xml").read_bytes(),
        "M-0007",
    )[0]
    return Application(replace(sample.program, id=APP_ID), sample.version, "M-00EF")


@pytest.fixture(name="project")
def _project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, application: Application
) -> Iterator[ProjectService]:
    """A project with two gateways of the same configuration."""
    project = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "fixture.xknx")
    monkeypatch.setattr(project, "_resolve_app", lambda *_: application)
    monkeypatch.setattr(project, "_application_source", lambda *_: None)
    try:
        for name in ("First", "Second"):
            node = project.add_device("P-1", "HP-1", name, application)
            device = project.find_device_by_node_id(node)
            assert device is not None
            project.persist_device_blob(device, dca.BACKUP_NAME, PAYLOAD)
        yield project
    finally:
        project.close()


@pytest.fixture(name="window")
def _window(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> Iterator[E64Window]:
    with imgui_screen():
        window = E64Window(project, monkeypatch)
        window.settle()
        yield window


def _second(window: E64Window, section: str) -> ET.Element:
    """The second slot of the section."""
    second = dca.document(window.data).find(f"{section}/*[@index='1']")
    assert second is not None
    return second


def _slot(window: E64Window, section: str) -> None:
    """Show the second slot of the section."""
    window.show(section)
    label = {
        "scenes": S.E64_SCENES,
        "effects": M.E64_EFFECTS,
        "templates": S.E64_TIME_CONTROL,
    }[section]
    second = _second(window, section)
    assert window.choose(label, f"2  {second.get('description', '')}".strip())


# --- one field, one entry, one undo step -------------------------------------------------------

type Action = Callable[[E64Window], Any]


def _enter(label: str, text: str, nth: int = 0) -> Action:
    return lambda window: window.enter(label, text, nth)


def _click(label: str, nth: int = 0) -> Action:
    return lambda window: window.click(label, nth)


def _choose(label: str, value: str, nth: int = 0) -> Action:
    return lambda window: window.choose(label, value, nth)


_FIELDS: list[tuple[str, str, Action, set[Change]]] = [
    (
        "scene name",
        "scenes",
        _enter(S.E64_DESCRIPTION, "Küche"),
        {("scenes/1", "description", None, "Küche")},
    ),
    (
        "scene number",
        "scenes",
        _enter(S.E64_KNX_SCENE, "64"),
        {("scenes/1", "knxScene", "2", "64")},
    ),
    (
        "scene fade time",
        "scenes",
        _choose(S.E64_FADE_TIME, "10 s"),
        {("scenes/1", "fadeTime", "0", "9")},
    ),
    (
        "scene value",
        "scenes",
        _enter("##value", "55", 1),
        {("scenes/1/#1", "value", "0", "55")},
    ),
    (
        "scene keep value",
        "scenes",
        _click("##keepValue", 2),
        {("scenes/1/#2", "setting", "0", "2")},
    ),
    (
        "scene keep colour",
        "scenes",
        _click("##keepColor", 1),
        {("scenes/1/#1", "setting", "0", "1")},
    ),
    (
        "scene remove",
        "scenes",
        _click(S.E64_REMOVE, 5),
        {
            ("scenes/1/#5", name, value, None)
            for name, value in {
                "": "SceneItem",
                "itemtype": GROUP,
                "itemindex": "7",
                "value": "0",
                "setting": "0",
                "color-type": "8",
                "color": "0;0;0;0",
            }.items()
        },
    ),
    (
        "effect name",
        "effects",
        _enter(S.E64_DESCRIPTION, "Abend"),
        {("effects/1", "description", None, "Abend")},
    ),
    ("effect loop", "effects", _click(S.E64_LOOP), {("effects/1", "mode", "0", "1")}),
    (
        "effect value",
        "effects",
        _enter("##value", "7", 2),
        {("effects/1/#2", "value", "0", "7")},
    ),
    (
        "effect fade time",
        "effects",
        _choose("##fadetime", "20 s", 1),
        {("effects/1/#1", "fadetime", "0", "11")},
    ),
    (
        "effect delay",
        "effects",
        _choose("##delay", "20 s", 3),
        {("effects/1/#3", "delay", "0", "20")},
    ),
    (
        "template name",
        "templates",
        _enter(S.E64_DESCRIPTION, "Tag"),
        {("templates/1", "description", "", "Tag")},
    ),
    (
        "template mode",
        "templates",
        _choose(S.E64_MODE, S.E64_CONTROLLED),
        {("templates/1", "mode", "Enabled", "Controlled")},
    ),
    (
        "template override",
        "templates",
        _click(S.E64_MANUAL_OVERRIDE),
        {("templates/1", "isOverwritable", "False", "True")},
    ),
    (
        "template midnight",
        "templates",
        _click(S.E64_MIDNIGHT_RESET),
        {("templates/1", "resetOnMidnight", None, "False")},
    ),
    (
        "command time",
        "templates",
        _enter("##time", "07:15", 2),
        {("templates/1/#1/#2", "time", "00:00", "07:15")},
    ),
    (
        "command value",
        "templates",
        _enter("##value", "42"),
        {("templates/1/#1/#2", "value", "0", "42")},
    ),
    (
        "command fade time",
        "templates",
        _choose("##fade", "5 s", 2),
        {("templates/1/#1/#2", "fadeIn", "VFadeIn0", "VFadeIn5")},
    ),
    (
        "command weekday",
        "templates",
        _click("##day0", 2),
        {("templates/1/#1/#2", "weekdays", "1111111", "1111110")},
    ),
    (
        "called effect",
        "templates",
        _choose("##value", "2: "),
        {("templates/1/#1/#0", "value", "0", "1")},
    ),
    (
        "effect action",
        "templates",
        _choose("##effect-action", S.E64_START),
        {
            (
                "templates/1/#1/#0",
                "scaleMode",
                "ScaleNoneEffectStop",
                "ScaleNoneEffectStart",
            )
        },
    ),
    (
        "command function",
        "templates",
        _choose("##func", S.E64_SWITCH_ON_LIMIT, 2),
        {
            ("templates/1/#1/#2", "func", "SetValue", "SetMaxOnValue"),
            ("templates/1/#1/#2", "value", "0", "100"),
        },
    ),
]


@pytest.mark.parametrize(
    ("section", "act", "expected"),
    [field[1:] for field in _FIELDS],
    ids=[field[0] for field in _FIELDS],
)
def test_a_field_changes_only_its_own_entry_in_one_undo_step(
    window: E64Window, section: str, act: Action, expected: set[Change]
) -> None:
    _slot(window, section)
    before, cursor, marked = window.data, window.project.cursor, dirty(window.data)
    act(window)
    window.settle()
    assert changes(before, window.data) == expected
    assert dirty(window.data) == marked | {f"{section}/1"}
    assert window.project.cursor == cursor + 1
    assert undone(window, before)
    window.shown = 1
    assert window.data == PAYLOAD


def _rows(window: E64Window, section: str, field: str) -> list[str | None]:
    slot = dca.document(window.data).find(f"{section}/*[@index='1']")
    assert slot is not None
    return [row.get(field) for row in dca.rows(slot, section)]


@pytest.mark.parametrize(
    ("section", "label", "nth", "field", "expected"),
    [
        ("effects", "##previous_step", 2, "itemindex", "2 4 0 5 6 7"),
        ("effects", "##next_step", 2, "itemindex", "2 0 5 4 6 7"),
        ("effects", "remove_step", 2, "itemindex", "2 0 5 6 7"),
        ("scenes", S.E64_REMOVE, 2, "itemindex", "2 0 5 6 7"),
        ("templates", S.E64_REMOVE, 1, "func", "CallEffect SetValue"),
        (
            "templates",
            S.E64_INSERT,
            1,
            "func",
            "CallEffect SetValue ColourTemp SetValue",
        ),
        (
            "templates",
            S.E64_COPY,
            1,
            "func",
            "CallEffect ColourTemp ColourTemp SetValue",
        ),
        (
            "templates",
            S.E64_ADD_COMMAND,
            0,
            "func",
            "CallEffect ColourTemp SetValue SetValue",
        ),
        ("templates", S.E64_SORT_TIME, 0, "func", "SetValue ColourTemp CallEffect"),
        (
            "templates",
            S.E64_SORT_FUNCTION,
            0,
            "func",
            "SetValue ColourTemp CallEffect",
        ),
        ("templates", S.E64_CLEAR_COMMANDS, 0, "func", ""),
    ],
)
def test_a_row_button_changes_the_row_it_is_in(
    window: E64Window, section: str, label: str, nth: int, field: str, expected: str
) -> None:
    _slot(window, section)
    before, cursor = window.data, window.project.cursor
    window.click(label, nth)
    assert _rows(window, section, field) == expected.split()
    assert {where.split("/")[:2][1] for where, *_ in changes(before, window.data)} == {
        "1"
    }
    assert window.project.cursor == cursor + 1
    assert undone(window, before)


def test_the_first_step_does_not_move_up_nor_the_last_one_down(
    window: E64Window,
) -> None:
    _slot(window, "effects")
    cursor = window.project.cursor
    window.click("##previous_step", 0)
    window.click("##next_step", 5)
    assert window.project.cursor == cursor


@pytest.mark.parametrize("width", [1900, 900])
@pytest.mark.parametrize("section", ["scenes", "effects", "templates"])
def test_a_target_is_added_to_the_slot_shown(
    window: E64Window, section: str, width: int
) -> None:
    """Beside the list on a wide screen, behind a button on a narrow one."""
    imgui.get_io().display_size = imgui.ImVec2(width, 1800)
    _slot(window, section)
    before, cursor = window.data, window.project.cursor
    if width == 900:
        assert not window.drawn("Group 9##groups:8")
        window.click(
            S.E64_ASSIGNED_GROUPS_AND_ECGS
            if section == "templates"
            else S.E64_ADD_TARGET
        )
    window.click("Group 9##groups:8")
    added = {where for where, *_ in changes(before, window.data)}
    assert added == {
        "templates/1/#0/#0" if section == "templates" else f"{section}/1/#6"
    }
    assert window.project.cursor == cursor + 1
    if section == "scenes":
        # Every target once: it cannot be added again.
        texts = window.click("Group 9##groups:8")
        assert M.E64_DUPLICATE_TARGET not in texts
        assert window.project.cursor == cursor + 1
    if section == "templates":
        window.click("Group 9##groups:8")  # taken off again
        assert not changes(before, window.data)
        window.project.undo()
    assert undone(window, before)


def test_the_search_shows_only_the_targets_it_finds(window: E64Window) -> None:
    _slot(window, "scenes")
    assert window.drawn("Group 9##groups:8")
    window.type("##target_search", "group 16")
    window.settle()
    assert window.drawn("Group 16##groups:15")
    assert not window.drawn("Group 9##groups:8")


# --- colours -----------------------------------------------------------------------------------


def _colour_button(window: E64Window, row: int) -> str:
    """The label of the colour button in this row, which shows the colour."""
    labels = [label for label in window._rects if label.endswith("##colour")]
    texts = {
        0: "x 0.3300  y 0.3300",
        1: "3000 K",
        2: "0°  0%  0%",
        3: "0°  0%  0%  W 0",
        4: "R 0  G 0  B 0",
        5: "R 0  G 0  B 0  W 0",
    }
    label = f"{texts[row]}##colour"
    assert label in labels
    return label


@pytest.mark.parametrize("section", ["scenes", "effects"])
@pytest.mark.parametrize(
    ("row", "label", "value", "colour"),
    [
        (0, "x", 0.4, "0.4000;0.3300;1.0000"),
        (0, "y", 0.25, "0.3300;0.2500;1.0000"),
        (1, "##kelvin", 2850, "2850"),
        (2, "H (°)", 180.0, "0.5000;0.0000;0.0000"),
        (2, "S (%)", 50.0, "0.0000;0.5000;0.0000"),
        (2, "V (%)", 25.0, "0.0000;0.0000;0.2500"),
        (2, "##hsv", (0.1, 0.2, 0.3), "0.1000;0.2000;0.3000"),
        (3, f"{S.E64_WHITE} (0-255)", 57, "0.0000;0.0000;0.0000;57"),
        (4, "G", 64, "0;64;0;0"),
        (4, "##rgb", (1.0, 0.0, 0.2), "255;0;51;0"),
        (5, "R", 200, "200;0;0;0"),
        (5, f"{S.E64_WHITE} (0-255)", 121, "0;0;0;121"),
    ],
)
def test_a_colour_is_stored_for_its_row_only_with_apply(
    window: E64Window, section: str, row: int, label: str, value: Any, colour: str
) -> None:
    _slot(window, section)
    before, cursor = window.data, window.project.cursor
    button = _colour_button(window, row)
    for close in (S.E64_CANCEL, None, S.E64_APPLY):
        window.click(button)
        window.settle()
        assert window.choose(label, value)
        assert window.data == before
        if close is None:
            window.key(imgui.Key.escape)
        else:
            window.click(close)
        if close != S.E64_APPLY:
            assert window.data == before
    old = _rows_of(before, section)[row].get("color")
    assert changes(before, window.data) == {
        (f"{section}/1/#{row}", "color", old, colour)
    }
    assert window.project.cursor == cursor + 1
    assert undone(window, before)


def _rows_of(data: bytes, section: str) -> list[ET.Element]:
    return dca.rows(dca.slot_element(dca.document(data), section, "1"), section)


def test_apply_without_a_change_stores_nothing(window: E64Window) -> None:
    _slot(window, "scenes")
    cursor = window.project.cursor
    window.click(_colour_button(window, 1))
    window.click(S.E64_APPLY)
    assert window.project.cursor == cursor


def test_another_colour_mode_starts_with_its_own_value(window: E64Window) -> None:
    _slot(window, "scenes")
    before = window.data
    window.click(_colour_button(window, 1))
    window.settle()
    assert window.choose(S.E64_MODE, "RGBW")
    window.choose("B", 9)
    window.click(S.E64_APPLY)
    assert changes(before, window.data) == {
        ("scenes/1/#1", "color-type", "2", "8"),
        ("scenes/1/#1", "color", "3000", "0;0;9;0"),
        ("scenes/1/#1", "setting", "0", "4"),
    }


def test_the_colour_temperature_of_a_command_is_stored(window: E64Window) -> None:
    _slot(window, "templates")
    before = window.data
    window.click("3000 K##colour")
    window.settle()
    window.choose("##kelvin", 4000)
    window.click(S.E64_APPLY)
    assert changes(before, window.data) == {
        ("templates/1/#1/#1", "value", "3000", "4000")
    }


def test_a_target_without_a_colour_gets_one(
    window: E64Window, project: ProjectService
) -> None:
    root = ET.fromstring(PAYLOAD.decode("utf-16le"))
    item = root.find("scenes/*[@index='1']")[1]
    del item.attrib["color"], item.attrib["color-type"]
    project.persist_device_blob(
        window.device,
        dca.BACKUP_NAME,
        ET.tostring(root, encoding="unicode").encode("utf-16le"),
    )
    _slot(window, "scenes")
    before = window.data
    window.click(f"{M.E64_COLOR}…##colour")
    window.click(S.E64_APPLY)
    assert changes(before, window.data) == {
        ("scenes/1/#1", "color-type", None, "2"),
        ("scenes/1/#1", "color", None, "3000"),
    }


def test_a_kept_colour_cannot_be_edited(window: E64Window) -> None:
    _slot(window, "scenes")
    window.click("##keepColor", 1)
    cursor = window.project.cursor
    window.click(_colour_button(window, 1))
    assert not window.drawn(S.E64_APPLY)
    window.click("##keepValue", 1)
    window.enter("##value", "50", 1)
    assert window.project.cursor == cursor + 1  # only the tick


@pytest.mark.parametrize(
    ("typed", "stored"),
    [("2700", "2700"), ("70000", "3000"), ("0", "3000"), ("", "3000")],
)
def test_a_typed_colour_temperature_is_stored_as_the_window_shows_it(
    window: E64Window, typed: str, stored: str
) -> None:
    """One out of range, or none, keeps the old one."""
    _slot(window, "scenes")
    window.click(_colour_button(window, 1))
    window.enter(KELVIN, typed)
    assert f"{stored} K" in window.texts
    window.click(S.E64_APPLY)
    assert _rows(window, "scenes", "color")[1] == stored


# --- what is not valid -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("section", "label", "nth", "text", "why"),
    [
        *[
            ("scenes", S.E64_KNX_SCENE, 0, text, (1, 64))
            for text in ("0", "65", "", "abc", "1.5", "-1")
        ],
        *[("scenes", "##value", 0, text, (0, 100)) for text in ("101", "", "-1")],
        *[("effects", "##value", 3, text, (0, 100)) for text in ("101", "")],
        ("templates", "##value", 0, "101", (0, 100)),
        *[("templates", "##time", 1, text, None) for text in ("24:00", "7:15", "")],
        *[
            (section, S.E64_DESCRIPTION, 0, "ä" * 61, 60)
            for section in ("scenes", "effects", "templates")
        ],
    ],
)
def test_what_is_not_valid_is_refused_with_the_reason(
    window: E64Window, section: str, label: str, nth: int, text: str, why: Any
) -> None:
    _slot(window, section)
    before, cursor = window.data, window.project.cursor
    reason = (
        M.E64_TIME_FORMAT
        if why is None
        else M.E64_DESCRIPTION_LIMIT.format(maximum=why)
        if isinstance(why, int)
        else M.E64_NUMBER_RANGE.format(minimum=why[0], maximum=why[1])
    )
    assert reason in window.enter(label, text, nth)
    assert window.data == before and window.project.cursor == cursor
    # The reason goes away with the next edit that is valid.
    window.enter(S.E64_DESCRIPTION, "Valid")
    assert reason not in window.settle()
    assert window.project.cursor == cursor + 1


@pytest.mark.parametrize("leave", ["click", "tab", "view"])
def test_a_typed_text_is_stored_once_when_its_field_is_left(
    window: E64Window, leave: str
) -> None:
    _slot(window, "scenes")
    before, cursor = window.data, window.project.cursor
    window.type(S.E64_DESCRIPTION, "Bad")
    assert window.data == before
    if leave == "tab":
        window.key(imgui.Key.tab)
    elif leave == "view":
        # Another tab is chosen with a click, which takes the focus first.
        window.click(S.E64_REMOVE, 0)
        window.project.undo()
        window.show("effects")
    else:
        window.click("##target_search")
    window.settle()
    assert changes(before, window.data) == {("scenes/1", "description", None, "Bad")}
    assert window.project.cursor == cursor + 1


def test_escape_takes_a_typed_text_back(window: E64Window) -> None:
    _slot(window, "scenes")
    cursor = window.project.cursor
    window.type(S.E64_DESCRIPTION, "Bad")
    window.key(imgui.Key.escape)
    window.settle()
    assert window.project.cursor == cursor


def test_looking_at_everything_stores_nothing(window: E64Window) -> None:
    cursor = window.project.cursor
    for view in (
        *("ecgs", "inputs", "scenes", "effects", "templates"),
        *("descriptions", "report", "service", "raw"),
    ):
        window.show(view)
    for section in ("scenes", "effects", "templates"):
        _slot(window, section)
    window.click(S.E64_DESCRIPTION)
    window.key(imgui.Key.enter)
    window.click("##value")
    window.show("scenes")
    assert window.project.cursor == cursor and not window.queued
    assert window.data == PAYLOAD


# --- control gear, inputs and names ------------------------------------------------------------


@pytest.mark.parametrize("width", [1900, 700])
def test_a_group_shows_only_its_control_gear(window: E64Window, width: int) -> None:
    root = ET.fromstring(PAYLOAD.decode("utf-16le"))
    for index, group, name in (("3", "2", "Kitchen"), ("4", "16", "Bath")):
        root.find(f"ecgs/ECG[@index='{index}']").attrib.update(
            {"groupindex": group, "description": name}
        )
    window.project.persist_device_blob(
        window.device,
        dca.BACKUP_NAME,
        ET.tostring(root, encoding="unicode").encode("utf-16le"),
    )
    imgui.get_io().display_size = imgui.ImVec2(width, 1800)
    texts = window.show("ecgs")
    assert {"Kitchen", "Bath"} <= set(texts)
    name = root.find("groups/Group[@index='2']").get("description", "")
    for key, label, shown in (
        ("2", f"{S.E64_GROUP} 3  {name}".strip(), "Kitchen"),
        ("16", S.E64_SINGLE_ECG, "Bath"),
    ):
        if width == 700:
            assert window.choose(S.E64_GROUP, label)
        else:
            window.click(f"{label}##group{key}")
        texts = window.settle()
        assert {"Kitchen", "Bath"} & set(texts) == {shown}


def test_an_input_is_assigned_to_the_entry_clicked(window: E64Window) -> None:
    window.show("inputs")
    before, cursor = window.data, window.project.cursor
    # The motion detectors come first, then the general inputs with one instance each.
    root = dca.document(before)
    nth = len(root.findall("mds/*/Instances/EtsInstance")) + 1
    assert window.choose("##assignment", "3 / 0", nth)
    window.settle()
    changed = changes(before, window.data)
    assert ("gis/1/#0/0", "ref-idx", "-1", "10") in changed
    assert {where.split("/")[0] for where, *_ in changed} == {"gis", "inputs"}
    assert not any(where.startswith("gis/0") for where, *_ in changed)
    assert window.project.cursor == cursor + 1
    # The input is taken: another entry cannot have it too, and the window says why.
    window.choose("##assignment", "3 / 0", nth - 1)
    assert M.E64_INPUT_ASSIGNED in window.settle()
    assert window.project.cursor == cursor + 1
    assert window.choose("##assignment", S.E64_UNASSIGNED, nth)
    assert M.E64_INPUT_ASSIGNED not in window.settle()
    window.project.undo()
    assert undone(window, before)


def _names(window: E64Window, section: str) -> None:
    window.show("descriptions")
    if section != "groups":
        assert window.choose(
            S.E64_TYPE,
            {"ecgs": S.E64_CONTROL_GEAR_AND_GROUPS, "gis": S.E64_GENERAL_INPUTS}[
                section
            ],
        )
    window.settle()


def test_names_are_stored_together_only_with_apply(window: E64Window) -> None:
    before, cursor = window.data, window.project.cursor
    _names(window, "groups")
    window.enter("##groups-1", "Küche")
    _names(window, "ecgs")
    window.enter("##ecgs-2", "Lampe")
    assert window.data == before
    window.click(S.E64_CANCEL)
    window.click(S.E64_APPLY)
    assert window.data == before and window.project.cursor == cursor
    window.enter("##ecgs-2", "Lampe")
    window.choose(S.E64_TYPE, S.E64_GROUPS)
    window.enter("##groups-1", "Küche")
    window.click(S.E64_APPLY)
    root = dca.document(before)
    assert changes(before, window.data) == {
        (
            f"{section}/{index}",
            "description",
            root.find(f"{section}/*[@index='{index}']").get("description"),
            name,
        )
        for section, index, name in (("groups", 1, "Küche"), ("ecgs", 2, "Lampe"))
    }
    assert window.project.cursor == cursor + 1
    assert undone(window, before)
    # What was stored is not typed text any more: it does not come back after the undo.
    window.click(S.E64_APPLY)
    assert window.data == before


def test_one_name_that_is_too_long_stores_none(window: E64Window) -> None:
    before = window.data
    _names(window, "groups")
    window.enter("##groups-1", "Fine")
    window.enter("##groups-2", "x" * 61)
    reason = M.E64_DESCRIPTION_LIMIT.format(maximum=60)
    assert reason in window.click(S.E64_APPLY)
    assert window.data == before
    # What was typed is still there to correct.
    window.enter("##groups-2", "x" * 60)
    assert reason not in window.click(S.E64_APPLY)
    assert {(where, new) for where, _, _, new in changes(before, window.data)} == {
        ("groups/1", "Fine"),
        ("groups/2", "x" * 60),
    }


def test_clear_names_clears_the_kind_shown_with_apply(window: E64Window) -> None:
    before = window.data
    _names(window, "groups")
    window.click(S.E64_CLEAR_DESCRIPTIONS)
    assert window.data == before
    window.click(S.E64_APPLY)
    assert changes(before, window.data) == {
        (f"groups/{group.get('index')}", "description", group.get("description"), "")
        for group in dca.document(before).findall("groups/Group")
        if group.get("description")
    }
    assert undone(window, before)


def test_names_typed_before_another_change_do_not_overwrite_it(
    window: E64Window,
) -> None:
    _names(window, "groups")
    window.enter("##groups-1", "Typed")
    changed = window.project.edit_e64pro(
        window.device,
        window.data,
        dca.Edit("groups", "1", "description", value="Changed elsewhere"),
    )
    assert M.E64_CONFIGURATION_CHANGED in window.click(S.E64_APPLY)
    assert window.data == changed
    # Cancel starts again from what the project has now.
    window.click(S.E64_CANCEL)
    assert M.E64_CONFIGURATION_CHANGED not in window.settle()
    window.enter("##groups-1", "Typed")
    window.click(S.E64_APPLY)
    assert changes(changed, window.data) == {
        ("groups/1", "description", "Changed elsewhere", "Typed")
    }


# --- files -------------------------------------------------------------------------------------


def _import(window: E64Window, label: str, nth: int, path: Path) -> list[str]:
    window.click(label, nth)
    window.dialogs.answer([str(path)])
    return window.settle()


def _export(window: E64Window, label: str, nth: int, path: Path) -> list[str]:
    window.click(label, nth)
    window.dialogs.answer(str(path))
    texts = window.settle()
    assert window.dialogs.written == ([str(path)] if path.exists() else [])
    return texts


def test_a_whole_configuration_is_the_same_after_export_and_import(
    window: E64Window, tmp_path: Path
) -> None:
    path = tmp_path / "Gerät.xml"
    named = window.project.edit_e64pro(
        window.device,
        PAYLOAD,
        dca.Edit("scenes", "1", "header", field="description", value="Küche & Flur"),
    )
    assert S.E64_EXPORTED in _export(window, S.E64_EXPORT_XML, 0, path)
    window.shown = 1
    window.settle()
    cursor = window.project.cursor
    texts = _import(window, M.E64_IMPORT_XML, 0, path)
    assert S.E64_IMPORT_CONFIRM.format(device=window.device.display_name) in texts
    assert window.data == PAYLOAD
    assert S.E64_IMPORTED in window.click(S.DALI_CONTINUE)
    assert not changes(named, window.data)
    assert dca.document(window.data).get("IndividualAddress") == (
        window.device.individual_address or ""
    )
    assert window.project.cursor == cursor + 1
    assert undone(window, PAYLOAD)
    window.shown = 0
    assert window.data == named


@pytest.mark.parametrize("section", ["scenes", "effects", "templates"])
def test_a_slot_is_the_same_after_export_and_import(
    window: E64Window, tmp_path: Path, section: str
) -> None:
    path = tmp_path / "slot.xml"
    _slot(window, section)
    assert S.E64_EXPORTED in _export(window, S.E64_EXPORT_XML, 1, path)
    window.shown = 1
    _slot(window, section)
    if section == "scenes":
        window.click(S.E64_REMOVE)
    else:
        window.enter(
            "##value" if section == "effects" else "##time",
            {"effects": "9", "templates": "09:09"}[section],
        )
    changed = window.data
    assert changes(PAYLOAD, changed)
    texts = _import(window, M.E64_IMPORT_XML, 1, path)
    assert S.E64_IMPORT_SLOT_CONFIRM in texts and window.data == changed
    assert S.E64_IMPORTED in window.click(S.DALI_CONTINUE)
    assert not changes(PAYLOAD, window.data)
    assert undone(window, changed)


@pytest.mark.parametrize("format", ["XML", "TXT"])
def test_names_are_the_same_after_export_and_import(
    window: E64Window, tmp_path: Path, format: str
) -> None:
    path = tmp_path / f"names.{format.lower()}"
    _names(window, "groups")
    window.enter("##groups-1", "Küche")
    window.click(S.E64_APPLY)
    named = window.data
    if format == "TXT":
        assert window.choose("##description_format", "TXT")
    assert S.E64_EXPORTED in _export(window, S.E64_EXPORT_DESCRIPTIONS, 0, path)
    window.shown = 1
    _names(window, "groups")
    texts = _import(window, S.E64_IMPORT_DESCRIPTIONS, 0, path)
    assert S.E64_IMPORT_DESCRIPTIONS_CONFIRM in texts and window.data == PAYLOAD
    assert S.E64_IMPORTED in window.click(S.DALI_CONTINUE)
    assert not changes(named, window.data)
    assert undone(window, PAYLOAD)


def test_names_a_text_file_cannot_hold_are_not_exported(window: E64Window) -> None:
    _names(window, "groups")
    window.enter("##groups-1", "Ends with a space ")
    window.click(S.E64_APPLY)
    window.choose("##description_format", "TXT")
    assert M.E64_DESCRIPTION_TEXT_LOSS in window.click(S.E64_EXPORT_DESCRIPTIONS)
    assert not window.dialogs.opened


_BAD_FILES = {
    "empty": b"",
    "damaged": dca.export_configuration(PAYLOAD)[:-40],
    "no text": bytes(range(256)),
    "unknown encoding": b'<?xml version="1.0" encoding="no-such"?><device/>',
    "other kind": b"<Lamp index='1'/>",
    "other device": b'<device type="gc16"><groups/><ecgs/></device>',
}


@pytest.mark.parametrize("content", _BAD_FILES.values(), ids=_BAD_FILES)
@pytest.mark.parametrize("what", ["device", "slot", "names"])
def test_a_file_that_is_not_right_changes_nothing_and_is_reported(
    window: E64Window, tmp_path: Path, what: str, content: bytes
) -> None:
    path = tmp_path / "wrong.xml"
    path.write_bytes(content)
    if what == "names":
        _names(window, "groups")
    else:
        _slot(window, "scenes")
    cursor = window.project.cursor
    known = set(window.settle())
    label = S.E64_IMPORT_DESCRIPTIONS if what == "names" else M.E64_IMPORT_XML
    _import(window, label, int(what == "slot"), path)
    said = set(window.click(S.DALI_CONTINUE)) - known
    assert said and said <= {
        M.E64_INVALID_CONFIGURATION,
        M.E64_INCOMPLETE_CONFIGURATION,
        M.E64_INVALID_SELECTION,
    }
    assert window.data == PAYLOAD and window.project.cursor == cursor


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"", "E64_NO_ENTRIES"),
        (b"x\n" * 17, "E64_INVALID_SELECTION"),
        (b"\xff\xfe\x00", "E64_INVALID_CONFIGURATION"),
    ],
    ids=["empty", "too many lines", "no text"],
)
def test_a_text_file_that_is_not_right_changes_nothing_and_is_reported(
    window: E64Window, tmp_path: Path, content: bytes, reason: str
) -> None:
    path = tmp_path / "names.txt"
    path.write_bytes(content)
    _names(window, "groups")
    cursor = window.project.cursor
    _import(window, S.E64_IMPORT_DESCRIPTIONS, 0, path)
    texts = window.click(S.DALI_CONTINUE)
    assert getattr(M, reason) in texts and S.E64_IMPORTED not in texts
    assert window.data == PAYLOAD and window.project.cursor == cursor


@pytest.mark.parametrize("direction", ["read", "written"])
def test_a_file_that_cannot_be_read_or_written_is_reported(
    window: E64Window, tmp_path: Path, direction: str
) -> None:
    """The reason is the system's own, which is another one on each system."""
    _slot(window, "scenes")
    known = set(window.settle())
    if direction == "read":
        _import(window, M.E64_IMPORT_XML, 0, tmp_path / "missing.xml")
        texts = window.click(S.DALI_CONTINUE)
    else:
        texts = _export(window, S.E64_EXPORT_XML, 0, tmp_path / "missing" / "a.xml")
    assert set(texts) - known
    assert not {S.E64_EXPORTED, S.E64_IMPORTED} & set(texts)
    assert window.data == PAYLOAD


@pytest.mark.parametrize("close", [None, S.BTN_CANCEL, imgui.Key.escape])
def test_a_canceled_import_changes_nothing(
    window: E64Window, tmp_path: Path, close: Any
) -> None:
    path = tmp_path / "a.xml"
    path.write_bytes(
        dca.export_configuration(
            dca.apply(PAYLOAD, dca.Edit("scenes", "1", "remove", 0))
        )
    )
    window.click(M.E64_IMPORT_XML)
    window.dialogs.answer(None if close is None else [str(path)])
    window.settle()
    if isinstance(close, str):
        window.click(close)
    elif close is not None:
        window.key(close)
    texts = window.settle()
    assert window.data == PAYLOAD
    assert not window.drawn(S.DALI_CONTINUE) and S.E64_IMPORTED not in texts
    # A canceled export neither.
    window.click(S.E64_EXPORT_XML)
    window.dialogs.answer(None)
    assert S.E64_EXPORTED not in window.settle()


def test_the_question_names_the_slot_it_replaces(
    window: E64Window, tmp_path: Path
) -> None:
    """The file dialog stays open while another slot is chosen."""
    path = tmp_path / "scene.xml"
    path.write_bytes(dca.export_slot(PAYLOAD, "scenes", "0"))
    _slot(window, "scenes")
    window.enter(S.E64_DESCRIPTION, "Kitchen")
    before = window.data
    window.click(M.E64_IMPORT_XML, 1)
    assert window.choose(S.E64_SCENES, "3")
    window.dialogs.answer([str(path)])
    assert f"{S.E64_SCENES}: 2  Kitchen" in window.settle()
    window.click(S.DALI_CONTINUE)
    assert {where.split("/")[1] for where, *_ in changes(before, window.data)} == {"1"}


def test_an_import_does_not_overwrite_a_newer_change(
    window: E64Window, tmp_path: Path
) -> None:
    path = tmp_path / "a.xml"
    path.write_bytes(dca.export_configuration(PAYLOAD))
    _import(window, M.E64_IMPORT_XML, 0, path)
    changed = window.project.edit_e64pro(
        window.device, PAYLOAD, dca.Edit("scenes", "1", "remove", 0)
    )
    assert M.E64_CONFIGURATION_CHANGED in window.click(S.DALI_CONTINUE)
    assert window.data == changed


def test_a_file_chosen_for_one_gateway_is_not_imported_into_another(
    window: E64Window, tmp_path: Path
) -> None:
    path = tmp_path / "a.xml"
    path.write_bytes(dca.export_configuration(PAYLOAD))
    window.click(M.E64_IMPORT_XML)
    window.shown = 1
    window.dialogs.answer([str(path)])
    window.settle()
    assert not window.drawn(S.DALI_CONTINUE)
    window.shown = 0
    texts = window.settle()
    assert S.E64_IMPORT_CONFIRM.format(device=window.device.display_name) in texts


def test_names_typed_while_the_file_is_chosen_do_not_lock_the_question(
    window: E64Window, tmp_path: Path
) -> None:
    path = tmp_path / "names.txt"
    path.write_text("One\nTwo\n", encoding="utf-8")
    _names(window, "groups")
    window.click(S.E64_IMPORT_DESCRIPTIONS)
    window.enter("##groups-3", "Typed")
    opened = len(window.dialogs.opened)
    window.dialogs.answer([str(path)])
    window.settle()
    window.click(S.BTN_CANCEL, 1)  # the first one is below the question
    assert not window.drawn(S.DALI_CONTINUE)
    assert window.data == PAYLOAD
    # A file would not have the names typed, or lose them: first Apply or Cancel.
    window.click(S.E64_IMPORT_DESCRIPTIONS)
    window.click(S.E64_EXPORT_DESCRIPTIONS)
    assert len(window.dialogs.opened) == opened


@pytest.mark.parametrize("what", ["device", "slot", "names", "apply"])
def test_nothing_is_reported_as_done_while_the_gateway_is_programmed(
    window: E64Window, tmp_path: Path, what: str
) -> None:
    """The project refuses edits of a device in the queue."""
    told: list[str] = []
    window.project.set_programming_guard(lambda _node: "Being programmed", told.append)
    if what == "apply":
        _names(window, "groups")
        window.enter("##groups-1", "Typed")
        texts = window.click(S.E64_APPLY)
    else:
        path = tmp_path / "a.xml"
        changed = dca.apply(PAYLOAD, dca.Edit("scenes", "1", "remove", 0))
        if what == "device":
            path.write_bytes(dca.export_configuration(changed))
        elif what == "slot":
            path.write_bytes(dca.export_slot(changed, "scenes", "1"))
        else:
            path.write_bytes(
                b'<GRP_TEXT><text index="2" description="New"/></GRP_TEXT>'
            )
        if what == "names":
            _names(window, "groups")
        else:
            _slot(window, "scenes")
        label = S.E64_IMPORT_DESCRIPTIONS if what == "names" else M.E64_IMPORT_XML
        _import(window, label, int(what == "slot"), path)
        texts = window.click(S.DALI_CONTINUE)
    assert "Being programmed" in texts and S.E64_IMPORTED not in texts
    assert window.data == PAYLOAD
    if what == "apply":
        # The name typed is still there once the gateway is free again.
        window.project.set_programming_guard(lambda _node: None)
        window.click(S.E64_APPLY)
        assert [new for *_, new in changes(PAYLOAD, window.data)] == ["Typed"]


# --- programming -------------------------------------------------------------------------------


def _program(window: E64Window) -> list[str]:
    """Click the button and answer its question with Continue."""
    window.click(PROGRAM)
    return window.click(S.DALI_CONTINUE)


def _address(window: E64Window, address: str) -> None:
    device = window.device
    assert window.project.set_device_individual_address(
        device.node_id, device.individual_address, address
    )
    # The devices are in the order of their addresses.
    ids = [other.node_id for other in window.project.devices]
    window.shown = ids.index(device.node_id)


def _question(window: E64Window) -> str:
    """The question as it names the gateway shown."""
    return S.E64_PROGRAM_CONFIRM.format(device=device_label(window.device))


def test_programming_asks_first_and_names_the_gateway(window: E64Window) -> None:
    window.shown = 1
    _address(window, "1.1.8")
    window.click(PROGRAM)
    texts = window.settle()
    assert _question(window) in texts
    assert "1.1.8" in _question(window) and "Second" in _question(window)
    assert not window.queued
    window.click(S.DALI_CONTINUE)
    ((operation, _, _),) = window.queued
    assert operation.device.node_id == window.device.node_id
    assert _question(window) not in window.settle()


@pytest.mark.parametrize("how", ["button", "escape"])
def test_cancel_programs_nothing(window: E64Window, how: str) -> None:
    window.click(PROGRAM)
    window.settle()
    if how == "button":
        window.click(S.DALI_CANCEL)
    else:
        window.key(imgui.Key.escape)
    texts = window.settle()
    assert _question(window) not in texts and S.E64_PROGRAM_CHANGED not in texts
    assert not window.queued and window.data == PAYLOAD
    _program(window)  # not left busy
    assert len(window.queued) == 1


@pytest.mark.parametrize("change", ["edit", "address", "undo", "project"])
def test_a_project_changed_meanwhile_is_not_programmed_without_asking_again(
    window: E64Window, tmp_path: Path, change: str
) -> None:
    project = window.project
    if change == "undo":
        project.edit_e64pro(
            window.device, PAYLOAD, dca.Edit("scenes", "1", "remove", 0)
        )
    window.click(PROGRAM)
    assert _question(window) in window.settle()
    if change == "edit":
        project.edit_e64pro(
            window.device, PAYLOAD, dca.Edit("scenes", "1", "remove", 0)
        )
    elif change == "address":
        _address(window, "1.1.9")
    elif change == "undo":
        project.undo()
    else:
        project.save_as(tmp_path / "copy.xknx")
    texts = window.settle()
    assert _question(window) not in texts
    # Another project starts with a new window.
    assert (S.E64_PROGRAM_CHANGED in texts) == (change != "project")
    assert not window.queued
    window.click(PROGRAM)
    texts = window.settle()
    assert _question(window) in texts and S.E64_PROGRAM_CHANGED not in texts
    window.click(S.DALI_CONTINUE)
    gateway = SimpleNamespace(write_configuration=AsyncMock())
    programmed = window.data
    window.execute(gateway)
    gateway.write_configuration.assert_awaited_once_with(
        compile_configuration(programmed)
    )


def test_programming_sends_what_is_shown_and_marks_it_as_programmed(
    window: E64Window,
) -> None:
    _slot(window, "scenes")
    window.type("##value", "55", 1)  # stored by the click on the button
    _program(window)
    before, cursor = window.data, window.project.cursor
    assert _rows(window, "scenes", "value")[1] == "55"
    ((_, _, writes),) = window.queued
    assert writes and dirty(before)
    window.click(PROGRAM)
    assert len(window.queued) == 1  # once at a time
    gateway = SimpleNamespace(write_configuration=AsyncMock())
    window.execute(gateway)
    gateway.write_configuration.assert_awaited_once_with(compile_configuration(before))
    assert not dirty(window.data)
    assert changes(before, window.data) <= {
        (where, name, old, new)
        for where, name, old, new in changes(before, window.data)
        if where.split("/")[0] in ("mds", "pbs", "gis", "ecgs")
    }
    assert window.project.cursor == cursor + 1
    _program(window)
    assert len(window.queued) == 1


@pytest.mark.parametrize("view", ["scenes", "report", "service", "raw"])
@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (TimeoutError("No answer"), "No answer"),
        (asyncio.CancelledError(), M.OPERATION_CANCELED),
    ],
    ids=["failure", "cancel"],
)
def test_what_was_not_written_is_not_marked_and_the_window_says_why(
    window: E64Window, view: str, error: BaseException, reason: str
) -> None:
    window.show(view)
    _program(window)
    window.execute(SimpleNamespace(write_configuration=AsyncMock(side_effect=error)))
    assert reason in window.settle()
    assert window.data == PAYLOAD
    _program(window)
    assert window.queued and reason not in window.settle()


def test_a_configuration_that_cannot_be_programmed_is_not_queued(
    window: E64Window,
) -> None:
    root = ET.fromstring(PAYLOAD.decode("utf-16le"))
    groups = root.find("groups")
    groups.remove(groups[3])
    window.project.persist_device_blob(
        window.device,
        dca.BACKUP_NAME,
        ET.tostring(root, encoding="unicode").encode("utf-16le"),
    )
    assert "incomplete or duplicate groups slots" in window.click(PROGRAM)
    assert _question(window) not in window.settle()
    assert not window.queued


@pytest.mark.parametrize("change", ["edit", "device", "project"])
def test_a_late_end_marks_only_what_was_programmed(
    window: E64Window, tmp_path: Path, change: str
) -> None:
    _program(window)
    expected = PAYLOAD
    if change == "edit":
        expected = window.project.edit_e64pro(
            window.device, PAYLOAD, dca.Edit("scenes", "1", "remove", 0)
        )
    elif change == "device":
        window.shown = 1
    else:
        window.project.save_as(tmp_path / "copy.xknx")
    window.settle()
    window.execute(SimpleNamespace(write_configuration=AsyncMock()))
    texts = window.settle()
    assert window.data == expected
    assert (M.E64_CONFIGURATION_CHANGED in texts) == (change == "edit")
    if change == "device":
        window.shown = 0
        assert not dirty(window.data)


def _runner(project: ProjectService, connection: Any) -> Any:
    """The project plugin's real queue in front of ``connection``."""
    plugin: Any = ProjectPlugin.__new__(ProjectPlugin)
    plugin._api = SimpleNamespace(
        connection=connection, main_thread=None, project=project
    )
    plugin.operations = OperationsService.__new__(OperationsService)
    plugin.operations._api = plugin._api
    plugin.operations.program_queue = ProgramQueue(
        is_busy=lambda: False,
        start=plugin.operations._start_program,
        on_finished=plugin.operations._on_operation_finished,
        error_text=plugin.operations.program_error_text,
        generation=lambda: project.generation,
    )
    return plugin._run_dali


@pytest.mark.parametrize("why", ["Block Bus Writes", "not connected", "address"])
@pytest.mark.parametrize("what", ["program", "service", "report"])
def test_nothing_is_sent_without_the_bus_and_the_window_says_why(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch, what: str, why: str
) -> None:
    connection: Any = ConnectionService()
    connection.set_logger(Logger(LogService(), "connection"))
    started: list[Any] = []

    def run_async(coro: Any) -> None:
        coro.close()
        started.append(coro)

    monkeypatch.setattr(connection, "run_async", run_async)
    if why != "not connected":
        connection._xknx = object()
    connection.block_bus_writes = why == "Block Bus Writes"
    if why == "address":
        project.devices[0].individual_address = ""
    with imgui_screen():
        window = E64Window(project, monkeypatch, _runner(project, connection))
        window.show("scenes" if what == "program" else what)
        known = set(window.settle())
        button = {
            "program": PROGRAM,
            "service": M.E64_BUS_ACTIONS["write"],
            "report": M.E64_READ_REPORT,
        }[what]
        window.click(button)
        if what == "program":
            window.click(S.DALI_CONTINUE)
        said = set(window.settle()) - known
        if what == "report" and why == "Block Bus Writes":
            assert len(started) == 1  # it only reads
            return
        assert not started
        assert said
        if why == "Block Bus Writes":
            assert any(why in text for text in said)
        window.click(button)  # not left busy
        assert window.data == PAYLOAD


def test_a_gateway_that_is_gone_does_not_block_the_window() -> None:
    project: Any = SimpleNamespace(
        generation=1, find_device_by_node_id=lambda _node_id: None
    )
    ended: list[bool] = []
    run = _runner(project, SimpleNamespace())
    device: Any = SimpleNamespace(node_id=30)
    assert run(device, None, 0, "", lambda: ended.append(True), True) is None
    assert ended == [True]


@pytest.mark.parametrize("view", ["report", "service", "program"])
@pytest.mark.parametrize(
    ("state", "message", "shown"),
    [
        (OperationState.FAILED, "The reason", "The reason"),
        (OperationState.CANCELED, "The reason", "The reason"),
        (OperationState.FAILED, None, M.OPERATION_FAILED),
        (OperationState.CANCELED, None, M.OPERATION_CANCELED),
    ],
)
def test_an_operation_that_never_reached_the_gateway_says_why(
    window: E64Window,
    view: str,
    state: OperationState,
    message: str | None,
    shown: str,
) -> None:
    _start(window, view)
    window.end(state, message)
    assert shown in window.settle()


def _start(window: E64Window, view: str) -> None:
    """Start an operation of the gateway in the window."""
    if view == "program":
        _program(window)
        return
    window.show(view)
    window.click(M.E64_READ_REPORT if view == "report" else M.E64_BUS_ACTIONS["read"])


@pytest.mark.parametrize("view", ["report", "service", "program"])
@pytest.mark.parametrize("error", READABLE, ids=lambda error: type(error).__name__)
def test_an_operation_that_cannot_be_queued_says_why(
    project: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
    view: str,
    error: Exception,
) -> None:
    def refuse(*_args: Any) -> None:
        raise error

    with imgui_screen():
        window = E64Window(project, monkeypatch, refuse)
        _start(window, view)
        assert str(error) in window.settle()


@pytest.mark.parametrize("view", ["report", "service", "program"])
def test_an_error_in_the_program_is_named_as_one(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch, view: str
) -> None:
    with imgui_screen():
        window = E64Window(project, monkeypatch, Mock(side_effect=KeyError("row")))
        _start(window, view)
        shown = M.PLUGIN_CHANGE_FAILED.format(error="KeyError: 'row'")
        assert shown in window.settle()


@pytest.mark.parametrize("error", READABLE, ids=lambda error: type(error).__name__)
@pytest.mark.parametrize(
    ("view", "store"),
    [("program", "persist_dali_backup"), ("service", "apply_e64pro_readback")],
)
def test_what_was_done_but_not_stored_says_why(
    window: E64Window,
    monkeypatch: pytest.MonkeyPatch,
    view: str,
    store: str,
    error: Exception,
) -> None:
    monkeypatch.setattr(window.project, store, Mock(side_effect=error))
    _start(window, view)
    window.execute(_answering(monkeypatch))
    assert str(error) in window.settle()
    _start(window, view)  # not left busy
    assert window.queued


def _answering(monkeypatch: pytest.MonkeyPatch) -> Any:
    """A gateway that takes the configuration, and has the saved scenes when they are read."""
    monkeypatch.setattr(
        "xknxeditor.dali.configuration_readback.merge_scenes",
        lambda data, _scenes: data,
    )
    return SimpleNamespace(
        write_configuration=AsyncMock(), read_scenes=AsyncMock(return_value=[])
    )


# --- the numbers that choose what a gateway operation reaches ----------------------------------


def _service(window: E64Window, section: str) -> BusView:
    window.show("service")
    view = window.panel._e64_bus[window.device.node_id]
    view.section = section
    window.settle()
    return view


_OUT_OF_RANGE = ["over", "0", "-1", "", "4294967301"]


@pytest.mark.parametrize("typed", _OUT_OF_RANGE)
@pytest.mark.parametrize("enter", [True, False])
@pytest.mark.parametrize(
    ("section", "field", "last"),
    [
        ("scenes", S.E64_TARGET + "##number", 16),
        ("effects", S.E64_TARGET + "##number", 16),
        ("inputs", S.E64_DEVICE, 64),
        ("ecgs", S.E64_DEVICE, 64),
        ("mds", S.E64_TARGET + "##number", 8),
    ],
)
def test_a_number_out_of_range_starts_no_operation(
    window: E64Window, section: str, field: str, last: int, typed: str, enter: bool
) -> None:
    view = _service(window, section)
    view.motion_section = "calibration"
    actions = {
        "scenes": ("test",),
        "effects": ("start", "stop"),
        "inputs": ("identify", "stop_identify"),
        "ecgs": ("function", "duration", "battery", "replace", "restore"),
        "mds": ("read_calibration", "set_calibration", "save_calibration"),
    }[section]
    named = f"Enter a value from 1 to {last}."
    (window.enter if enter else window.type)(
        field, str(last + 1) if typed == "over" else typed
    )
    for action in actions:
        window.click(M.E64_BUS_ACTIONS[action])
        assert not window.queued and not view.error and not view.confirmation
        assert named in window.settle()
    window.enter(field, str(last))
    assert named not in window.settle()
    assert view.index == last - 1


@pytest.mark.parametrize(
    ("section", "field", "actions"),
    [
        ("scenes", S.E64_TARGET + "##number", ("read", "write")),
        ("inputs", S.E64_DEVICE, ("read", "discover")),
        ("ecgs", S.E64_DEVICE, ("read_names", "write_names", "inhibit")),
        ("mds", S.E64_TARGET + "##number", ("read_names", "write_names")),
    ],
)
def test_what_reaches_all_of_a_kind_does_not_need_the_number(
    window: E64Window, section: str, field: str, actions: tuple[str, ...]
) -> None:
    view = _service(window, section)
    window.enter(field, "")
    for action in actions:
        window.click(M.E64_BUS_ACTIONS[action])
        assert len(window.queued) == 1, (action, view.error)
        window.end(OperationState.FINISHED)
    assert view.index is None


@pytest.mark.parametrize("number", [1, 7, 64])
def test_a_typed_input_device_is_the_one_identified(
    window: E64Window, number: int
) -> None:
    _service(window, "inputs")
    window.type(S.E64_DEVICE, str(number))
    window.click(M.E64_BUS_ACTIONS["identify"])
    commissioner = SimpleNamespace(identify_input=AsyncMock())
    window.execute(commissioner)
    assert commissioner.identify_input.await_args.args[0] == number - 1


@pytest.mark.parametrize(
    ("section", "actions", "last"),
    [
        ("scenes", ("read", "write", "test"), 16),
        ("effects", ("read", "write", "start", "stop"), 16),
        ("templates", ("read", "write"), 16),
        ("inputs", ("read", "write", "discover", "identify", "stop_identify"), 64),
        ("ecgs", ("read_names", "function", "duration", "battery", "inhibit"), 64),
        ("mds", ("read_motion", "read_calibration", "read_memory", "write_memory"), 8),
    ],
)
def test_every_valid_number_starts_the_operation_it_names(
    window: E64Window,
    monkeypatch: pytest.MonkeyPatch,
    section: str,
    actions: tuple[str, ...],
    last: int,
) -> None:
    """What is sent follows from these arguments alone."""
    asked: list[tuple[Any, ...]] = []

    def prepare(_device: Any, *args: Any, **_: Any) -> Any:
        asked.append(args)
        raise ValueError("only asked")

    monkeypatch.setattr(e64pro_bus, "prepare_workspace_operation", prepare)
    for index in range(last):
        view = BusView(section=section, index=index, secondary=255, bank=199)
        for action in actions:
            view.start(window.device, window.project, window._queue, action)
            assert asked.pop() == (action, section, index, 0, 10, 255, 199, False)
    assert not asked


def test_a_number_another_section_lacks_is_refused_there(window: E64Window) -> None:
    view = _service(window, "ecgs")
    window.enter(S.E64_DEVICE, "40")
    view.section = "scenes"
    assert "Enter a value from 1 to 16." in window.settle()
    window.click(M.E64_BUS_ACTIONS["test"])
    assert not window.queued
    view.section = "ecgs"
    window.settle()
    assert view.index == 39


def test_a_time_control_action_that_does_not_exist_is_not_tested(
    window: E64Window,
) -> None:
    view = _service(window, "templates")
    root = dca.document(window.data)
    count = len(root.findall("templates/Tpl[@index='0']/Commands/TplCmd"))
    assert count
    window.enter(S.E64_ACTIONS, str(count + 1))
    assert f"Enter a value from 1 to {count}." in window.settle()
    window.click(M.E64_BUS_ACTIONS["test"])
    assert not window.queued and not view.error
    # Reading them all does not need it.
    window.click(M.E64_BUS_ACTIONS["read"])
    assert len(window.queued) == 1


@pytest.mark.parametrize(
    ("field", "typed", "named"),
    [
        (S.E64_ADDRESS, "256", "Enter a value from 0 to 255."),
        (S.E64_ADDRESS, "4294967297", "Enter a value from 0 to 255."),
        (S.E64_MEMORY_BANK, "1", "Enter a value from 2 to 199."),
        (S.E64_MEMORY_BANK, "", "Enter a value from 2 to 199."),
    ],
)
def test_no_other_memory_is_read_or_written(
    window: E64Window, field: str, typed: str, named: str
) -> None:
    view = _service(window, "mds")
    view.motion_section = "memory"
    window.settle()
    window.type(field, typed)
    for action in ("read_memory", "write_memory"):
        window.click(M.E64_BUS_ACTIONS[action])
        assert not window.queued and not view.error
    assert named in window.settle()


@pytest.mark.parametrize("typed", ["256", "-1", "", "4294967301"])
@pytest.mark.parametrize("enter", [True, False])
def test_no_other_value_is_written_into_the_memory(
    window: E64Window, typed: str, enter: bool
) -> None:
    view = _service(window, "mds")
    view.motion_section = "memory"
    window.settle()
    (window.enter if enter else window.type)(S.E64_VALUE, typed)
    window.click(M.E64_BUS_ACTIONS["write_memory"])
    assert not window.queued and not view.error
    assert "Enter a value from 0 to 255." in window.settle()
    # Reading does not need it.
    window.click(M.E64_BUS_ACTIONS["read_memory"])
    assert len(window.queued) == 1
    window.end(OperationState.FINISHED)
    window.enter(S.E64_VALUE, "255")
    window.click(M.E64_BUS_ACTIONS["write_memory"])
    commissioner = SimpleNamespace(maintenance=AsyncMock(return_value={}))
    window.execute(commissioner)
    assert commissioner.maintenance.await_args.args[:5] == (
        *("write_memory", 0, 255, 0),
        2,
    )


@pytest.mark.parametrize("typed", ["9", "101", "", "4294967306"])
def test_no_other_level_is_calibrated(window: E64Window, typed: str) -> None:
    view = _service(window, "mds")
    view.motion_section = "calibration"
    window.settle()
    window.type(M.E64_BRIGHTNESS, typed)
    for action in ("set_calibration", "save_calibration"):
        window.click(M.E64_BUS_ACTIONS[action])
        assert not window.queued and not view.error
    assert "Enter a value from 10 to 100." in window.settle()
    window.enter(M.E64_BRIGHTNESS, "100")
    assert view.value == 100


# --- the buttons of a row ----------------------------------------------------------------------

FONT = Path(ui.__file__).parents[3] / "assets/fonts/XKNXSans-Regular.ttf"


@pytest.fixture(name="locale")
def _locale() -> Iterator[None]:
    before = get_locale()
    yield
    set_locale(before)


def _longest_languages(count: int) -> list[str]:
    """The languages in which the buttons of a row are widest side by side."""
    imgui.new_frame()
    widths: dict[str, float] = {}
    for language in LANGUAGES:
        set_locale(language.code)
        widths[language.code] = sum(
            imgui.calc_text_size(text).x
            for text in (S.E64_INSERT, S.E64_COPY, S.E64_REMOVE)
        )
    imgui.end_frame()
    return sorted(widths, key=lambda code: -widths[code])[:count]


class RowButtons:
    """Scrolls the table of commands and notes which buttons of its rows can be seen whole."""

    def __init__(self, window: E64Window, monkeypatch: pytest.MonkeyPatch) -> None:
        self.window = window
        self.scroll = (0.0, 0.0)
        self.scroll_max = (0.0, 0.0)
        self.view = (0.0, 0.0)
        # (row, column, button): whether it was seen whole at some scroll position.
        self.seen: dict[tuple[int, int, str], bool] = {}
        # The width and the right border of each column, and the top of the table.
        self.columns: list[float] = []
        self.borders: list[float] = []
        self.top = 0.0
        headers = ui.data_table_headers

        def scrolled_headers() -> None:
            table = internal.get_current_table()
            self.scroll_max = (imgui.get_scroll_max_x(), imgui.get_scroll_max_y())
            self.view = (imgui.get_window_width(), imgui.get_window_height())
            imgui.set_scroll_x(self.scroll[0])
            imgui.set_scroll_y(self.scroll[1])
            headers()
            cells = [
                internal.table_get_cell_bg_rect(table, n)
                for n in range(table.columns_count)
            ]
            self.columns = [cell.max.x - cell.min.x for cell in cells]
            self.borders = [cell.max.x for cell in cells]
            self.top = cells[0].min.y

        monkeypatch.setattr(ui, "data_table_headers", scrolled_headers)
        for name in ("button", "arrow_button"):
            monkeypatch.setattr(imgui, name, self._noted(getattr(imgui, name)))

    def _noted(self, widget: Any) -> Any:
        def call(label: str, *args: Any, **kwargs: Any) -> Any:
            result = widget(label, *args, **kwargs)
            table = internal.get_current_table()
            if table is None or table.columns_count < 6:
                return result
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            clip = internal.get_current_window().clip_rect
            text = imgui.calc_text_size(label, hide_text_after_double_hash=True).x
            whole = (
                imgui.is_item_visible()
                and high.x - low.x >= text + 2 * imgui.get_style().frame_padding.x - 1
                and clip.min.x <= low.x
                and high.x <= clip.max.x
                and clip.min.y <= low.y
                and high.y <= clip.max.y
            )
            key = (table.current_row, table.current_column, label)
            self.seen[key] = self.seen.get(key, False) or whole
            return result

        return call

    def look(self) -> dict[tuple[int, int, str], bool]:
        """Every button of the rows, whether it can be seen whole by scrolling."""
        self.scroll = (0.0, 0.0)
        self.window.settle()
        self.seen = {}
        x_max, y_max = self.scroll_max
        for x in _steps(x_max, self.view[0] / 4):
            for y in _steps(y_max, self.view[1] / 4):
                self.scroll = (x, y)
                self.window.frame()  # takes the position in the next frame
                self.window.frame()
        self.scroll = (0.0, 0.0)
        return self.seen


def _steps(end: float, step: float) -> list[float]:
    return [*(n * step for n in range(int(end / step) + 1)), end]


@pytest.mark.usefixtures("locale")
@pytest.mark.parametrize("scale", [0.8, 1.6])
@pytest.mark.parametrize("width", [900, 1500, 2200])
@pytest.mark.parametrize("section", ["scenes", "effects", "templates"])
def test_every_button_of_a_row_is_complete(
    window: E64Window,
    monkeypatch: pytest.MonkeyPatch,
    section: str,
    width: int,
    scale: float,
) -> None:
    imgui.get_io().fonts.add_font_from_file_ttf(str(FONT), 16.0)
    imgui.get_style().font_scale_main = scale
    languages = _longest_languages(3)
    buttons = RowButtons(window, monkeypatch)
    imgui.get_io().display_size = imgui.ImVec2(width, 1000)
    per_row = {"scenes": 1, "effects": 3, "templates": 3}[section]
    # Each language from the start, then again in a table that began in another language.
    tried = [(code, n) for n, code in enumerate(("en", "de", *languages))]
    for code, generation in (*tried, *((code, 0) for code, _ in tried)):
        monkeypatch.setattr(tables, "_generation", [generation])
        set_locale(code)
        _slot(window, section)
        seen = buttons.look()
        last = max(column for _, column, _ in seen)
        rows = len(dca.rows(_second(window, section), section))
        assert len([key for key in seen if key[1] == last]) == rows * per_row, code
        assert any(column != last for _, column, _ in seen), "no colour button"
        assert [key for key, whole in seen.items() if not whole] == [], code


def _drag_border(
    window: E64Window, buttons: RowButtons, column: int, by: float
) -> None:
    """Drag the right border of a column with the mouse."""
    window.settle()
    x, y = buttons.borders[column], buttons.top + 40
    io = imgui.get_io()
    io.add_mouse_pos_event(x, y)
    window.frame()
    window.frame()
    io.add_mouse_button_event(0, True)
    window.frame()
    io.add_mouse_pos_event(x + by, y)
    window.frame()
    window.frame()
    io.add_mouse_button_event(0, False)
    window.settle()


@pytest.mark.parametrize("stored_by", ["this version", "an earlier version"])
def test_column_widths_set_by_the_user_are_kept(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch, stored_by: str
) -> None:
    def shown(patch: pytest.MonkeyPatch) -> tuple[E64Window, RowButtons]:
        window = E64Window(project, patch)
        buttons = RowButtons(window, patch)
        window.show("templates")
        _slot(window, "templates")
        window.settle()
        return window, buttons

    with monkeypatch.context() as patch, imgui_screen():
        window, buttons = shown(patch)
        default = buttons.columns
        _drag_border(window, buttons, len(default) - 2, 60)
        _drag_border(window, buttons, 0, 50)
        changed = buttons.columns
        assert changed[0] == pytest.approx(
            default[0] + 50, abs=6
        )  # the border is grabbed beside it
        assert changed[-1] == pytest.approx(
            default[-1] - 60, abs=6
        )  # the border is grabbed beside it
        # Narrower than the buttons are side by side: they wrap and stay complete.
        seen = buttons.look()
        assert [key for key, whole in seen.items() if not whole] == []
        stored = imgui.save_ini_settings_to_memory()
    if stored_by == "an earlier version":
        # The last column shared the width by weight there.
        stored, count = re.subn(r"(Column 11 +)Width=\d+", r"\1Weight=1.4000", stored)
        assert count == 1
    with monkeypatch.context() as patch, imgui_screen():
        imgui.load_ini_settings_from_memory(stored)
        window, buttons = shown(patch)
        if stored_by == "this version":
            assert buttons.columns == pytest.approx(changed, abs=2)
        else:
            assert buttons.columns[-1] == pytest.approx(default[-1], abs=2)
            ratio = buttons.columns[0] / buttons.columns[1]
            assert ratio == pytest.approx(changed[0] / changed[1], rel=0.05)


# --- the lamps' numbers, which the DALI tab and MCP keep a scan of --------------------------------


@pytest.mark.parametrize("action", ["replace", "restore", "read"])
def test_a_replacement_and_a_restore_make_older_scans_outdated(
    window: E64Window, action: str
) -> None:
    # ``document`` returns the same tree for the same data, also to the tests after this one.
    root = deepcopy(dca.document(window.data))
    root.set("CanRestore", "True")
    for item in root.findall("ecgs/ECG"):
        item.set("flags", "4")
    for item in root.iter("EtsInstance"):
        item.set("origin", item.get("ref-idx", "-1"))
    data = ET.tostring(root, encoding="unicode").encode("utf-16le")
    window.project.persist_device_blob(window.device, dca.BACKUP_NAME, data)
    lamps, node_id = window.project.dali_lamps, window.device.node_id
    view = BusView()
    view.start(window.device, window.project, window._queue, action)
    assert not view.error and len(window.queued) == 1
    assert lamps.version(node_id, 0) == 0  # it only waits
    window.execute(SimpleNamespace())  # fails midway
    assert view.error
    assert bool(lamps.version(node_id, 0)) is (action != "read")
    assert lamps.version(window.project.devices[1].node_id, 0) == 0


def test_programming_the_saved_state_makes_older_scans_outdated(
    window: E64Window,
) -> None:
    lamps, node_id = window.project.dali_lamps, window.device.node_id
    window.click(PROGRAM)
    window.settle()
    window.click(S.DALI_CONTINUE)
    window.settle()
    assert len(window.queued) == 1 and lamps.version(node_id, 0) == 0
    window.execute(SimpleNamespace())
    assert lamps.version(node_id, 0)


# --- a gateway that is only read ---------------------------------------------------------------


@pytest.fixture(name="read_only")
def _read_only(
    window: E64Window, application: Application, monkeypatch: pytest.MonkeyPatch
) -> E64Window:
    """The window for the Schneider MTN6725-0101, with the same saved data."""
    app = Application(
        replace(application.program, id="M-0064_A-7311-21-35AD-O00EF"),
        application.version,
        "M-0064",
    )
    monkeypatch.setattr(window.project, "_resolve_app", lambda *_: app)
    node = window.project.add_device("P-2", "HP-2", "Read only", app)
    device = window.project.find_device_by_node_id(node)
    assert device is not None
    window.project.persist_device_blob(device, dca.BACKUP_NAME, PAYLOAD)
    window.shown = [d.node_id for d in window.project.devices].index(node)
    window.settle()
    return window


_CHANGING = (
    PROGRAM,
    M.E64_IMPORT_XML,
    S.E64_IMPORT_DESCRIPTIONS,
    S.E64_APPLY,
    S.E64_CLEAR_DESCRIPTIONS,
    S.E64_ADD_TARGET,
    S.E64_ASSIGNED_GROUPS_AND_ECGS,
)


@pytest.mark.parametrize("width", [1900, 900])
def test_a_read_only_gateway_is_shown_but_offers_no_change(
    read_only: E64Window, width: int
) -> None:
    window = read_only
    imgui.get_io().display_size = imgui.ImVec2(width, 1800)
    cursor = window.project.cursor
    for view in (
        *("ecgs", "inputs", "scenes", "effects", "templates"),
        *("descriptions", "report", "service", "raw"),
    ):
        assert S.DALI_READ_ONLY in window.show(view)
        assert not [label for label in _CHANGING if window.drawn(label)], view
        assert not window.drawn("##assignment") and "##assignment" not in window.values
    for section in ("scenes", "effects", "templates"):
        _slot(window, section)
        # The whole configuration and the slot can still be exported.
        assert window.drawn(S.E64_EXPORT_XML) == 2
        window.click("remove_step" if section == "effects" else S.E64_REMOVE)
        window.enter(S.E64_DESCRIPTION, "Changed")
    window.show("descriptions")
    assert window.drawn(S.E64_EXPORT_DESCRIPTIONS)
    assert window.data == PAYLOAD and window.project.cursor == cursor
    assert not window.queued


def test_the_service_of_a_read_only_gateway_only_reads(read_only: E64Window) -> None:
    window = read_only
    window.show("service")
    view = window.panel._e64_bus[window.device.node_id]
    offered: set[tuple[str, str]] = set()
    for section in ("scenes", "effects", "templates", "inputs", "ecgs", "groups"):
        view.section = section
        window.settle()
        offered |= {
            (view.section, action)
            for action, label in M.E64_BUS_ACTIONS.items()
            if window.drawn(label)
        }
    view.section = "mds"
    for motion in ("names", "motion", "calibration", "memory"):
        view.motion_section = motion
        window.settle()
        offered |= {
            ("mds", action)
            for action, label in M.E64_BUS_ACTIONS.items()
            if window.drawn(label)
        }
    read = {
        ("inputs", "read"),
        ("ecgs", "read_names"),
        ("groups", "read_names"),
        ("mds", "read_names"),
        ("mds", "read_motion"),
        ("mds", "read_calibration"),
    }
    # Two actions can have the same label.
    labels = {(s, M.E64_BUS_ACTIONS[a]) for s, a in offered}
    assert labels == {(s, M.E64_BUS_ACTIONS[a]) for s, a in read}


def test_what_is_read_from_a_read_only_gateway_is_shown_but_not_saved(
    read_only: E64Window,
) -> None:
    window = read_only
    cursor = window.project.cursor
    _service(window, "groups")
    window.click(M.E64_BUS_ACTIONS["read_names"])
    assert [writes for *_, writes in window.queued] == [False]
    names = ["From the gateway", *([""] * 15)]
    window.execute(
        SimpleNamespace(maintenance=AsyncMock(return_value={"names": names}))
    )
    assert "From the gateway" in window.settle()
    assert window.data == PAYLOAD and window.project.cursor == cursor
