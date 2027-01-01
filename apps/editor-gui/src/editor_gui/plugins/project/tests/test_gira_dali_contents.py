"""What the Gira DALI window shows for its lamps, groups, single devices and sensors, and which of
its controls can be used."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from typing import Any

import pytest

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.gira_gateway import GiraGatewayPanel
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.dali.gira import encode_ibn_b64
from xknxeditor.dali.gira_model import (
    PID_COMMISSIONING,
    PID_CONTROL_DEVICE_ADDRESSES,
    PID_PROJECT_DEVICE_ID,
    GiraCommissioningCommand,
    GiraFunctionState,
)

from .gira_dali_lines_support import (
    Lamps,
    Types,
    add_second_line,
    configure_second_line,
    name_ecgs,
    set_bus,
    set_line,
    set_sensors,
    show_groups_only,
)
from .gira_dali_window import LINE, GiraWindow
from .gira_dali_window import gira_window as gira_window

_KELVIN = f"{M.E64_COLOR_TEMPERATURE} (K)"
_RGB_VALUES = "RGB (0..255)"
_RGBW_VALUES = "RGBW (0..255)"
_COLOUR_CONTROLS = (_KELVIN, "RGB", "RGBW", _RGB_VALUES, _RGBW_VALUES)
_EVERY_COLOUR = {_KELVIN, "RGB", "RGBW", _RGBW_VALUES}
_GROUP = f"{S.E64_GROUP}##test_grp"
_SINGLE = f"{S.E64_SINGLE_ECG}##test_sd"
_ADDRESS = f"{M.E64_SHORT_ADDRESS} (0..63)"
_GROUPS_FIELD = f"{S.E64_GROUPS} (1..32)"
_NAME_FIELD = f"{M.CONFIGURE_NAME}##edit_name"
_LAMPS = S.PLUGIN_PARAMS_COL_DETAILS
_SENSORS = S.E64_INSTANCE


def _colours(window: GiraWindow) -> set[str]:
    return {label for label in _COLOUR_CONTROLS if window.offers(label)}


# --- the controls for each kind of lamp --------------------------------------------------------


@pytest.mark.parametrize(
    ("types", "offered"),
    [
        (([8], [0x02]), {_KELVIN}),
        (([8], [0x80]), {"RGB", "RGBW", _RGBW_VALUES}),
        (([8], [0x82]), _EVERY_COLOUR),
        (([6], [0]), set[str]()),
        # Nothing is known of its colours, or of the lamp at all.
        (([8], [0]), _EVERY_COLOUR),
        (([], []), _EVERY_COLOUR),
    ],
    ids=["TW", "RGBW", "TW and RGBW", "dim only", "DT8 unknown", "unknown"],
)
def test_an_ecg_gets_the_colours_it_has(
    window: GiraWindow, types: Types, offered: set[str]
) -> None:
    set_line(window.values, {0: 0x111111}, {}, types={0: types})
    window.frame()
    assert _colours(window) == offered
    assert (M.E64_COLOR in window.headings) == bool(offered)
    # Brightness has every one.
    assert window.usable(f"{S.E64_APPLY}##brightness")


async def test_an_rgb_ecg_gets_no_rgbw_command(window: GiraWindow) -> None:
    """Also when RGBW is still chosen from an ECG that has it."""
    set_line(
        window.values,
        {0: 0x111111, 1: 0x222222},
        {},
        types={0: ([8], [0x80]), 1: ([8], [0x60])},
    )
    window.frame("RGBW")
    assert window.offers(_RGBW_VALUES)
    window.inputs[_ADDRESS] = 1
    window.frame()
    window.frame()
    assert _colours(window) == {_RGB_VALUES}
    window.inputs[_RGB_VALUES] = [1, 2, 3]
    window.frame(S.E64_TEST)
    await window.execute(writes=True)
    window.frame(_READ)
    await window.execute(writes=False)
    assert window.gateway.sent == [
        (11, bytes([17, 2, 0, 1, 2, 3, 0, 254])),
        (11, bytes([18, 2, 0, 0, 0, 0, 0, 0])),
    ]


def test_a_short_address_without_an_ecg_gets_every_colour(window: GiraWindow) -> None:
    set_line(window.values, {0: 0x111111}, {}, types={0: ([6], [0])})
    window.inputs[_ADDRESS] = 9
    window.frame()
    window.frame()
    assert _colours(window) == _EVERY_COLOUR


_CHANNELS: list[tuple[str, str, set[str]]] = [
    # the tab, the type in the project, the colours
    ("groups", "0", set()),
    ("groups", "1", {_KELVIN}),
    ("groups", "2", {_RGB_VALUES}),
    ("groups", "3", {_RGBW_VALUES}),
    ("single", "4", set()),
    ("single", "6", {_KELVIN}),
    ("single", "7", {_RGB_VALUES}),
    ("single", "8", {_RGBW_VALUES}),
    ("single", "254", _EVERY_COLOUR),
]


@pytest.mark.parametrize(
    ("tab", "scope", "offered"), _CHANNELS, ids=[f"{t} {s}" for t, s, _ in _CHANNELS]
)
def test_a_group_or_single_device_gets_the_colours_of_its_type(
    window: GiraWindow, tab: str, scope: str, offered: set[str]
) -> None:
    ref = "1_P-277_R-429" if tab == "groups" else "10_P-274_R-426"
    window.values[f"MD-1_M-4_MI-{ref}"] = scope
    window.tab = tab
    window.frame()
    assert _colours(window) == offered
    assert window.usable(f"{S.E64_APPLY}##ch_b_set")


@pytest.mark.parametrize(
    ("scope", "sent"),
    [("2", [27, 0, 1, 0, 1, 2, 3, 0]), ("3", [27, 0, 1, 1, 1, 2, 3, 4])],
    ids=["RGB", "RGBW"],
)
async def test_a_group_is_sent_the_colour_of_its_type(
    window: GiraWindow, scope: str, sent: list[int]
) -> None:
    """Whatever was chosen for a lamp."""
    set_line(window.values, {0: 0x111111}, {})
    window.frame("RGB" if scope == "3" else "RGBW")
    window.values["MD-1_M-4_MI-1_P-277_R-429"] = scope
    window.project.revision += 1
    window.tab = "groups"
    window.inputs[_RGB_VALUES if scope == "2" else _RGBW_VALUES] = [1, 2, 3, 4][
        : int(scope) + 1
    ]
    window.frame(S.E64_TEST)
    await window.execute(writes=True)
    assert window.gateway.funcs == [bytes(sent)]


@pytest.mark.parametrize(
    ("mode", "offered"), [("1", False), ("2", False), ("3", True), ("4", True)]
)
def test_single_devices_are_offered_where_the_line_has_them(
    window: GiraWindow, mode: str, offered: bool
) -> None:
    window.values["R_MODE"] = mode
    show_groups_only(window)
    window.tab = "single"
    window.frame()
    assert window.offers(f"{S.E64_SINGLE_ECG}###gira_test_single") == offered
    assert window.offers(f"{S.E64_SINGLE_ECG} (1..64)") == offered


# --- central addressing ------------------------------------------------------------------------


def test_central_addressing_leaves_out_the_groups(window: GiraWindow) -> None:
    window.frame()
    assert M.GIRA_DALI_CENTRAL_MODE not in window.messages
    window.values["R_MODE"] = "0"
    window.project.revision += 1
    window.frame()
    assert M.GIRA_DALI_CENTRAL_MODE in window.messages
    for label in (S.GIRA_DALI_ALLOW_MULTI_GROUP, S.GIRA_DALI_ASSIGN):
        assert not window.offers(label)
    assert not window.usable(_GROUPS_FIELD)
    assert not window.usable(f"{S.E64_APPLY}##edit_groups")
    # The rest stays.
    assert len(window.rows(_LAMPS)) == 1
    assert window.usable(S.GIRA_DALI_AUTO_BLINK)
    assert window.usable(S.GIRA_DALI_MOVE_OR_SWAP)


# --- the tables --------------------------------------------------------------------------------


async def test_the_lamp_table_shows_the_project_and_the_gateway(
    window: GiraWindow,
) -> None:
    led: Types = ([6], [0])
    name_ecgs(window, {0: "Mirror", 5: ""})
    types = {5: led, 7: led}
    groups = {1: (0,), 17: (0,), 9: (5,)}
    set_line(
        window.values, {0: 0x111111, 5: 0x555555, 6: 0x666666}, groups, types=types
    )
    window.frame()
    assert window.columns(_LAMPS) == [
        S.SIEMENS_DALI_COL_SHORT_ADDRESS,
        M.CONFIGURE_NAME,
        S.DALI_COL_LONG_ADDRESS,
        S.SIEMENS_DALI_COL_TYPE,
        S.E64_GROUPS,
        M.E64_BRIGHTNESS,
        M.E64_STATUS,
        _LAMPS,
    ]
    project = [
        ["0", "Mirror", "0x111111", "DT8 Colour (Tc, RGBW)", "1 (Bad), 17 (Accent)"],
        ["5", "-", "0x555555", "DT6 LED", "9"],
        ["6", "-", "0x666666", "DT8 Colour (Tc, RGBW)", "-"],
    ]
    unread = ["-", "-"]
    assert window.rows(_LAMPS) == [[*row, *unread, "-"] for row in project]
    # ECG 5 has another group there, 6 is missing and 7 is not in the project.
    set_bus(
        window,
        {0: 0x111111, 5: 0x555555, 7: 0x777777},
        {1: (0,), 17: (0,), 8: (5,)},
        types,
    )
    await window.scan()
    found = ["7", "-", "0x777777", "DT6 LED", "-"]
    status = (
        M.GIRA_DALI_STATUS_MATCH,
        M.GIRA_DALI_STATUS_CHANGED,
        M.GIRA_DALI_STATUS_ONLY_PROJECT,
        M.GIRA_DALI_STATUS_ONLY_BUS,
    )
    assert window.rows(_LAMPS) == [
        [*row, *unread, text]
        for row, text in zip([*project, found], status, strict=True)
    ]
    assert [window.tone(text) for text in status] == ["success", *["warning"] * 3]


async def test_the_lamp_table_tells_faults_and_the_tooltip_every_state(
    window: GiraWindow,
) -> None:
    lamps = {sa: 0x100000 + sa for sa in range(6)}
    set_line(window.values, lamps, {})
    window.gateway = Lamps({0: 0x04, 2: 0x47, 3: 0x01, 4: 0xBC}, failing=(5,))
    window.frame(M.GIRA_DALI_READ_LIVE_STATE)
    await window.execute(writes=False)
    window.frame()
    on, missing = M.GIRA_DALI_LAMP_ON, M.GIRA_DALI_FAULT_MISSING
    gear, lamp = M.GIRA_DALI_FAULT_GEAR, M.GIRA_DALI_FAULT_LAMP
    assert [row[5:7] for row in window.rows(_LAMPS)] == [
        ["200", on],
        ["200", S.E64_OFF],
        ["200", f"{missing}, {gear}, {lamp}"],
        ["200", gear],
        ["200", on],
        ["-", M.LOAD_STATE_ERROR],
    ]
    assert window.tone(on) == "success"
    assert window.tone(gear) == window.tone(M.LOAD_STATE_ERROR) == "error"
    for shown, tooltips in (
        (
            on,
            [
                on,
                ", ".join(
                    (
                        on,
                        M.GIRA_DALI_FLAG_LIMIT_ERROR,
                        M.GIRA_DALI_FLAG_FADE_RUNNING,
                        M.GIRA_DALI_FLAG_RESET_STATE,
                        M.GIRA_DALI_FLAG_POWER_CYCLE,
                    )
                ),
            ],
        ),
        (gear, [f"{gear}, {S.E64_OFF}"]),
        (f"{missing}, {gear}, {lamp}", [f"{missing}, {gear}, {lamp}, {on}"]),
        (M.LOAD_STATE_ERROR, [M.LOAD_STATE_ERROR]),
    ):
        window.frame(hover=shown)
        assert window.tooltips == tooltips


def test_a_line_without_lamps_says_so(window: GiraWindow) -> None:
    set_line(window.values, {}, {})
    window.frame()
    assert M.E64_NO_ENTRIES in window.messages
    assert not window.rows(_LAMPS)


def test_the_assignment_area_lists_members_and_single_devices(
    window: GiraWindow,
) -> None:
    name_ecgs(window, {0: "Mirror", 9: "Spot"})
    set_line(window.values, {0: 0x111111, 5: 0x555555, 9: 0x999999}, {1: (0, 5)})
    window.values["MD-1_M-4_MI-2_P-9_R-11"] = ""
    window.frame()
    assert window.shown("Groups") == [
        ("Groups", "tree node", "1: Bad [TW] (2)", True),
        ("Groups", "button", S.GIRA_DALI_ASSIGN, False),  # ECG 0 is in it
        ("Groups", "text", "SA 0 (Mirror)", True),
        ("Groups", "button", S.GIRA_DALI_UNASSIGN, True),
        ("Groups", "text", "SA 5", True),
        ("Groups", "button", S.GIRA_DALI_UNASSIGN, True),
        ("Groups", "tree node", "Group 17 [RGBW] (0)", True),
        ("Groups", "button", S.GIRA_DALI_ASSIGN, True),
        ("Groups", "text", S.E64_UNASSIGNED, True),
    ]
    single = S.E64_SINGLE_ECG
    window.frame("9##ecg_row_9")
    window.frame()
    assert window.shown(single) == [
        (single, "text", M.GIRA_DALI_SINGLE_DEVICE_KEEPS_ADDRESS, True),
        (single, "text", "1: Mirror Spot [DT8 Tc] -> SA 9 (Spot)", True),
        (single, "button", S.GIRA_DALI_ASSIGN, False),  # it has ECG 9
        (single, "text", "2: Step Light [Universal] -> SA 4", True),
        (single, "button", S.GIRA_DALI_ASSIGN, True),
    ]


def test_the_sensor_table_shows_names_and_instances(window: GiraWindow) -> None:
    window.frame()
    assert not window.rows(_SENSORS)
    set_sensors(window.values, {1: (0xAAAAA1, [3, 4]), 4: (0xAAAAA4, [])})
    window.project.revision += 1
    window.frame()
    assert window.columns(_SENSORS) == [
        S.SIEMENS_DALI_COL_SHORT_ADDRESS,
        M.CONFIGURE_NAME,
        S.DALI_COL_LONG_ADDRESS,
        _SENSORS,
    ]
    assert window.rows(_SENSORS) == [
        ["1", "Hallway", "0xAAAAA1", "0: 3 (Presence), 1: 4 (Light sensor)"],
        ["4", "-", "0xAAAAA4", "-"],
    ]


# --- notices -----------------------------------------------------------------------------------


async def test_a_gateway_still_commissioning_is_told(window: GiraWindow) -> None:
    await window.scan()
    assert S.GIRA_DALI_GATEWAY_BUSY not in window.messages
    running = [
        GiraCommissioningCommand.SEARCH_DALI_EVGS,
        0,
        0,
        GiraFunctionState.ACTIVE,
    ]
    window.gateway._tables[11, PID_COMMISSIONING] = (bytes(running), 4)
    await window.scan()
    assert S.GIRA_DALI_GATEWAY_BUSY in window.messages


async def test_the_project_ids_are_shown_and_compared(window: GiraWindow) -> None:
    saved = f"{S.GIRA_DALI_SAVED_PROJECT_ID}: 2026-10-18 12:29:49"
    on_bus = f"{S.GIRA_DALI_BUS_PROJECT_ID}: "
    window.frame()
    assert saved in window.messages
    assert not any(text.startswith(on_bus) for text in window.messages)
    await window.scan()
    assert {saved, f"{on_bus}2026-10-18 12:29:49"} <= set(window.messages)
    assert M.GIRA_DALI_PROJECT_ID_MISMATCH not in window.messages
    window.gateway._tables[11, PID_PROJECT_DEVICE_ID] = (bytes(6), 6)
    await window.scan()
    assert {saved, f"{on_bus}-", M.GIRA_DALI_PROJECT_ID_MISMATCH} <= set(
        window.messages
    )


async def test_a_line_that_cannot_be_read_from_the_project_is_told(
    window: GiraWindow,
) -> None:
    window.values["R_0_2"] = encode_ibn_b64(b"\x01\x02\x03")
    window.frame()
    told = "Expected 192 bytes for IBN Langadressen, got 3"
    assert window.tone(told) == "error"
    assert M.E64_NO_ENTRIES in window.messages
    for label in (
        f"{S.E64_APPLY}##edit_groups",
        S.GIRA_DALI_MOVE_OR_SWAP,
        f"{S.E64_REMOVE}##remove_ecg",
        M.DALI_PROGRAM_GROUPS,
        M.GIRA_DALI_PROGRAM_SHORT_ADDRESSES,
    ):
        assert not window.usable(label), label
    # The gateway can still be read and searched.
    await window.scan()
    assert told in window.messages
    assert len(window.rows(_LAMPS)) == 1
    assert window.usable(M.GIRA_DALI_SEARCH_NEW)


# --- another line ------------------------------------------------------------------------------


def test_another_line_brings_its_own_options_group_and_single_device(
    window: GiraWindow,
) -> None:
    configure_second_line(window)
    options = (
        S.GIRA_DALI_COMPAT_MODE,
        S.GIRA_DALI_ADAPT_BRIGHTNESS,
        S.GIRA_DALI_ALLOW_MULTI_GROUP,
    )

    def shown() -> tuple[Any, ...]:
        chosen: list[str] = []
        for tab, label in (("groups", _GROUP), ("single", _SINGLE)):
            window.tab = tab
            window.frame()
            chosen.append(window.value(label))
        return *(window.value(option) for option in options), *chosen

    first = (True, False, True, "1: Bad [TW]", "1: Mirror Spot [DT8 Tc]")
    assert shown() == first
    # What is chosen here stays only until another line is.
    window.frame(S.GIRA_DALI_COMPAT_MODE)
    for tab, label in (("groups", _GROUP), ("single", _SINGLE)):
        window.tab = tab
        window.inputs[label] = 1
        window.frame()
    changed = (False, False, True, "17: Accent [RGBW]", "2: Step Light [Universal]")
    assert shown() == changed
    window.inputs[LINE] = 1
    assert shown() == (False, True, False, "3: Hall [DIM]", "1: Door [Universal]")
    window.inputs[LINE] = 0
    assert shown() == first


def test_the_first_group_is_chosen_where_group_1_is_missing(window: GiraWindow) -> None:
    arguments = window.device.dynamic_ui.get_module_instance_arguments()
    arguments["MD-1_M-4_MI-1"][0] = ("MD-1_A-3", "6")
    window.device.dynamic_ui.get_module_instance_arguments = lambda: arguments
    window.tab = "groups"
    window.frame()
    assert window.value(_GROUP) == "6: Bad [TW]"


# --- edits that are refused, and what is kept --------------------------------------------------


@pytest.mark.parametrize(
    ("field", "entered", "button", "told"),
    [
        (_GROUPS_FIELD, "1, foo", f"{S.E64_APPLY}##edit_groups", "foo"),
        (_GROUPS_FIELD, "33", f"{S.E64_APPLY}##edit_groups", "1..32"),
        (_NAME_FIELD, "x" * 50, f"{S.E64_APPLY}##edit_name", "maximum length"),
    ],
    ids=["no number", "no group", "long name"],
)
def test_a_refused_entry_is_told_until_it_is_corrected(
    window: GiraWindow, field: str, entered: str, button: str, told: str
) -> None:
    name_ecgs(window, {0: "Mirror"})
    window.inputs[field] = entered
    window.frame(button, connected=False)
    assert window.clicked and not window.edits
    window.frame(connected=False)
    assert any(told in text for text in window.messages)
    assert window.value(field) == entered
    window.inputs[field] = "1"
    window.frame(button, connected=False)
    window.frame(connected=False)
    assert not any(told in text for text in window.messages)


_READ = M.E64_BUS_ACTIONS["read"]


def _status(window: GiraWindow) -> list[str]:
    """What was read from the gateway, as the test tabs show it."""
    return [text for text in window.messages if text.startswith(f"{M.E64_STATUS}: ")]


async def test_what_was_read_of_a_single_device_is_shown_together(
    window: GiraWindow,
) -> None:
    """Brightness, color temperature and color are three answers of the gateway."""
    window.tab = "single"
    window.inputs[_SINGLE] = 1  # has every color
    window.frame()
    read = (
        (f"{_READ}##ch_b_read", 0, f"{M.E64_STATUS}: 150"),
        (_READ, 0, f"{M.E64_STATUS}: 3500 K"),
        (_READ, 1, f"{M.E64_STATUS}: 1, 2, 3, 4"),
    )
    shown: set[str] = set()
    for button, skip, status in (*read, *read):
        window.frame(button, skip=skip)
        await window.execute(writes=False)
        window.frame()
        shown.add(status)
        assert set(_status(window)) == shown


async def test_live_values_belong_to_their_line_until_the_next_scan(
    window: GiraWindow,
) -> None:
    set_line(window.values, {0: 0x111111}, {})
    add_second_line(window)
    for button, skip in ((M.GIRA_DALI_READ_LIVE_STATE, 0), (_READ, 0), (_READ, 1)):
        window.frame(button, skip=skip)
        await window.execute(writes=False)
    window.tab = "groups"
    window.frame(f"{_READ}##ch_b_read")
    await window.execute(writes=False)

    def shown() -> tuple[list[str], int, int]:
        """The lamp's row, and how much the tabs for a lamp and a group show."""
        status: list[int] = []
        for window.tab in ("ecg", "groups"):
            window.frame()
            status.append(len(_status(window)))
        return window.rows(_LAMPS)[0][5:7], status[0], status[1]

    read, nothing = (["200", M.GIRA_DALI_LAMP_ON], 3, 1), (["-", "-"], 0, 0)
    assert shown() == read
    for line, expected in ((1, nothing), (0, read)):
        window.inputs[LINE] = line
        window.frame()
        assert shown() == expected
    # A scan of the other line leaves them.
    window.inputs[LINE] = 1
    window.frame()
    await window.scan()
    window.inputs[LINE] = 0
    window.frame()
    assert shown() == read
    await window.scan()
    assert shown() == nothing


