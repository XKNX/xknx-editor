"""What a click in the Gira DALI window changes in the project or sends to the gateway."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.gira_dali_clicks_support import _queued_plugin
from editor_gui.plugins.project.ui import gira_dali as ui
from xknxeditor.app.gira_dali import (
    edit_ecg_groups,
    read_ecg_names,
    read_line_config,
    read_project_line,
    read_sensor_names,
)
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import OperationState
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.gira_dali_support import _gateway_app
from xknxeditor.dali.gira import encode_ibn_b64
from xknxeditor.dali.gira_codecs import (
    encode_device_types_table,
    encode_group_assignments,
    encode_long_addresses,
)
from xknxeditor.dali.gira_model import (
    PID_COMMISSIONING,
    PID_CONTROL_DEVICE_ADDRESSES,
    PID_EVG_ADDRESSES,
    PID_EVG_GROUP_ASSIGNMENTS,
    PID_PROJECT_DEVICE_ID,
    UNASSIGNED_LONG_ADDRESS,
    GiraCommissioningCommand,
)

from .gira_dali_window import GiraWindow, imgui_screen
from .gira_dali_window import gira_window as gira_window

_LINE = f"{M.DALI_CHANNEL}##gira_line"
_SHORT_ADDRESS = f"{M.E64_SHORT_ADDRESS} (0..63)"
_BRIGHTNESS = f"{M.E64_BRIGHTNESS} (0..254)"
_KELVIN = f"{M.E64_COLOR_TEMPERATURE} (K)"
_TARGET = f"{S.GIRA_DALI_TARGET_SA} (0..63)"
_SENSOR = f"{S.GIRA_DALI_CONTROL_DEVICES} (0..63)##sensor_sa"
_READ = M.E64_BUS_ACTIONS["read"]


def _row(short_address: int) -> str:
    return f"{short_address}##ecg_row_{short_address}"


def _sensor_row(short_address: int) -> str:
    return f"{short_address}##sensor_row_{short_address}"


def _bitmap(short_address: int) -> bytes:
    return (1 << short_address).to_bytes(8, "big")


def _tables(
    ecgs: dict[int, int], groups: dict[int, tuple[int, ...]]
) -> tuple[bytes, bytes, bytes, bytes]:
    """Long addresses, groups and types (DT8 with every colour) of the ECGs by short address."""
    return (
        encode_long_addresses(
            [ecgs.get(sa, UNASSIGNED_LONG_ADDRESS) for sa in range(64)]
        ),
        encode_group_assignments(groups),
        encode_device_types_table([[8] if sa in ecgs else [] for sa in range(64)]),
        encode_device_types_table([[0x82] if sa in ecgs else [] for sa in range(64)]),
    )


def _set_line(
    values: dict[str, str],
    ecgs: dict[int, int],
    groups: dict[int, tuple[int, ...]],
    line: int = 0,
) -> None:
    for number, table in enumerate(_tables(ecgs, groups), start=2):
        values[f"R_{line}_{number}"] = encode_ibn_b64(table)


def _add_second_line(window: GiraWindow) -> None:
    """Give the project the parameters of the gateway's second DALI line too."""
    indexer = window.device.dynamic_ui.indexer
    for ref in [r for r in indexer.parameter_refs if r.startswith("R_0_")]:
        second = ref.replace("R_0_", "R_1_")
        name = indexer.parameters[f"P_{ref}"].name.replace("_S1_", "_S2_")
        indexer.parameter_refs[second] = SimpleNamespace(ref_id=f"P_{second}")
        indexer.parameters[f"P_{second}"] = SimpleNamespace(name=name)
        indexer.ref_owner[second] = None
        window.values[second] = window.values[ref]


def _other_gateway(node_id: int = 31, address: str = "1.1.31") -> Any:
    from .gira_dali_support import _configured_device

    device, _ = _configured_device()
    device.node_id = node_id
    device.individual_address = address
    return device


