"""Gira DALI actions tests."""

from __future__ import annotations

from typing import Any

import pytest

from editor_gui.plugins.project.strings import S
from xknxeditor.app.gira_dali import read_project_line
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import OperationState
from xknxeditor.dali.gira import encode_ibn_b64
from xknxeditor.dali.gira_codecs import encode_group_assignments
from xknxeditor.dali.gira_model import (
    PID_COMMISSIONING,
    PID_EVG_ADDRESSES,
    PID_EVG_GROUP_ASSIGNMENTS,
    PID_PROJECT_DEVICE_ID,
    GiraCommissioningCommand,
)

from .gira_dali_window import GiraWindow
from .gira_dali_window import gira_window as gira_window


def test_offline_group_assignment_and_validation(window: GiraWindow) -> None:
    window.frame(M.SIEMENS_DALI_SCAN_BUS, connected=False)
    assert S.GIRA_DALI_CONNECT_FIRST in window.messages
    assert S.GIRA_DALI_NO_BUS_SCAN in window.messages
    window.frame(f"{S.GIRA_DALI_UNASSIGN}##u_0", connected=False)
    line = read_project_line(window.device, 0)
    assert line is not None and not line.groups
    window.frame(S.GIRA_DALI_ASSIGN, connected=False)
    line = read_project_line(window.device, 0)
    assert line is not None and line.groups == {1: (0,)}
    # Group 1 already contains this ECG. The next group requires RGBW.
    window.frame(S.GIRA_DALI_ASSIGN, connected=False)
    window.frame(connected=False)
    assert any("RGBW" in msg for msg in window.messages)
    assert len(window.edits) == 2
    assert not window.pending


def test_offline_move_and_remove_selected_ecg(window: GiraWindow) -> None:
    window.inputs[f"{S.GIRA_DALI_TARGET_SA} (0..63)"] = 63
    window.frame(S.GIRA_DALI_MOVE_OR_SWAP, connected=False)
    line = read_project_line(window.device, 0)
    assert line is not None and line.groups == {1: (63,)}
    assert line.ecgs[0].long_address == 0x0BB930
    window.frame(f"{S.E64_REMOVE}##remove_ecg", connected=False)
    line = read_project_line(window.device, 0)
    assert line is not None and not line.ecgs and not line.groups
    assert len(window.edits) == 2
    assert not window.pending


@pytest.mark.parametrize("addresses", [False, True])
async def test_programming_requires_confirmation_and_syncs_readback(
    window: GiraWindow, addresses: bool
) -> None:
    button = M.GIRA_DALI_PROGRAM_SHORT_ADDRESSES if addresses else M.DALI_PROGRAM_GROUPS
    prompt = (
        M.GIRA_DALI_CONFIRM_PROGRAM_ADDRESSES
        if addresses
        else M.GIRA_DALI_CONFIRM_PROGRAM_GROUPS
    )
    window.frame(button)
    assert prompt in window.messages
    window.frame(S.DALI_CANCEL)
    assert not window.pending and not window.edits

    window.frame(button)
    window.frame(S.DALI_CONTINUE)
    await window.execute(writes=True)
    assert len(window.edits) == 1
    writes = window.gateway.writes

    def payload(pid: int) -> bytes:
        return b"".join(data for _, prop, data in writes if prop == pid)

    line = read_project_line(window.device, 0)
    assert line is not None
    assert payload(PID_EVG_ADDRESSES) == (line.long_addresses_raw if addresses else b"")
    assert payload(PID_EVG_GROUP_ASSIGNMENTS) == line.groups_raw
    commands = [
        data[0]
        for _, pid, data in writes
        if pid == PID_COMMISSIONING and data[0] != GiraCommissioningCommand.LOCK
    ]
    assert commands == ([4, 3] if addresses else [3])
    window.frame()
    assert len(window.edits) == 1
    assert window.values["R_0_1"] == encode_ibn_b64(payload(PID_PROJECT_DEVICE_ID))
    assert S.GIRA_DALI_IN_SYNC in window.messages


async def test_an_ecg_keeps_its_types_at_its_new_short_address(
    window: GiraWindow,
) -> None:
    """The gateway leaves them at the old one until the next download."""
    window.inputs[f"{S.GIRA_DALI_TARGET_SA} (0..63)"] = 63
    window.frame(S.GIRA_DALI_MOVE_OR_SWAP)
    planned = read_project_line(window.device, 0)
    assert planned is not None and planned.ecgs[0].device_types == (8,)
    window.frame(M.GIRA_DALI_PROGRAM_SHORT_ADDRESSES)
    window.frame(S.DALI_CONTINUE)
    await window.execute(writes=True)
    window.frame()
    line = read_project_line(window.device, 0)
    assert line is not None and line.ecgs == planned.ecgs
    assert line.device_types_raw == planned.device_types_raw
    assert S.GIRA_DALI_DIFFERS in window.messages
    assert S.GIRA_DALI_DOWNLOAD_NEEDED in window.messages
    # Taking the scan over by hand does not bring in the types of the other ECG either.
    window.frame(S.GIRA_DALI_SYNC_TO_PROJECT)
    line = read_project_line(window.device, 0)
    assert line is not None and line.ecgs == planned.ecgs
    window.messages.clear()
    window.frame()
    assert S.GIRA_DALI_DOWNLOAD_NEEDED in window.messages


async def test_an_ecg_keeps_its_types_when_the_move_was_undone_meanwhile(
    window: GiraWindow,
) -> None:
    before = dict(window.values)
    window.inputs[f"{S.GIRA_DALI_TARGET_SA} (0..63)"] = 63
    window.frame(S.GIRA_DALI_MOVE_OR_SWAP)
    planned = read_project_line(window.device, 0)
    assert planned is not None
    window.frame(M.GIRA_DALI_PROGRAM_SHORT_ADDRESSES)
    window.frame(S.DALI_CONTINUE)
    window.values.update(before)
    await window.execute(writes=True)
    window.frame()
    line = read_project_line(window.device, 0)
    assert line is not None and line.ecgs == planned.ecgs