async def test_a_scan_is_not_kept_for_another_individual_address(
    window: GiraWindow,
) -> None:
    await window.scan()
    assert S.GIRA_DALI_NO_BUS_SCAN not in window.messages
    window.device.individual_address = "1.1.31"
    window.frame()
    assert S.GIRA_DALI_NO_BUS_SCAN in window.messages


def test_the_project_is_read_again_only_after_a_change(window: GiraWindow) -> None:
    reads: list[str] = []
    read = window.device.dynamic_ui.get_parameter_ref

    def noted(ref: str) -> Any:
        reads.append(ref)
        return read(ref)

    window.device.dynamic_ui.get_parameter_ref = noted
    window.frame()
    assert reads
    reads.clear()
    window.frame()
    assert not reads
    window.project.revision += 1
    window.frame()
    assert reads


# --- the toolbar -------------------------------------------------------------------------------

_TOOLBAR = (
    M.SIEMENS_DALI_SCAN_BUS,
    M.GIRA_DALI_READ_LIVE_STATE,
    f"{M.DALI_ALL_ON}##toolbar_all_on",
    f"{M.DALI_ALL_OFF}##toolbar_all_off",
    S.GIRA_DALI_SYNC_TO_PROJECT,
)


def _toolbar(window: GiraWindow) -> list[bool]:
    return [window.usable(label) for label in _TOOLBAR]


