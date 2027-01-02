"""What the DALI (Gira) tab says about a lamp, a difference and a question."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from xknxeditor.app.plugins.project.messages import S
from xknxeditor.dali.gira import (
    GiraChannelState,
    GiraColourType,
    GiraEvgColour,
    GiraEvgLiveState,
)

if TYPE_CHECKING:
    from xknxeditor.app.programming_gira_dali import Action

Tone = Literal["success", "warning", "error", "muted"]


def _faults(state: GiraEvgLiveState) -> list[str]:
    return [
        text
        for fault, text in (
            (state.missing_short_address, S.GIRA_DALI_FAULT_MISSING),
            (state.gear_failure, S.GIRA_DALI_FAULT_GEAR),
            (state.lamp_failure, S.GIRA_DALI_FAULT_LAMP),
        )
        if fault
    ]


def live_status(state: GiraEvgLiveState) -> tuple[str, Tone]:
    """The state of a lamp in a word, and its tone."""
    if state.state_error:
        return S.LOAD_STATE_ERROR, "error"
    if not state.state_complete:
        return "-", "muted"
    if faults := _faults(state):
        return ", ".join(faults), "error"
    if state.lamp_on:
        return S.GIRA_DALI_LAMP_ON, "success"
    return S.GIRA_DALI_LAMP_OFF, "muted"


def live_status_details(state: GiraEvgLiveState) -> str:
    """All eight status bits of a lamp."""
    if state.state_error:
        return S.LOAD_STATE_ERROR
    if not state.state_complete:
        return "-"
    flags = _faults(state)
    flags.append(S.GIRA_DALI_LAMP_ON if state.lamp_on else S.GIRA_DALI_LAMP_OFF)
    flags += [
        text
        for flag, text in (
            (state.limit_error, S.GIRA_DALI_FLAG_LIMIT_ERROR),
            (state.fade_running, S.GIRA_DALI_FLAG_FADE_RUNNING),
            (state.reset_state, S.GIRA_DALI_FLAG_RESET_STATE),
            (state.power_cycle_seen, S.GIRA_DALI_FLAG_POWER_CYCLE),
        )
        if flag
    ]
    return ", ".join(flags)


def diff_status(status: str | None) -> tuple[str, Tone]:
    """How a lamp on the bus compares with the project; None for one without a difference."""
    match status:
        case None:
            return S.GIRA_DALI_STATUS_MATCH, "success"
        case "only_on_bus":
            return S.GIRA_DALI_STATUS_ONLY_BUS, "warning"
        case "only_in_project":
            return S.GIRA_DALI_STATUS_ONLY_PROJECT, "warning"
        case "changed":
            return S.GIRA_DALI_STATUS_CHANGED, "warning"
        case _:
            return "-", "muted"


def _colour(rgbw: tuple[int, int, int, int], kind: GiraColourType | None) -> str:
    return ", ".join(map(str, rgbw if kind == GiraColourType.RGBW else rgbw[:3]))


def lamp_colour(colour: GiraEvgColour) -> str:
    return _colour(
        (colour.red, colour.green, colour.blue, colour.white), colour.colour_type
    )


def channel_colour(state: GiraChannelState) -> str | None:
    """The colour read from a group or single device, None while none was read."""
    return None if state.colour is None else _colour(state.colour, state.colour_type)


def question(action: Action) -> str:
    """What the user is asked before ``action``."""
    return {
        "search_new": S.GIRA_DALI_CONFIRM_SEARCH_NEW,
        "search_full": S.GIRA_DALI_CONFIRM_SEARCH_FULL,
        "program_groups": S.GIRA_DALI_CONFIRM_PROGRAM_GROUPS,
        "program_short_addresses": S.GIRA_DALI_CONFIRM_PROGRAM_ADDRESSES,
        "delete_groups": S.GIRA_DALI_CONFIRM_DELETE_GROUPS,
        "reset_evgs": S.GIRA_DALI_CONFIRM_RESET_EVGS,
        "search_sensors_full": S.GIRA_DALI_CONFIRM_SEARCH_SENSORS_FULL,
        "reset_sensors": S.GIRA_DALI_CONFIRM_RESET_SENSORS,
    }[action]