async def test_switches_target_selected_channel_and_broadcast(
    window: GiraWindow,
) -> None:
    window.tab = "groups"
    window.inputs[f"{S.E64_GROUP}##test_grp"] = 1
    window.frame(M.DALI_SWITCH_ON)
    await window.execute(writes=True)
    window.tab = "single"
    window.inputs[f"{S.E64_SINGLE_ECG}##test_sd"] = 1
    window.frame(M.DALI_SWITCH_OFF)
    await window.execute(writes=True)
    window.tab = "ecg"
    window.inputs[f"{M.E64_SHORT_ADDRESS} (0..63)"] = 42
    window.frame(M.DALI_SWITCH_ON)
    await window.execute(writes=True)
    window.inputs[f"{M.E64_BRIGHTNESS} (0..254)"] = 255
    window.frame(f"{S.E64_APPLY}##brightness")
    await window.execute(writes=True)
    window.frame(f"{M.DALI_ALL_OFF}##toolbar_all_off")
    await window.execute(writes=True)
    assert window.gateway.funcs == [
        bytes([20, 0, 17, 1]),
        bytes([20, 1, 2, 0]),
        bytes([10, 43, 1]),  # Short address 42 is ECG number 43.
        bytes([12, 43, 254]),
        bytes([10, 255, 0]),
    ]
    assert not window.edits


async def test_live_read_failure_is_visible_until_retry(
    window: GiraWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def timeout(*args: Any, **kwargs: Any) -> bytes:
        raise TimeoutError("Gateway timed out")

    with monkeypatch.context() as patch:
        patch.setattr(window.gateway, "function_property_raw", timeout)
        window.frame(M.E64_STATUS)
        window.frame(M.DALI_SWITCH_ON)
        assert M.E64_STATUS in window.messages
        with pytest.raises(TimeoutError):
            await window.execute(writes=False)
    window.frame(M.GIRA_DALI_READ_LIVE_STATE)
    assert "Gateway timed out" in window.messages
    await window.execute(writes=False)
    window.frame()
    assert "Gateway timed out" not in window.messages
    assert any(f"{M.E64_BRIGHTNESS}: 200" in msg for msg in window.messages)
    assert not window.edits


async def test_sensor_identification(
    window: GiraWindow,
) -> None:
    window.inputs[f"{S.GIRA_DALI_CONTROL_DEVICES} (0..63)##sensor_sa"] = 8
    window.frame(f"{M.GIRA_DALI_IDENTIFY}##sensor_ident")
    await window.execute(writes=True)
    window.frame(f"{M.DALI_STOP}##sensor_stop")
    await window.execute(writes=True)
    assert window.gateway.funcs == [
        bytes([80]) + (1 << 8).to_bytes(8, "big") + bytes([active]) for active in (1, 0)
    ]


async def test_window_search_new_warns_on_project_id_mismatch(
    window: GiraWindow,
) -> None:
    window.values["R_0_1"] = encode_ibn_b64(bytes([25, 1, 2, 3, 4, 5]))
    window.frame(M.SIEMENS_DALI_SCAN_BUS)
    await window.execute(writes=False)
    window.frame(M.GIRA_DALI_SEARCH_NEW)
    assert M.GIRA_DALI_PROJECT_ID_MISMATCH in window.messages
    assert M.GIRA_DALI_CONFIRM_SEARCH_NEW in window.messages
    window.frame(S.DALI_CANCEL)
    assert not window.pending and not window.gateway.writes
    window.frame(M.GIRA_DALI_SEARCH_NEW)
    window.frame(S.DALI_CONTINUE)
    await window.execute(writes=True)
    # Partial search with compatibility enabled and no brightness adaptation.
    assert (11, PID_COMMISSIONING, bytes([1, 3, 0, 0])) in window.gateway.writes
    window.frame()
    assert S.GIRA_DALI_DIFFERS in window.messages
    assert not window.edits


def test_offline_single_assignment(window: GiraWindow) -> None:
    window.values["R_0_3"] = encode_ibn_b64(encode_group_assignments({}))
    # Only show the two single-device channels in the assignment pane.
    instances = window.device.dynamic_ui.get_module_instances()
    window.device.dynamic_ui.get_module_instances = lambda: instances[2:]
    window.frame(S.GIRA_DALI_ASSIGN, connected=False)
    assert (window.values["R_SA_1"], window.values["R_SA_2"]) == ("1", "5")
    # A single device always has a short address: there is nothing to unassign it with.
    window.frame(S.GIRA_DALI_UNASSIGN, connected=False)
    assert not window.clicked
    assert M.GIRA_DALI_SINGLE_DEVICE_KEEPS_ADDRESS in window.messages
    assert len(window.edits) == 1
    assert not window.pending


def test_what_was_started_is_bound_to_the_gateway(window: GiraWindow) -> None:
    """The connection service asks again once the connection is open."""
    for click in (M.SIEMENS_DALI_SCAN_BUS, f"{M.DALI_ALL_ON}##toolbar_all_on"):
        window.frame(click)
        operation = window.pending[0][0]
        operation.validate_device(window.device)
        address = window.device.individual_address
        window.device.individual_address = "1.1.99"
        with pytest.raises(ValueError, match=M.DEVICE_CHANGED):
            operation.validate_device(window.device)
        window.device.individual_address = address
        window.end(OperationState.CANCELED)