async def test_the_toolbar_offers_what_is_possible(window: GiraWindow) -> None:
    window.frame()
    assert _toolbar(window) == [True, True, True, True, False]  # nothing read yet
    window.frame(connected=False)
    assert _toolbar(window) == [False] * 5
    await window.scan()
    assert _toolbar(window) == [
        True,
        True,
        True,
        True,
        False,
    ]  # the same as the project
    set_bus(window, {0: 0x111111}, {})
    await window.scan()
    assert _toolbar(window) == [True] * 5
    # The project can be edited without the gateway.
    window.frame(connected=False)
    assert _toolbar(window) == [False, False, False, False, True]
    window.frame(M.DALI_SWITCH_ON)
    window.frame()
    assert _toolbar(window) == [False] * 5
    assert not window.usable(LINE)


def test_no_live_state_is_read_without_lamps(window: GiraWindow) -> None:
    set_line(window.values, {}, {})
    window.frame()
    assert _toolbar(window) == [True, False, True, True, False]


# --- the application ---------------------------------------------------------------------------


async def test_an_application_without_control_devices_has_no_section_for_them(
    window: GiraWindow,
) -> None:
    window.frame()
    labels = (
        f"{M.GIRA_DALI_IDENTIFY}##sensor_ident",
        M.GIRA_DALI_SEARCH_SENSORS_NEW,
        M.GIRA_DALI_RESET_SENSORS,
    )
    assert all(window.offers(label) for label in labels)
    window.device.app.id = "M-0008_A-C030-21-8D1A-O000A"
    # Such a gateway has no table of them either.
    del window.gateway._tables[11, PID_CONTROL_DEVICE_ADDRESSES]
    await window.scan()
    assert not any(window.offers(label) for label in labels)
    assert not any("Control Devices" in section for section, *_ in window.shown())
    assert S.GIRA_DALI_IN_SYNC in window.messages


def test_a_gira_gateway_gets_its_own_panel(
    window: GiraWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn: list[tuple[GiraGatewayPanel, Any, bool]] = []

    def render(panel: GiraGatewayPanel, device: Any, *, connected: bool) -> None:
        drawn.append((panel, device, connected))

    monkeypatch.setattr(GiraGatewayPanel, "render", render)
    window.frame()
    assert not drawn
    window.device.app.id = "M-0008_A-C020-11-0000"
    window.frame()
    window.frame(connected=False)
    assert not window.items
    assert [(device, connected) for _, device, connected in drawn] == [
        (window.device, True),
        (window.device, False),
    ]
    # One panel, which keeps what was entered, with the queue and the project of the window.
    panel = drawn[0][0]
    assert drawn[1][0] is panel
    assert panel.run == window.queue and panel.project is window.project


@pytest.mark.parametrize("app_id", [None, "M-0008_A-1234-22-8D1A"])
def test_another_application_gets_nothing(
    window: GiraWindow, app_id: str | None
) -> None:
    if app_id is None:
        window.device.app = None
    else:
        window.device.app.id = app_id
    window.frame()
    assert not window.items