@pytest.fixture(name="open_sections", autouse=True)
def _open_sections(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every tree node and collapsing section is open."""

    def expand(label: str) -> bool:
        imgui.tree_push(label)
        return True

    monkeypatch.setattr(ui, "tree_node", expand)
    monkeypatch.setattr(ui, "collapsing_header", lambda *_: True)


# --- the project -------------------------------------------------------------------------------


@pytest.fixture(name="project_window")
def _project_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[GiraWindow]:
    """The window on a gateway of a real project, with ECGs at the short addresses 0, 5 and 6."""
    project = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "gira.xknx")
    try:
        assert project.add_device(
            "M-0008_H-C030-1_P-1",
            "M-0008_H-C030-1_HP-C030-22-0000",
            "Gira GW",
            _gateway_app(),
        )
        with imgui_screen():
            window = GiraWindow(monkeypatch, project=project)
            window.device = project.devices[0]
            app_id = window.device.app.id
            tables = _tables(
                {0: 0x111111, 5: 0x555555, 6: 0x666666}, {1: (0,), 2: (5,)}
            )
            project.edit_params(
                window.device,
                [
                    (f"{app_id}_P-{n}_R-{n}", encode_ibn_b64(table))
                    for n, table in enumerate(tables, start=2)
                ],
                mode="raw",
            )
            window.device = project.devices[0]
            yield window
    finally:
        project.close()


def _saved(window: GiraWindow) -> tuple[Any, ...]:
    """What the project holds: ECGs (long address, groups), names and the single device."""
    window.device = window.project.devices[0]
    line = read_project_line(window.device, 0)
    assert line is not None
    return (
        {e.short_address: (e.long_address, e.groups) for e in line.ecgs},
        read_ecg_names(window.device, 0),
        read_line_config(window.device, 0).single_devices[0].short_address,
    )


_FREE = {6: (0x666666, ())}  # in no group
_ALL = {0: (0x111111, (1,)), 5: (0x555555, (2,))} | _FREE


@pytest.mark.parametrize(
    ("selected", "inputs", "click", "expected"),
    [
        (
            5,
            {f"{M.CONFIGURE_NAME}##edit_name": "Kitchen"},
            f"{S.E64_APPLY}##edit_name",
            (_ALL, {0: "Mirror", 5: "Kitchen"}, 0),
        ),
        (
            5,
            {f"{S.E64_GROUPS} (1..32)": "7"},
            f"{S.E64_APPLY}##edit_groups",
            (
                {0: (0x111111, (1,)), 5: (0x555555, (7,))} | _FREE,
                {0: "Mirror"},
                0,
            ),
        ),
        # To a free short address, and to the one of the other ECG: they change places.
        (
            5,
            {_TARGET: 9},
            S.GIRA_DALI_MOVE_OR_SWAP,
            (
                {0: (0x111111, (1,)), 9: (0x555555, (2,))} | _FREE,
                {0: "Mirror"},
                0,
            ),
        ),
        (
            5,
            {_TARGET: 0},
            S.GIRA_DALI_MOVE_OR_SWAP,
            (
                {0: (0x555555, (2,)), 5: (0x111111, (1,))} | _FREE,
                {5: "Mirror"},
                5,
            ),
        ),
        (
            5,
            {},
            f"{S.E64_REMOVE}##remove_ecg",
            ({0: (0x111111, (1,))} | _FREE, {0: "Mirror"}, 0),
        ),
        (6, {}, S.GIRA_DALI_ASSIGN, (_ALL, {0: "Mirror"}, 6)),
    ],
    ids=["name", "groups", "move", "swap", "remove", "single device"],
)
def test_a_click_edits_only_the_selected_ecg_in_one_undo_step(
    project_window: GiraWindow,
    selected: int,
    inputs: dict[str, Any],
    click: str,
    expected: tuple[Any, ...],
) -> None:
    window = project_window
    before = _saved(window)
    assert before == (_ALL, {0: "Mirror"}, 0)
    window.frame(connected=False)
    window.frame(_row(selected), connected=False)
    if _TARGET in inputs:
        # The field starts at 0, which is then no change.
        window.inputs[_TARGET] = 1
        window.frame(connected=False)
    window.inputs |= inputs
    window.frame(click, connected=False)
    assert window.clicked and not window.inputs
    assert _saved(window) == expected
    window.frame(connected=False)
    assert S.GIRA_DALI_DOWNLOAD_NEEDED in window.messages
    assert window.project.undo()
    assert _saved(window) == before
    assert not window.pending


def test_a_moved_ecg_stays_selected(project_window: GiraWindow) -> None:
    window = project_window
    window.inputs[_TARGET] = 5
    window.frame(S.GIRA_DALI_MOVE_OR_SWAP, connected=False)
    window.device = window.project.devices[0]
    window.frame(f"{S.E64_REMOVE}##remove_ecg", connected=False)
    assert _saved(window)[0] == {0: (0x555555, (2,))} | _FREE


def test_the_name_field_follows_an_undo(project_window: GiraWindow) -> None:
    """The field would else write the name of the other ECG to the one selected."""
    window = project_window
    window.inputs[_TARGET] = 5
    window.frame(S.GIRA_DALI_MOVE_OR_SWAP, connected=False)
    window.device = window.project.devices[0]
    window.frame(connected=False)  # now "Mirror" at 5, still selected
    assert window.project.undo()
    window.device = window.project.devices[0]
    window.frame(f"{S.E64_APPLY}##edit_name", connected=False)
    assert window.clicked
    assert _saved(window)[1] == {0: "Mirror"}


@pytest.mark.parametrize("group", [1, 17])
def test_assign_and_unassign_change_the_group_clicked(
    window: GiraWindow, group: int
) -> None:
    _set_line(window.values, {0: 0x111111, 5: 0x555555}, {1: (0,), 17: (0,)})
    others = {g: (0,) for g in (1, 17) if g != group}
    window.frame(connected=False)
    window.frame(_row(5), connected=False)
    window.frame(S.GIRA_DALI_ASSIGN, connected=False, skip=0 if group == 1 else 1)
    line = read_project_line(window.device, 0)
    assert line is not None and line.groups == {group: (0, 5)} | others
    # ECG 0 leaves it again, although ECG 5 is the selected one.
    window.frame(
        f"{S.GIRA_DALI_UNASSIGN}##u_0", connected=False, skip=0 if group == 1 else 1
    )
    line = read_project_line(window.device, 0)
    assert line is not None and line.groups == {group: (5,)} | others
    assert [label for *_, label in window.edits] == [M.GIRA_DALI_EDIT_LABEL] * 2


def test_an_ecg_takes_one_group_only_while_several_are_not_allowed(
    window: GiraWindow,
) -> None:
    _set_line(window.values, {5: 0x555555}, {1: (5,)})
    window.frame(_row(5), connected=False)
    window.frame(S.GIRA_DALI_ALLOW_MULTI_GROUP, connected=False)
    window.frame(S.GIRA_DALI_ASSIGN, connected=False)  # group 17: 1 has it already
    assert window.clicked and not window.edits
    window.frame(S.GIRA_DALI_ALLOW_MULTI_GROUP, connected=False)
    window.frame(S.GIRA_DALI_ASSIGN, connected=False)
    line = read_project_line(window.device, 0)
    assert line is not None and line.groups == {1: (5,), 17: (5,)}


def test_the_single_device_clicked_is_changed(window: GiraWindow) -> None:
    _set_line(window.values, {0: 0x111111, 7: 0x777777}, {})
    window.frame(connected=False)
    window.frame(_row(7), connected=False)
    # Two groups come first, then the single devices.
    window.frame(S.GIRA_DALI_ASSIGN, connected=False, skip=3)
    assert (window.values["R_SA_1"], window.values["R_SA_2"]) == ("10", "8")
    # No two single devices have the same short address: they swap theirs.
    window.frame(S.GIRA_DALI_ASSIGN, connected=False, skip=2)
    assert (window.values["R_SA_1"], window.values["R_SA_2"]) == ("8", "10")
    assert len(window.edits) == 2


def test_the_address_a_single_device_has_by_default_can_be_assigned(
    project_window: GiraWindow,
) -> None:
    """Until then the gateway does not control the ECG."""
    window = project_window

    def first() -> tuple[int | None, bool]:
        window.device = window.project.devices[0]
        single = read_line_config(window.device, 0).single_devices[0]
        return single.short_address, single.assigned

    # An ECG in a group cannot be a single device too.
    edit_ecg_groups(window.project, window.project.devices[0], 0, 0, (), label="Groups")
    assert first() == (0, False)
    window.frame(connected=False)
    window.frame(_row(0), connected=False)
    window.frame(S.GIRA_DALI_ASSIGN, connected=False)
    assert first() == (0, True)
    # Now the button of the second one is the first to press.
    window.frame(S.GIRA_DALI_ASSIGN, connected=False)
    assert first() == (1, False)


def test_the_sensor_clicked_is_named(window: GiraWindow) -> None:
    sensors = encode_long_addresses(
        [0xAAAAA0, 0xAAAAA1] + [UNASSIGNED_LONG_ADDRESS] * 62
    )
    window.values["R_0_6"] = encode_ibn_b64(sensors)
    window.frame(connected=False)
    window.frame(_sensor_row(1), connected=False)
    assert window.clicked
    window.inputs[f"{M.CONFIGURE_NAME}##edit_sensor_name"] = "Stairs"
    window.frame(f"{S.E64_APPLY}##edit_sensor_name", connected=False)
    assert [edits for edits, *_ in window.edits] == [[("R_SENS_1", "Stairs")]]
    assert read_sensor_names(window.device, 0) == {1: "Stairs"}
    # An undo or another client changes the name: the field follows.
    window.frame(connected=False)
    window.values["R_SENS_1"] = "Hallway"
    window.project.revision += 1
    window.frame(f"{S.E64_APPLY}##edit_sensor_name", connected=False)
    assert window.clicked and len(window.edits) == 1


def test_the_second_line_is_edited_on_its_own(window: GiraWindow) -> None:
    _add_second_line(window)
    _set_line(window.values, {3: 0x333333}, {}, line=1)
    first = read_project_line(window.device, 0)
    window.inputs[_LINE] = 1
    window.frame(_row(3), connected=False)
    window.inputs[f"{S.E64_GROUPS} (1..32)"] = "4"
    window.frame(f"{S.E64_APPLY}##edit_groups", connected=False)
    second = read_project_line(window.device, 1)
    assert second is not None and second.groups == {4: (3,)}
    assert read_project_line(window.device, 0) == first
    assert len(window.edits) == 1


# --- the gateway -------------------------------------------------------------------------------

_ON_THE_GATEWAY: list[Any] = [
    # tab, inputs, button, how many of the same name come first, what is sent
    ("ecg", {}, f"{M.DALI_ALL_ON}##toolbar_all_on", 0, [10, 255, 1]),
    ("ecg", {}, f"{M.DALI_ALL_OFF}##toolbar_all_off", 0, [10, 255, 0]),
    ("ecg", {}, M.DALI_BLINK, 0, [2, *_bitmap(7), 1]),
    ("ecg", {}, M.DALI_STOP, 0, [2, *_bitmap(7), 0]),
    ("ecg", {}, M.DALI_SWITCH_ON, 0, [10, 8, 1]),
    ("ecg", {}, M.DALI_SWITCH_OFF, 0, [10, 8, 0]),
    ("ecg", {}, S.GIRA_DALI_EMERGENCY_IDENT, 0, [3, *_bitmap(7), 1]),
    ("ecg", {}, f"{M.DALI_STOP}##em_stop", 0, [3, *_bitmap(7), 0]),
    ("ecg", {_BRIGHTNESS: 100}, f"{S.E64_APPLY}##brightness", 0, [12, 8, 100]),
    (
        "ecg",
        {_BRIGHTNESS: 100, _KELVIN: 4000},
        S.E64_TEST,
        0,
        [15, 8, 4000 >> 8, 4000 & 255, 100],
    ),
    (
        "ecg",
        {"RGBW (0..255)": [1, 2, 300, -4]},
        S.E64_TEST,
        1,
        [17, 8, 1, 1, 2, 255, 0, 254],
    ),
    ("groups", {}, M.DALI_SWITCH_ON, 0, [20, 0, 5, 1]),
    ("groups", {}, M.DALI_SWITCH_OFF, 0, [20, 0, 5, 0]),
    ("groups", {}, M.GIRA_DALI_DIM_UP, 0, [24, 0, 5, 9]),
    ("groups", {}, M.GIRA_DALI_DIM_DOWN, 0, [24, 0, 5, 1]),
    ("groups", {}, M.DALI_STOP, 0, [24, 0, 5, 8]),
    ("groups", {_BRIGHTNESS: 100}, f"{S.E64_APPLY}##ch_b_set", 0, [22, 0, 5, 100]),
    (
        "groups",
        {_KELVIN: 4000},
        S.E64_TEST,
        0,
        [25, 0, 5, 4000 >> 8, 4000 & 255],
    ),
    (
        "groups",
        {"RGBW (0..255)": [1, 2, 300, -4]},
        S.E64_TEST,
        1,
        [27, 0, 5, 1, 1, 2, 255, 0],
    ),
    ("single", {}, M.DALI_SWITCH_ON, 0, [20, 1, 6, 1]),
    ("scenes", {}, M.E64_CALL_SCENE, 0, [40, 9]),
    ("scenes", {}, M.GIRA_DALI_LEARN_SCENE, 0, [41, 9]),
    ("ecg", {}, f"{M.GIRA_DALI_IDENTIFY}##sensor_ident", 0, [80, *_bitmap(4), 1]),
    ("ecg", {}, f"{M.DALI_STOP}##sensor_stop", 0, [80, *_bitmap(4), 0]),
]
_READS: list[Any] = [
    # tab, button, how many of the same name come first, what is asked, what is shown
    (
        "ecg",
        M.E64_STATUS,
        0,
        [[14, 8, 0, 0], [13, 8, 0, 0]],
        f"{M.E64_BRIGHTNESS}: 200",
    ),
    ("ecg", _READ, 0, [[16, 8, 0, 0, 0]], f"{M.E64_STATUS}: 4000 K"),
    ("ecg", _READ, 1, [[18, 8, 1, 0, 0, 0, 0, 0]], f"{M.E64_STATUS}: 10, 20, 30, 40"),
    ("groups", f"{_READ}##ch_b_read", 0, [[23, 0, 5, 0, 0]], f"{M.E64_STATUS}: 150"),
    ("groups", _READ, 0, [[26, 0, 5, 0, 0, 0]], f"{M.E64_STATUS}: 3500 K"),
    (
        "single",
        _READ,
        1,
        [[28, 1, 6, 1, 0, 0, 0, 0, 0]],
        f"{M.E64_STATUS}: 1, 2, 3, 4",
    ),
]
_COMMISSIONING: list[Any] = [
    # button, question (none: it starts at once), commands to the gateway
    (M.GIRA_DALI_SEARCH_NEW, "", [[1, 6, 0, 0]]),
    (M.GIRA_DALI_SEARCH_FULL, S.GIRA_DALI_CONFIRM_SEARCH_FULL, [[1, 4, 0, 0]]),
    (M.DALI_PROGRAM_GROUPS, S.GIRA_DALI_CONFIRM_PROGRAM_GROUPS, [[3, 255, 0, 0]]),
    (
        M.GIRA_DALI_PROGRAM_SHORT_ADDRESSES,
        S.GIRA_DALI_CONFIRM_PROGRAM_ADDRESSES,
        [[4, 255, 0, 0], [3, 255, 0, 0]],
    ),
    (M.GIRA_DALI_DELETE_GROUPS, S.GIRA_DALI_CONFIRM_DELETE_GROUPS, [[2, 0, 0, 0]]),
    (M.GIRA_DALI_RESET_EVGS, S.GIRA_DALI_CONFIRM_RESET_EVGS, [[5, 0, 0, 0]]),
    (M.GIRA_DALI_SEARCH_SENSORS_NEW, "", [[9, 1, 0, 0]]),
    (
        M.GIRA_DALI_SEARCH_SENSORS_FULL,
        S.GIRA_DALI_CONFIRM_SEARCH_SENSORS_FULL,
        [[9, 0, 0, 0]],
    ),
    (M.GIRA_DALI_RESET_SENSORS, S.GIRA_DALI_CONFIRM_RESET_SENSORS, [[11, 0, 0, 0]]),
]


def _choose(window: GiraWindow, tab: str) -> None:
    """Choose the second DALI line, and there ECG 7, group 5, single device 6, scene 9 and
    sensor 4. That line has no project data, so every control is offered."""
    window.inputs |= {_LINE: 1, _SHORT_ADDRESS: 7, _SENSOR: 4}
    window.frame()
    for name, inputs in (
        ("groups", {f"{S.E64_GROUP} (1..32)": 5}),
        ("single", {f"{S.E64_SINGLE_ECG} (1..64)": 6}),
        ("scenes", {f"{S.DALI_SCENE} (1..64)": 9}),
    ):
        window.tab = name
        window.inputs |= inputs
        window.frame()
    window.tab = tab
    window.frame()
    assert not window.inputs and not window.pending


@pytest.mark.parametrize(
    ("tab", "inputs", "button", "skip", "sent"),
    _ON_THE_GATEWAY,
    ids=[f"{t}-{b}-{s}" for t, _, b, s, _ in _ON_THE_GATEWAY],
)
async def test_a_button_sends_its_command_for_what_is_shown(
    window: GiraWindow,
    tab: str,
    inputs: dict[str, Any],
    button: str,
    skip: int,
    sent: list[int],
) -> None:
    _choose(window, tab)
    window.inputs |= inputs
    window.frame(button, skip=skip)
    assert window.clicked and not window.inputs
    await window.execute(writes=True)
    assert window.gateway.sent == [(12, bytes(sent))]
    assert not window.gateway.writes and not window.edits
    window.frame()
    assert not window.pending


@pytest.mark.parametrize(
    ("tab", "button", "skip", "asked", "shown"),
    _READS,
    ids=[f"{t}-{b}-{s}" for t, b, s, *_ in _READS],
)
async def test_a_read_shows_the_answer_for_what_is_chosen(
    window: GiraWindow,
    tab: str,
    button: str,
    skip: int,
    asked: list[list[int]],
    shown: str,
) -> None:
    _choose(window, tab)
    window.frame(button, skip=skip)
    assert window.clicked
    await window.execute(writes=False)
    assert window.gateway.sent == [(12, bytes(data)) for data in asked]
    window.frame()
    assert any(shown in text for text in window.messages)
    assert not window.pending and not window.edits
    window.inputs[_LINE] = 0
    window.frame()
    window.frame()
    assert not any(shown in text for text in window.messages)


async def test_rgb_is_sent_and_read_without_white(window: GiraWindow) -> None:
    for tab, set_rgb, read_rgb in (
        ("ecg", [17, 8, 0, 1, 2, 3, 0, 254], [18, 8, 0, 0, 0, 0, 0, 0]),
        ("groups", [27, 0, 5, 0, 1, 2, 3, 0], [28, 0, 5, 0, 0, 0, 0, 0, 0]),
    ):
        if tab == "ecg":
            _choose(window, tab)
        else:
            window.tab = tab
        window.frame("RGBW")
        window.inputs["RGBW (0..255)"] = [9, 9, 9, 9]
        window.frame()
        window.frame("RGB")
        window.inputs["RGB (0..255)"] = [1, 2, 3]
        window.frame(S.E64_TEST, skip=1)
        await window.execute(writes=True)
        window.frame(_READ, skip=1)
        await window.execute(writes=False)
        assert window.gateway.sent == [(12, bytes(set_rgb)), (12, bytes(read_rgb))]
        window.gateway.sent.clear()


def _commands(window: GiraWindow) -> list[list[int]]:
    """The commissioning commands sent, all to the second line, without taking the lock."""
    assert {index for index, _, _ in window.gateway.writes} <= {12}
    return [
        list(data)
        for _, pid, data in window.gateway.writes
        if pid == PID_COMMISSIONING and data[0] != GiraCommissioningCommand.LOCK
    ]


@pytest.mark.parametrize(
    ("button", "question", "commands"),
    _COMMISSIONING,
    ids=[b for b, *_ in _COMMISSIONING],
)
async def test_commissioning_asks_before_what_cannot_be_undone(
    window: GiraWindow, button: str, question: str, commands: list[list[int]]
) -> None:
    _add_second_line(window)
    _set_line(window.values, {3: 0x333333}, {4: (3,)}, line=1)
    line = read_project_line(window.device, 1)
    assert line is not None
    window.gateway._tables[12, PID_EVG_ADDRESSES] = (line.long_addresses_raw, 3)
    window.inputs[_LINE] = 1
    window.frame()
    if question:
        window.frame(button)
        assert question in window.messages and not window.pending
        window.frame(S.DALI_CANCEL)
        assert window.clicked and not window.pending
        window.frame()
        assert question not in window.messages and not window.pending
        window.frame(button)
        assert not window.pending
        window.frame(S.DALI_CONTINUE)
    else:
        window.frame(button)
    assert window.clicked and len(window.pending) == 1
    assert window.queued[-1][0] is window.device
    assert not window.gateway.writes
    await window.execute(writes=True)
    assert _commands(window) == commands
    for pid, table in (
        (PID_EVG_ADDRESSES, line.long_addresses_raw),
        (PID_EVG_GROUP_ASSIGNMENTS, line.groups_raw),
    ):
        written = b"".join(d for _, p, d in window.gateway.writes if p == pid)
        assert written in (b"", table)
    window.frame()
    window.frame()
    assert not window.pending


async def test_a_scan_is_shown_for_its_own_line(window: GiraWindow) -> None:
    window.inputs[_LINE] = 1
    window.frame(M.SIEMENS_DALI_SCAN_BUS)
    await window.execute(writes=False)
    window.frame()
    assert S.GIRA_DALI_NO_BUS_SCAN not in window.messages
    window.inputs[_LINE] = 0
    window.frame()
    window.frame()
    assert S.GIRA_DALI_NO_BUS_SCAN in window.messages


async def test_the_search_uses_the_options_shown(window: GiraWindow) -> None:
    # The project of this device: compatibility on, brightness not adapted.
    for click, flags in (("", 3), (S.GIRA_DALI_COMPAT_MODE, 2)):
        window.frame(click)
        window.gateway.writes.clear()
        window.frame(M.GIRA_DALI_SEARCH_NEW)
        await window.execute(writes=True)
        assert (11, PID_COMMISSIONING, bytes([1, flags, 0, 0])) in window.gateway.writes
    window.frame(S.GIRA_DALI_ADAPT_BRIGHTNESS)
    window.frame(M.GIRA_DALI_SEARCH_NEW)
    await window.execute(writes=True)
    assert (11, PID_COMMISSIONING, bytes([1, 6, 0, 0])) in window.gateway.writes


async def test_the_live_state_is_read_for_every_ecg_shown(window: GiraWindow) -> None:
    _set_line(window.values, {0: 0x111111, 5: 0x555555}, {})
    window.frame(S.GIRA_DALI_READ_LIVE_STATE)
    await window.execute(writes=False)
    assert [data[:2] for _, data in window.gateway.sent] == [
        bytes(d) for d in ([14, 1], [13, 1], [14, 6], [13, 6])
    ]
    window.frame()
    assert window.messages.count(S.GIRA_DALI_LAMP_ON) == 2


# --- the automatic functions -------------------------------------------------------------------


async def test_blinking_follows_the_selection_and_the_line(window: GiraWindow) -> None:
    _set_line(window.values, {0: 0x111111, 5: 0x555555}, {})
    window.frame()
    window.frame(_row(5))
    assert not window.pending  # only while it is on
    window.frame(S.GIRA_DALI_AUTO_BLINK)
    await window.execute(writes=True)
    window.frame()
    assert not window.pending  # once, not in every frame
    window.frame(_row(0))
    await window.execute(writes=True)
    window.inputs[_LINE] = 1
    window.frame()
    await window.execute(writes=True)
    window.frame(S.GIRA_DALI_AUTO_BLINK)
    await window.execute(writes=True)
    window.frame()
    window.inputs[_SHORT_ADDRESS] = 9
    window.frame()
    window.frame()
    assert not window.pending
    assert window.gateway.sent == [
        (11, bytes([2, *_bitmap(5), 1])),
        (11, bytes([2, *_bitmap(5), 0])),
        (11, bytes([2, *_bitmap(0), 1])),
        (11, bytes([2, *_bitmap(0), 0])),
        (12, bytes([2, *_bitmap(0), 1])),
        (12, bytes([2, *_bitmap(0), 0])),
    ]


async def test_identifying_follows_the_sensor(window: GiraWindow) -> None:
    sensors = encode_long_addresses(
        [0xAAAAA0, 0xAAAAA1] + [UNASSIGNED_LONG_ADDRESS] * 62
    )
    window.values["R_0_6"] = encode_ibn_b64(sensors)
    window.frame()
    window.frame(_sensor_row(1))
    assert not window.pending
    window.frame(S.GIRA_DALI_AUTO_IDENTIFY)
    await window.execute(writes=True)
    window.frame(_sensor_row(0))
    await window.execute(writes=True)
    window.frame()
    assert not window.pending
    window.frame(S.GIRA_DALI_AUTO_IDENTIFY)
    await window.execute(writes=True)
    window.frame(_sensor_row(1))
    window.frame()
    assert not window.pending
    assert window.gateway.sent == [
        (11, bytes([80, *_bitmap(1), 1])),
        (11, bytes([80, *_bitmap(1), 0])),
        (11, bytes([80, *_bitmap(0), 1])),
        (11, bytes([80, *_bitmap(0), 0])),
    ]


async def _automatic(window: GiraWindow) -> None:
    """Both automatic functions run, for ECG 0 and sensor 0 of the first line."""
    window.frame(S.GIRA_DALI_AUTO_BLINK)
    await window.execute(writes=True)
    window.frame(S.GIRA_DALI_AUTO_IDENTIFY)
    await window.execute(writes=True)
    window.gateway.sent.clear()


async def test_both_automatic_functions_change_to_another_line(
    window: GiraWindow,
) -> None:
    """They need the gateway in the same frame: one waits for the other, neither is lost."""
    await _automatic(window)
    window.inputs[_LINE] = 1
    for _ in range(2):
        window.frame()
        await window.execute(writes=True)
    window.frame()
    assert not window.pending
    assert window.gateway.sent == [
        (index, bytes([function, *_bitmap(0), on]))
        for function in (2, 80)
        for index, on in ((11, 0), (12, 1))
    ]


async def test_blinking_moves_on_after_an_operation_started_first(
    window: GiraWindow,
) -> None:
    await _automatic(window)
    window.inputs[_SHORT_ADDRESS] = 7
    window.frame()
    window.frame(M.SIEMENS_DALI_SCAN_BUS)  # in the frame blinking would move to ECG 7
    await window.execute(writes=False)
    window.frame()
    await window.execute(writes=True)
    assert window.gateway.sent == [
        (11, bytes([2, *_bitmap(0), 0])),
        (11, bytes([2, *_bitmap(7), 1])),
    ]


async def test_leaving_the_window_stops_the_automatic_functions(
    window: GiraWindow,
) -> None:
    await _automatic(window)
    window.frame(shown=False)
    await window.execute(writes=True)
    assert window.gateway.sent == [
        (11, bytes([2, *_bitmap(0), 0])),
        (11, bytes([80, *_bitmap(0), 0])),
    ]
    window.frame(shown=False)
    window.frame()
    window.frame()
    assert not window.pending  # off, also when it is opened again


async def test_choosing_another_device_stops_them_on_the_first(
    window: GiraWindow,
) -> None:
    await _automatic(window)
    first, window.device = window.device, _other_gateway()
    window.frame()
    assert [device for device, _ in window.queued][-1] is first
    await window.execute(writes=True)
    assert [data[-1] for _, data in window.gateway.sent] == [0, 0]
    window.frame()
    assert not window.pending


@pytest.mark.parametrize("shown", [True, False])
async def test_the_end_of_the_connection_ends_the_automatic_functions(
    window: GiraWindow, shown: bool
) -> None:
    await _automatic(window)
    window.frame(connected=False, shown=shown)
    window.frame(connected=False)
    window.frame()
    window.frame()
    assert not window.pending  # nothing starts by itself on the next connection


async def test_another_project_gets_nothing_from_the_automatic_functions(
    window: GiraWindow,
) -> None:
    """Its device with the same node id is another one."""
    await _automatic(window)
    window.project.generation += 1
    window.frame(shown=False)
    window.frame()
    assert not window.pending


@pytest.mark.parametrize("change", ["address", "application", "deleted"])
async def test_a_device_that_is_another_one_now_gets_no_stop(
    window: GiraWindow, change: str
) -> None:
    await _automatic(window)
    if change == "address":
        window.device.individual_address = "1.1.99"
    elif change == "application":
        window.device.app.id = "M-0008_A-C030-21-8D1A-O000A"
    else:
        window.project.find_device_by_node_id = lambda _: None
    window.frame(shown=False)
    window.frame(shown=False)
    assert not window.pending


async def test_a_blinking_lamp_stops_after_the_running_operation(
    window: GiraWindow,
) -> None:
    await _automatic(window)
    window.frame(M.E64_STATUS)
    window.frame(shown=False)
    assert len(window.pending) == 1
    await window.execute(writes=False)
    window.gateway.sent.clear()
    window.frame(shown=False)
    await window.execute(writes=True)
    assert [data[0] for _, data in window.gateway.sent] == [2, 80]


# --- one at a time, failures and cancels -------------------------------------------------------


@pytest.mark.parametrize("tab", ["ecg", "groups", "single", "scenes"])
async def test_nothing_else_starts_while_something_runs(
    window: GiraWindow, tab: str
) -> None:
    _choose(window, tab)
    window.frame(M.SIEMENS_DALI_SCAN_BUS)
    clicks = [
        *[(button, skip) for t, _, button, skip, _ in _ON_THE_GATEWAY if t == tab],
        *[(button, skip) for t, button, skip, *_ in _READS if t == tab],
        *[(button, 0) for button, *_ in _COMMISSIONING],
        (M.SIEMENS_DALI_SCAN_BUS, 0),
        (S.GIRA_DALI_READ_LIVE_STATE, 0),
        (S.GIRA_DALI_AUTO_BLINK, 0),
        (S.GIRA_DALI_AUTO_IDENTIFY, 0),
        (S.GIRA_DALI_SYNC_TO_PROJECT, 0),
        (S.GIRA_DALI_MOVE_OR_SWAP, 0),
        (f"{S.E64_REMOVE}##remove_ecg", 0),
    ]
    for button, skip in clicks:
        window.frame(button, skip=skip)
        assert not window.clicked, button
        assert M.SIEMENS_DALI_SCAN_BUS in window.messages
    assert len(window.pending) == 1
    await window.execute(writes=False)
    window.frame()
    assert not window.pending and not window.edits


async def test_a_question_open_while_something_runs_starts_nothing(
    window: GiraWindow,
) -> None:
    window.frame(M.GIRA_DALI_RESET_EVGS)
    state = window.panel._state(window.device)
    state.busy = M.DALI_BLINK
    window.frame(S.DALI_CONTINUE)
    assert not window.clicked
    state.busy = ""
    window.frame(S.DALI_CONTINUE)
    assert window.clicked and len(window.pending) == 1


async def test_a_failed_command_is_shown_and_the_window_works_again(
    window: GiraWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(*_: Any, **__: Any) -> bytes:
        raise TimeoutError("No answer")

    window.frame(M.GIRA_DALI_RESET_EVGS)
    window.frame(S.DALI_CONTINUE)
    with monkeypatch.context() as patch:
        patch.setattr(window.gateway, "write_property", fail)
        with pytest.raises(TimeoutError):
            await window.execute(writes=True)
    # The release of the lock failed as well.
    text = f"No answer {M.GIRA_DALI_MAY_BE_LOCKED}"
    for _ in range(2):
        window.frame()
        assert text in window.messages
    window.frame(M.SIEMENS_DALI_SCAN_BUS)
    await window.execute(writes=False)
    window.frame()
    assert text not in window.messages
    assert S.GIRA_DALI_IN_SYNC in window.messages


async def test_a_cancel_is_shown_and_the_window_works_again(
    window: GiraWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def wait(*_: Any, **__: Any) -> bytes:
        raise asyncio.CancelledError

    window.frame(M.SIEMENS_DALI_SCAN_BUS)
    with monkeypatch.context() as patch:
        patch.setattr(window.gateway, "read_property", wait)
        with pytest.raises(asyncio.CancelledError):
            await window.execute(writes=False)
    window.frame()
    assert M.OPERATION_CANCELED in window.messages
    assert S.GIRA_DALI_NO_BUS_SCAN in window.messages
    window.frame(M.SIEMENS_DALI_SCAN_BUS)
    await window.execute(writes=False)
    window.frame()
    assert M.OPERATION_CANCELED not in window.messages
    assert S.GIRA_DALI_IN_SYNC in window.messages


@pytest.mark.parametrize(
    ("state", "message", "shown"),
    [
        (OperationState.FAILED, "The device does not answer", None),
        (OperationState.CANCELED, M.OPERATION_CANCELED_BY_USER, None),
        (OperationState.FAILED, None, M.OPERATION_FAILED),
    ],
)
def test_an_operation_that_never_reached_the_gateway_says_why(
    window: GiraWindow, state: OperationState, message: str | None, shown: str | None
) -> None:
    window.frame(M.SIEMENS_DALI_SCAN_BUS)
    window.end(state, message)
    window.frame()
    assert (shown or message) in window.messages
    window.frame(M.DALI_SWITCH_ON)
    assert window.clicked
    window.frame()
    assert (shown or message) not in window.messages


# --- a result that comes late ------------------------------------------------------------------


@pytest.mark.parametrize("change", ["device", "address", "project"])
async def test_a_late_result_is_not_shown_for_another_gateway(
    window: GiraWindow, change: str
) -> None:
    window.frame(M.GIRA_DALI_RESET_EVGS)
    window.frame(S.DALI_CONTINUE)
    first = window.device
    if change == "project":
        window.project.generation += 1
    elif change == "address":
        first.individual_address = "1.1.32"
    else:
        window.device = _other_gateway()
    window.frame()
    assert M.GIRA_DALI_RESET_EVGS.removesuffix("…") not in window.messages
    await window.execute(writes=True)
    window.frame()
    assert S.GIRA_DALI_NO_BUS_SCAN in window.messages
    assert not window.edits
    if change == "device":
        window.device = first
        window.frame()
        assert S.GIRA_DALI_NO_BUS_SCAN not in window.messages


async def test_a_programmed_line_is_stored_in_its_own_project(
    window: GiraWindow,
) -> None:
    """What programming read back goes into the project of the gateway, also while another
    device is shown, never into another project or a device that took its place."""
    first = window.device
    for change in ("", "project", "address", "application", "gone"):
        window.frame(M.DALI_PROGRAM_GROUPS)
        window.frame(S.DALI_CONTINUE)
        window.device = _other_gateway()
        with pytest.MonkeyPatch.context() as patch:
            if change == "project":
                window.project.generation += 1
            elif change == "address":
                patch.setattr(first, "individual_address", "1.1.32")
            elif change == "application":
                patch.setattr(first.app, "id", "M-0008_A-C030-21-8D1A-O000A")
            elif change == "gone":
                patch.setattr(window.project, "find_device_by_node_id", lambda _: None)
            await window.execute(writes=True)
            assert len(window.edits) == (0 if change else 1), change
        window.frame()
        window.device = first
        window.frame()
        assert len(window.edits) == (0 if change else 1), change
        window.edits.clear()


async def test_groups_changed_while_they_are_programmed_stay(
    project_window: GiraWindow,
) -> None:
    """The window does not lock the project for MCP meanwhile."""
    window = project_window
    line = read_project_line(window.device, 0)
    assert line is not None
    window.gateway._tables[11, PID_EVG_ADDRESSES] = (line.long_addresses_raw, 3)
    window.frame(M.DALI_PROGRAM_GROUPS)
    window.frame(S.DALI_CONTINUE)
    edit_ecg_groups(window.project, window.device, 0, 5, (7,), label="Edit")
    await window.execute(writes=True)
    window.device = window.project.devices[0]
    saved = read_project_line(window.device, 0)
    assert saved is not None
    assert saved.groups == {1: (0,), 7: (5,)}
    assert saved.project_id.raw == window.gateway._tables[11, PID_PROJECT_DEVICE_ID][0]
    window.frame()
    assert S.GIRA_DALI_DIFFERS in window.messages


async def test_a_line_that_cannot_be_saved_is_told(
    window: GiraWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(*_: Any, **__: Any) -> None:
        raise ValueError("The device is being programmed")

    window.frame(M.DALI_PROGRAM_GROUPS)
    window.frame(S.DALI_CONTINUE)
    monkeypatch.setattr(window.project, "edit_params", refused)
    with pytest.raises(ValueError, match="being programmed"):
        await window.execute(writes=True)
    # As the queue does when saving fails.
    window.queued[-1][1].message = "The device is being programmed"
    window.queued[-1][1].state = OperationState.FAILED
    window.frame()
    assert "The device is being programmed" in window.messages
    window.frame(M.SIEMENS_DALI_SCAN_BUS)
    assert window.clicked


@pytest.mark.parametrize("end", ["undo", "download"])
def test_the_download_is_asked_for_only_while_it_is_needed(
    project_window: GiraWindow, end: str
) -> None:
    window = project_window
    node_id = window.device.node_id

    def asked() -> bool:
        window.device = window.project.devices[0]
        window.frame(connected=False)
        return S.GIRA_DALI_DOWNLOAD_NEEDED in window.messages

    window.project.record_download(node_id, "full")
    assert not asked()
    window.inputs[_TARGET] = 9
    window.frame(S.GIRA_DALI_MOVE_OR_SWAP, connected=False)
    assert asked()
    if end == "undo":
        assert window.project.undo()
    else:
        window.project.record_download(node_id, "par")
    assert not asked()
    if end == "undo":
        assert window.project.redo()
        assert asked()


async def test_types_the_gateway_has_wrong_ask_for_a_download(
    window: GiraWindow,
) -> None:
    """Also when nothing in the project has changed."""
    window.project.pending_downloads = dict
    window.inputs[_TARGET] = 9
    window.frame(S.GIRA_DALI_MOVE_OR_SWAP)
    window.frame(M.GIRA_DALI_PROGRAM_SHORT_ADDRESSES)
    assert S.GIRA_DALI_DOWNLOAD_NEEDED not in window.messages
    window.frame(S.DALI_CONTINUE)
    await window.execute(writes=True)
    window.frame()
    assert S.GIRA_DALI_DOWNLOAD_NEEDED in window.messages
    window.project.dali_lamps.downloaded(30)
    window.frame()
    assert S.GIRA_DALI_DOWNLOAD_NEEDED not in window.messages


async def test_a_search_asks_for_another_project_id_also_after_a_download(
    window: GiraWindow,
) -> None:
    window.gateway._tables[11, PID_PROJECT_DEVICE_ID] = (bytes([26, 1, 2, 3, 4, 5]), 6)
    window.frame(M.SIEMENS_DALI_SCAN_BUS)
    await window.execute(writes=False)
    window.project.dali_lamps.downloaded(30)
    window.frame(M.GIRA_DALI_SEARCH_NEW)
    assert window.clicked and not window.pending
    assert S.GIRA_DALI_CONFIRM_SEARCH_NEW in window.messages


async def test_a_scan_from_before_a_download_is_not_saved(window: GiraWindow) -> None:
    window.gateway._tables[11, PID_EVG_GROUP_ASSIGNMENTS] = (
        encode_group_assignments({9: (0,)}),
        8,
    )
    window.frame(M.SIEMENS_DALI_SCAN_BUS)
    await window.execute(writes=False)
    window.frame()
    assert S.GIRA_DALI_GROUPS_OUTDATED not in window.messages
    assert S.GIRA_DALI_DIFFERS in window.messages
    window.project.dali_lamps.downloaded(30)
    window.frame(S.GIRA_DALI_SYNC_TO_PROJECT)
    assert not window.clicked and not window.edits
    # No comparison with what the gateway had.
    for text in (
        S.GIRA_DALI_DIFFERS,
        S.GIRA_DALI_IN_SYNC,
        S.GIRA_DALI_STATUS_CHANGED,
        S.GIRA_DALI_STATUS_MATCH,
    ):
        assert text not in window.messages
    assert S.GIRA_DALI_GROUPS_OUTDATED in window.messages
    window.frame(M.SIEMENS_DALI_SCAN_BUS)
    await window.execute(writes=False)
    window.frame(S.GIRA_DALI_SYNC_TO_PROJECT)
    assert window.clicked and window.edits


async def test_a_late_failure_is_shown_only_at_its_device(window: GiraWindow) -> None:
    window.frame(M.SIEMENS_DALI_SCAN_BUS)
    first, window.device = window.device, _other_gateway()
    window.end(OperationState.FAILED, "No answer")
    window.frame()
    assert "No answer" not in window.messages
    window.device = first
    window.frame()
    assert "No answer" in window.messages


async def test_a_question_is_not_answered_for_another_device(
    window: GiraWindow,
) -> None:
    window.frame(M.GIRA_DALI_RESET_EVGS)
    window.device = _other_gateway()
    window.frame(S.DALI_CONTINUE)
    assert not window.clicked and not window.pending


# --- nothing may be sent -----------------------------------------------------------------------


@pytest.mark.parametrize("tab", ["ecg", "groups", "single", "scenes"])
@pytest.mark.parametrize("without", ["connection", "address"])
def test_without_a_connection_nothing_starts_and_the_window_says_so(
    window: GiraWindow, tab: str, without: str
) -> None:
    connected = without != "connection"
    _choose(window, tab)
    if without == "address":
        window.device.individual_address = ""
    for button, skip in [
        *[(button, skip) for t, _, button, skip, _ in _ON_THE_GATEWAY if t == tab],
        *[(button, skip) for t, button, skip, *_ in _READS if t == tab],
        *[(button, 0) for button, *_ in _COMMISSIONING],
        (M.SIEMENS_DALI_SCAN_BUS, 0),
        (S.GIRA_DALI_READ_LIVE_STATE, 0),
        (S.GIRA_DALI_AUTO_BLINK, 0),
        (S.GIRA_DALI_AUTO_IDENTIFY, 0),
    ]:
        window.frame(button, skip=skip, connected=connected)
        assert not window.clicked, button
        assert S.GIRA_DALI_CONNECT_FIRST in window.messages
    assert not window.pending


def test_a_question_cannot_be_answered_once_the_connection_ended(
    window: GiraWindow,
) -> None:
    window.frame(M.GIRA_DALI_RESET_EVGS)
    window.frame(S.DALI_CONTINUE, connected=False)
    assert not window.clicked and not window.pending
    assert S.GIRA_DALI_CONNECT_FIRST in window.messages
    window.frame(S.DALI_CANCEL, connected=False)
    assert window.clicked


def test_block_bus_writes_sends_nothing_and_the_window_says_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection: Any = ConnectionService()
    connection.set_logger(Logger(LogService(), "connection"))
    connection._xknx = object()
    connection.block_bus_writes = True
    started: list[Any] = []

    def run_async(coro: Any) -> None:
        coro.close()
        started.append(coro)

    monkeypatch.setattr(connection, "run_async", run_async)
    with imgui_screen():
        window = GiraWindow(monkeypatch)
        plugin = _queued_plugin(window.project, connection)
        window.panel = ui.GiraDaliPanel(plugin._run_gira_dali, window.project)
        window.frame(M.DALI_SWITCH_ON)
        assert window.clicked
        window.frame()
        assert any("Block Bus Writes" in text for text in window.messages)
        window.frame(M.GIRA_DALI_RESET_EVGS)
        window.frame(S.DALI_CONTINUE)
        assert window.clicked
        window.frame()
        assert any("Block Bus Writes" in text for text in window.messages)
        assert not started
        # Reading stays possible.
        window.frame(M.SIEMENS_DALI_SCAN_BUS)
        assert len(started) == 1


def test_a_device_that_is_gone_does_not_block_the_window() -> None:
    project: Any = SimpleNamespace(
        generation=1, find_device_by_node_id=lambda _node_id: None
    )
    plugin = _queued_plugin(project, SimpleNamespace())
    ended: list[bool] = []
    device: Any = SimpleNamespace(node_id=30)
    assert (
        plugin._run_gira_dali(device, None, "", lambda: ended.append(True), True)
        is None
    )
    assert ended == [True]


# --- sensors found on the bus ------------------------------------------------------------------


async def test_the_sensors_of_the_scan_are_listed(window: GiraWindow) -> None:
    table = encode_long_addresses([0xABCDEF] + [UNASSIGNED_LONG_ADDRESS] * 63)
    window.gateway._tables[(11, PID_CONTROL_DEVICE_ADDRESSES)] = (table, 3)
    window.frame(M.SIEMENS_DALI_SCAN_BUS)
    await window.execute(writes=False)
    window.frame()
    assert "0xABCDEF" in window.messages
