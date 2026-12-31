"""A preview tells the load states of the device's parts: a device can hold every byte of the
download and still not run it, after an unload or a download that ended before its end."""

from __future__ import annotations

import importlib
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx.exceptions import ManagementConnectionTimeout
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import (
    APCI,
    MemoryRead,
    MemoryResponse,
    MemoryWrite,
    PropertyValueRead,
    PropertyValueResponse,
    PropertyValueWrite,
)

from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.download.image import DownloadImage, MemorySegment
from xknxeditor.download.load_state import PID_LOAD_STATE_CONTROL, LoadState
from xknxeditor.download.preflight import (
    LoadablePart,
    PartLoadState,
    PreflightReport,
)
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.scope import DownloadScope
from xknxeditor.namespaces.intermediate.ld_ctrl_abs_segment_t import LdCtrlAbsSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_load_completed_t import (
    LdCtrlLoadCompleted,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_load_t import LdCtrlLoad
from xknxeditor.namespaces.intermediate.ld_ctrl_unload_t import LdCtrlUnload

from .conftest import FakeDevice
from .preflight_support import _application

APPLICATION = LoadablePart.APPLICATION_PROGRAM
ADDRESSES = LoadablePart.ADDRESS_TABLE
ASSOCIATIONS = LoadablePart.ASSOCIATION_TABLE
OBJECTS = LoadablePart.GROUP_OBJECT_TABLE

_OBJECT_TYPES = {0: 0, 1: 1, 2: 2, 3: 3}
_SEGMENTS = {1: 0x4000, 2: 0x4100, 3: 0x4200}
_IMAGE = DownloadImage(
    segments=tuple(
        MemorySegment(address=a, data=bytes([i, 0x22, 0x33]))
        for i, a in _SEGMENTS.items()
    ),
    properties=(),
)


def _controls() -> list[object]:
    controls: list[object] = [LdCtrlUnload(lsm_idx=i) for i in _SEGMENTS]
    for index, address in _SEGMENTS.items():
        controls += [
            LdCtrlLoad(lsm_idx=index),
            LdCtrlAbsSegment(
                lsm_idx=index,
                seg_type=0,
                address=address,
                size=3,
                access=0xFF,
                mem_type=3,
                seg_flags=0,
            ),
            LdCtrlLoadCompleted(lsm_idx=index),
        ]
    return controls


def _runner(
    device: FakeDevice,
    controls: list[object] | None = None,
    *,
    mask: str = "MV-0705",
    object_types: dict[int, int] | None = _OBJECT_TYPES,
    **options: Any,
) -> LoadProcedureRunner:
    application = _application(*(_controls() if controls is None else controls))
    cast(Any, application).program.mask_version = mask
    return LoadProcedureRunner(
        application,
        _IMAGE,
        DeviceProgrammer(device),
        object_types=object_types,
        **options,
    )


async def _programmed(device: FakeDevice | None = None) -> FakeDevice:
    device = device or FakeDevice(dict(_OBJECT_TYPES))
    await _runner(device).run()
    device.sent.clear()
    return device


def _states(report: PreflightReport) -> dict[LoadablePart, LoadState | None]:
    return {entry.part: entry.state for entry in report.load_states}


def _load_state_reads(device: FakeDevice) -> list[int]:
    return [
        p.object_index
        for p in device.sent
        if isinstance(p, PropertyValueRead) and p.property_id == PID_LOAD_STATE_CONTROL
    ]


async def test_a_loaded_device_matches() -> None:
    device = await _programmed()
    report = await _runner(device).preflight()
    assert not report.has_changes
    assert _states(report) == dict.fromkeys(
        (APPLICATION, ADDRESSES, ASSOCIATIONS), LoadState.LOADED
    )
    assert report.not_loaded == ()
    assert "load" not in report.summary()


async def test_an_unloaded_device_holds_the_bytes_and_is_told_as_not_loaded() -> None:
    device = await _programmed()
    await _runner(device, [LdCtrlUnload(lsm_idx=i) for i in _SEGMENTS]).run()
    device.sent.clear()

    report = await _runner(device).preflight()

    assert not report.has_changes
    assert [entry.part for entry in report.not_loaded] == [
        APPLICATION,
        ADDRESSES,
        ASSOCIATIONS,
    ]
    assert "application program (unloaded)" in report.summary()
    assert "full download" in report.summary()
    # The preview only reads.
    assert not any(isinstance(p, MemoryWrite | PropertyValueWrite) for p in device.sent)


async def test_a_download_that_ended_early_leaves_the_part_not_loaded() -> None:
    device = FakeDevice(dict(_OBJECT_TYPES))
    # Everything is written, only the application's last load event did not come.
    await _runner(device, _controls()[:-1]).run()

    report = await _runner(device).preflight()

    assert not report.has_changes
    assert report.not_loaded == (PartLoadState(APPLICATION, LoadState.LOADING),)


class _Quiet(FakeDevice):
    """A device that does not answer a read of the load state of ``quiet`` objects, and
    rejects one of ``rejecting`` objects."""

    quiet: frozenset[int] = frozenset()
    rejecting: frozenset[int] = frozenset()

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        if (
            isinstance(payload, PropertyValueRead)
            and payload.property_id == PID_LOAD_STATE_CONTROL
        ):
            if payload.object_index in self.quiet:
                self.sent.append(payload)
                raise ManagementConnectionTimeout("no response")
            if payload.object_index in self.rejecting:
                self.sent.append(payload)
                return self._telegram(
                    PropertyValueResponse(
                        object_index=payload.object_index,
                        property_id=payload.property_id,
                        count=0,
                        start_index=1,
                        data=b"",
                    )
                )
        return await super().request(payload, expected)


async def test_no_answer_leaves_the_load_states_unknown() -> None:
    device = _Quiet(dict(_OBJECT_TYPES))
    await _programmed(device)
    device.quiet = frozenset({1, 2, 3})

    report = await _runner(device).preflight()

    assert _states(report) == dict.fromkeys((APPLICATION, ADDRESSES, ASSOCIATIONS))
    assert report.not_loaded == ()
    assert "load state unknown: application program" in report.summary()
    # A device that does not answer is waited for once, not once per part.
    assert len(_load_state_reads(device)) == 1


async def test_a_rejected_read_leaves_only_that_load_state_unknown() -> None:
    device = _Quiet(dict(_OBJECT_TYPES))
    await _programmed(device)
    device.rejecting = frozenset({1})
    device.load_states[2] = LoadState.ERROR

    report = await _runner(device).preflight()

    assert _states(report) == {
        APPLICATION: LoadState.LOADED,
        ADDRESSES: None,
        ASSOCIATIONS: LoadState.ERROR,
    }


_M112 = "MV-0701"
# Where mask 0701 shows the load states of the address table, the association table and the
# application.
_STATES_IN_MEMORY = {1: 0xB6EA, 2: 0xB6EB, 3: 0xB6EC}


async def _programmed_m112(device: FakeDevice | None = None) -> FakeDevice:
    device = device or FakeDevice(dict(_OBJECT_TYPES), 0x0701)
    await _runner(device, mask=_M112).run()
    device.sent.clear()
    return device


def _memory_state_reads(device: FakeDevice) -> list[int]:
    return [
        p.address
        for p in device.sent
        if isinstance(p, MemoryRead) and p.address in _STATES_IN_MEMORY.values()
    ]


async def test_mask_0700_does_not_tell_its_load_states() -> None:
    device = FakeDevice(dict(_OBJECT_TYPES), 0x0700)
    await _runner(device, mask="MV-0700").run()
    device.sent.clear()

    report = await _runner(device, mask="MV-0700").preflight()

    assert _states(report) == dict.fromkeys((APPLICATION, ADDRESSES, ASSOCIATIONS))
    assert report.not_loaded == ()
    assert _load_state_reads(device) == []
    assert _memory_state_reads(device) == []


@pytest.mark.parametrize("object_types", [_OBJECT_TYPES, None])
async def test_a_loaded_device_with_mask_0701_matches(
    object_types: dict[int, int] | None,
) -> None:
    device = await _programmed_m112()
    report = await _runner(device, mask=_M112, object_types=object_types).preflight()
    assert not report.has_changes
    assert _states(report) == dict.fromkeys(
        (APPLICATION, ADDRESSES, ASSOCIATIONS), LoadState.LOADED
    )
    assert report.not_loaded == ()


@pytest.mark.parametrize(
    ("index", "part"), [(1, ADDRESSES), (2, ASSOCIATIONS), (3, APPLICATION)]
)
async def test_mask_0701_tells_the_part_that_is_unloaded(
    index: int, part: LoadablePart
) -> None:
    device = await _programmed_m112()
    await _runner(device, [LdCtrlUnload(lsm_idx=index)], mask=_M112).run()

    report = await _runner(device, mask=_M112).preflight()

    assert not report.has_changes
    assert report.not_loaded == (PartLoadState(part, LoadState.UNLOADED),)


async def test_mask_0701_tells_an_unload_of_everything() -> None:
    device = await _programmed_m112()
    await _runner(
        device, [LdCtrlUnload(lsm_idx=i) for i in _SEGMENTS], mask=_M112
    ).run()

    report = await _runner(device, mask=_M112).preflight()

    assert not report.has_changes
    assert [entry.part for entry in report.not_loaded] == [
        APPLICATION,
        ADDRESSES,
        ASSOCIATIONS,
    ]
    assert "application program (unloaded)" in report.summary()


async def test_mask_0701_tells_a_download_that_ended_early() -> None:
    device = FakeDevice(dict(_OBJECT_TYPES), 0x0701)
    await _runner(device, _controls()[:-1], mask=_M112).run()

    report = await _runner(device, mask=_M112).preflight()

    assert not report.has_changes
    assert report.not_loaded == (PartLoadState(APPLICATION, LoadState.LOADING),)


async def test_mask_0701_reads_only_one_octet_more_per_part() -> None:
    """Compared with mask 0700, whose load states are not read. A part the procedure
    completes twice is asked once."""
    controls = [*_controls(), LdCtrlLoadCompleted(lsm_idx=3)]
    device = await _programmed_m112()
    await _runner(device, controls, mask="MV-0700").preflight()
    before = [repr(p) for p in device.sent]
    device.sent.clear()

    await _runner(device, controls, mask=_M112).preflight()

    assert [repr(p) for p in device.sent] == before + [
        repr(MemoryRead(address=address, count=1))
        for address in _STATES_IN_MEMORY.values()
    ]


async def test_mask_0701_asks_nothing_about_a_part_the_download_does_not_load() -> None:
    device = await _programmed_m112()
    device.load_states[2] = LoadState.UNLOADED
    controls = [c for c in _controls() if getattr(c, "lsm_idx", None) != 2]

    report = await _runner(device, controls, mask=_M112).preflight()

    assert set(_states(report)) == {APPLICATION, ADDRESSES}
    assert _memory_state_reads(device) == [0xB6EA, 0xB6EC]


class _QuietMemory(FakeDevice):
    """A device whose answer to a read of a load state in memory is replaced: an exception
    is raised, octets are returned."""

    answers: Mapping[int, Exception | bytes] = {}

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        if isinstance(payload, MemoryRead) and payload.address in self.answers:
            self.sent.append(payload)
            answer = self.answers[payload.address]
            if isinstance(answer, Exception):
                raise answer
            return self._telegram(MemoryResponse(address=payload.address, data=answer))
        return await super().request(payload, expected)


async def test_mask_0701_is_not_waited_for_once_per_part() -> None:
    device = _QuietMemory(dict(_OBJECT_TYPES), 0x0701)
    await _programmed_m112(device)
    device.answers = dict.fromkeys(
        _STATES_IN_MEMORY.values(), ManagementConnectionTimeout("no response")
    )
    asked: list[PreflightReport] = []

    async def read_more(_bus: object, report: PreflightReport) -> PreflightReport:
        asked.append(report)
        return report

    report = await _runner(device, mask=_M112).preflight(read_more)

    assert _states(report) == dict.fromkeys((APPLICATION, ADDRESSES, ASSOCIATIONS))
    assert report.not_loaded == ()
    assert _memory_state_reads(device) == [0xB6EA]
    # The rest of the comparison goes on.
    assert asked and not report.has_changes and not report.incomplete


@pytest.mark.parametrize("answer", [b"", b"\x77"], ids=["refused", "unknown value"])
async def test_mask_0701_leaves_only_what_it_does_not_tell_unknown(
    answer: bytes,
) -> None:
    device = _QuietMemory(dict(_OBJECT_TYPES), 0x0701)
    await _programmed_m112(device)
    device.answers = {0xB6EA: answer}
    device.load_states[2] = LoadState.ERROR

    report = await _runner(device, mask=_M112).preflight()

    assert _states(report) == {
        APPLICATION: LoadState.LOADED,
        ADDRESSES: None,
        ASSOCIATIONS: LoadState.ERROR,
    }
    assert _memory_state_reads(device) == list(_STATES_IN_MEMORY.values())


async def test_a_part_the_download_does_not_load_is_left_out() -> None:
    """The device has an association table no download of this product ever loads."""
    device = await _programmed()
    device.load_states[2] = LoadState.UNLOADED
    controls = [c for c in _controls() if getattr(c, "lsm_idx", None) != 2]
    assert set(_states(await _runner(device, controls).preflight())) == {
        APPLICATION,
        ADDRESSES,
    }


async def test_a_partial_download_tells_the_parts_of_the_full_one() -> None:
    device = await _programmed()
    device.load_states[1] = LoadState.UNLOADED
    runner = _runner(device, scope=DownloadScope.PARAMETERS, full_controls=_controls())
    assert (await runner.preflight()).not_loaded == (
        PartLoadState(ADDRESSES, LoadState.UNLOADED),
    )


@pytest.mark.parametrize("scope", [DownloadScope.UNLOAD, DownloadScope.UNLOAD_ALL])
async def test_an_unload_asks_for_no_load_state(scope: DownloadScope) -> None:
    device = await _programmed()
    controls: list[object] = [LdCtrlUnload(lsm_idx=i) for i in _SEGMENTS]
    runner = _runner(device, controls, scope=scope, full_controls=_controls())
    assert (await runner.preflight()).load_states == ()


async def test_without_master_data_the_device_tells_its_object_types() -> None:
    """System B keeps the group object table on object 3, the application on object 4."""
    device = FakeDevice({0: 0, 1: 1, 2: 2, 3: 9, 4: 3, 5: 4}, 0x07B0)
    device.load_states = {
        1: LoadState.LOADED,
        2: LoadState.LOADED,
        3: LoadState.UNLOADED,
        4: LoadState.LOADED,
        5: LoadState.UNLOADED,
    }
    controls: list[object] = [LdCtrlLoadCompleted(lsm_idx=i) for i in range(1, 6)]
    runner = _runner(device, controls, mask="MV-07B0", object_types=None)
    report = await runner.preflight()
    # Object 5, the second application program, is none of the four parts.
    assert _states(report) == {
        APPLICATION: LoadState.LOADED,
        ADDRESSES: LoadState.LOADED,
        ASSOCIATIONS: LoadState.LOADED,
        OBJECTS: LoadState.UNLOADED,
    }


async def test_a_secured_device_is_asked_over_its_secured_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dl = importlib.import_module("xknxeditor.download.download")
    device = await _programmed()
    device.load_states[3] = LoadState.LOADING
    security = DeviceSecurity(IndividualAddress("1.1.1"), bytes(range(16)))
    sessions: list[object] = []

    def manager(_xknx: object, _address: object, used: object) -> object:
        async def opened() -> FakeDevice:
            sessions.append(used)
            return device

        async def closed() -> None:
            return None

        return SimpleNamespace(open=opened, close=closed)

    monkeypatch.setattr(dl, "_connection_manager", manager)
    monkeypatch.setattr(dl, "_resolve_controls", lambda *_a, **_k: _controls())
    application = _application(*_controls())
    cast(Any, application).program.linkable = False
    cast(Any, application).program.static = SimpleNamespace(options=None)

    report = await dl.preflight(
        cast(Any, None),
        "1.1.1",
        application,
        image=_IMAGE,
        security=security,
        max_apdu_length=55,
    )

    assert sessions and all(used is security for used in sessions)
    assert report.not_loaded == (PartLoadState(APPLICATION, LoadState.LOADING),)
