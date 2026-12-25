"""A test of the programming tells whether a coupler's filter table is loaded: after a download that
broke off at its end, the coupler holds every byte and may still pass on nothing.

The couplers are simulated, their procedures are those of the masks in the KNX master data."""

from __future__ import annotations

import functools
import importlib
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple, cast

import pytest
from xknx import XKNX
from xknx.exceptions import ManagementConnectionTimeout
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import (
    APCI,
    FilterTableOpen,
    FunctionPropertyCommand,
    PropertyValueRead,
    PropertyValueResponse,
    PropertyValueWrite,
)

from xknxeditor.download.download import download, preflight
from xknxeditor.download.filter_table import (
    build_filter_table,
    filter_table_load_state_occurrence,
)
from xknxeditor.download.image import DownloadImage
from xknxeditor.download.load_state import PID_LOAD_STATE_CONTROL, LoadState
from xknxeditor.download.preflight import (
    LoadablePart,
    PartLoadState,
    PreflightReport,
)
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.scope import DownloadScope
from xknxeditor.namespaces.intermediate.ld_ctrl_load_completed_t import (
    LdCtrlLoadCompleted,
)
from xknxeditor.namespaces.intermediate.resource_name_t import ResourceName
from xknxeditor.prod import Application, MasterData, load, parse_application_xml

from .conftest import FakeDevice
from .test_preflight import (
    _application as _with_controls,  # pyright: ignore[reportPrivateUsage]
)

_download = importlib.import_module("xknxeditor.download.download")
_PRODUCT = (
    Path(__file__).parents[2]
    / "prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)
_FILTER_TABLE = LoadablePart.FILTER_TABLE
_ROUTER = 6


class _Kind(NamedTuple):
    """A coupler: its mask, its interface objects, the one with the load state of the filter
    table, and whether its application takes the procedure of the older line couplers."""

    mask: int
    object_types: dict[int, int]
    table_object: int
    old_style: bool = False


_LINE_COUPLER = _Kind(0x0912, {0: 0, 1: _ROUTER}, 1)
_IP_ROUTER = _Kind(0x091A, {0: 0, 1: _ROUTER, 2: 11}, 1)
# A router object for each side; the filter table is in the second.
_MEDIA_COUPLER = _Kind(0x2920, {0: 0, 1: _ROUTER, 2: 19, 3: _ROUTER}, 3)
_OLD_STYLE = _Kind(0x0912, {0: 0, 1: _ROUTER}, 1, old_style=True)
_WITHOUT_PROPERTIES = _Kind(0x0900, {}, 1)

_LOADING_COUPLERS = pytest.mark.parametrize(
    "kind",
    [_LINE_COUPLER, _IP_ROUTER, _MEDIA_COUPLER],
    ids=["line coupler", "ip router", "media coupler"],
)


class _Coupler(FakeDevice):
    def __init__(self, kind: _Kind) -> None:
        super().__init__(dict(kind.object_types), kind.mask)
        self.kind = kind
        # Where a media coupler keeps the table.
        self.table_references[kind.table_object] = 0x4000
        self.current_address = IndividualAddress("1.1.250")
        # Asked for the load state of the filter table: "" answers, else see "request".
        self.answers = ""

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        if self.answers and self.is_state(payload):
            self.sent.append(payload)
            if self.answers == "none":
                raise ManagementConnectionTimeout("no response")
            return self._telegram(
                PropertyValueResponse(
                    object_index=self.kind.table_object,
                    property_id=PID_LOAD_STATE_CONTROL,
                    count=0,
                    start_index=1,
                    data=b"",
                )
            )
        return await super().request(payload, expected)

    def is_state(self, payload: APCI) -> bool:
        return (
            isinstance(payload, PropertyValueRead)
            and payload.object_index == self.kind.table_object
            and payload.property_id == PID_LOAD_STATE_CONTROL
        )

    @property
    def state_reads(self) -> int:
        return sum(self.is_state(payload) for payload in self.sent)


@functools.cache
def _master() -> MasterData:
    master = load(_PRODUCT).master
    assert master is not None
    return master


@functools.cache
def _application(mask: int, old_style: bool) -> Application:
    options = (
        ""
        if old_style
        else '<Options LineCoupler0912NewProgrammingStyle="true" />'
        if mask in (_LINE_COUPLER.mask, _IP_ROUTER.mask)
        else ""
    )
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<KNX xmlns="http://knx.org/xml/project/23"><ManufacturerData>'
        '<Manufacturer RefId="M-00FA"><ApplicationPrograms>'
        '<ApplicationProgram Id="M-00FA_A-0001-10-0000" ApplicationNumber="1"'
        ' ApplicationVersion="16" ProgramType="ApplicationProgram"'
        f' MaskVersion="MV-{mask:04X}" Name="Coupler" PeiType="0"'
        ' LoadProcedureStyle="DefaultProcedure" DefaultLanguage="en-US"'
        ' DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">'
        f"<Static><Code />{options}</Static></ApplicationProgram></ApplicationPrograms>"
        "</Manufacturer></ManufacturerData></KNX>"
    )
    return parse_application_xml(xml.encode(), "M-00FA")[0]


class _Connection:
    active_key = None
    device_sequence_number = None

    def __init__(self, device: FakeDevice) -> None:
        self._device = device

    async def open(self) -> FakeDevice:
        self._device.restarted = False
        return self._device

    async def close(self) -> None:
        pass


@pytest.fixture(autouse=True)
def _connect(monkeypatch: pytest.MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    # The device is passed as the xknx instance.
    monkeypatch.setattr(
        _download, "_connection_manager", lambda device, *_args: _Connection(device)
    )


_SOME = build_filter_table([1, 80, 0x0A01, 0x7FFF, 0xFFFF])


async def _run(
    run: Callable[..., Any],
    coupler: _Coupler,
    table: bytes = _SOME,
    scope: DownloadScope = DownloadScope.FULL,
) -> Any:
    coupler.sent.clear()
    return await run(
        cast(XKNX, coupler),
        "1.1.0",
        _application(coupler.kind.mask, coupler.kind.old_style),
        image=DownloadImage((), (), filter_table=table),
        master=_master(),
        scope=scope,
        max_apdu_length=15,
        expected_descriptor=coupler.kind.mask,
    )


async def _programmed(kind: _Kind, table: bytes = _SOME) -> _Coupler:
    coupler = _Coupler(kind)
    await _run(download, coupler, table)
    return coupler


def _only_read(coupler: _Coupler) -> bool:
    return not [
        payload
        for payload in coupler.sent
        if isinstance(payload, PropertyValueWrite | FunctionPropertyCommand)
        or ("Write" in type(payload).__name__)
    ]


# What the coupler passes on is in the table and in properties; each is loaded in the same steps.
@pytest.mark.parametrize(
    "table",
    [_SOME, bytes(8192), b"\xff" * 8192],
    ids=["filter", "nothing", "everything"],
)
@_LOADING_COUPLERS
async def test_a_complete_download_matches(kind: _Kind, table: bytes) -> None:
    coupler = await _programmed(kind, table)
    report: PreflightReport = await _run(preflight, coupler, table)
    assert not report.has_changes
    assert report.load_states == (PartLoadState(_FILTER_TABLE, LoadState.LOADED),)
    assert report.not_loaded == ()
    assert _only_read(coupler)
    assert coupler.state_reads == 1


@pytest.mark.parametrize(
    "scope", [DownloadScope.FULL, DownloadScope.PARAMETERS], ids=["full", "parameters"]
)
@_LOADING_COUPLERS
async def test_a_download_that_broke_off_leaves_the_filter_table_not_loaded(
    kind: _Kind, scope: DownloadScope
) -> None:
    coupler = await _programmed(kind)
    coupler.load_states[kind.table_object] = LoadState.LOADING

    report: PreflightReport = await _run(preflight, coupler, scope=scope)

    assert not report.has_changes
    assert report.not_loaded == (PartLoadState(_FILTER_TABLE, LoadState.LOADING),)
    assert "not loaded: filter table (loading); the device needs a full download" in (
        report.summary()
    )
    assert _only_read(coupler)
    assert coupler.load_states[kind.table_object] is LoadState.LOADING

    # The way out.
    await _run(download, coupler)
    report = await _run(preflight, coupler, scope=scope)
    assert report.not_loaded == ()


@pytest.mark.parametrize("answers", ["none", "refused"])
async def test_a_coupler_that_does_not_tell_its_state_is_no_reason_to_warn(
    answers: str,
) -> None:
    coupler = await _programmed(_LINE_COUPLER)
    coupler.answers = answers
    report: PreflightReport = await _run(preflight, coupler)
    assert not report.has_changes
    assert report.not_loaded == ()
    assert report.load_state_unknown == (_FILTER_TABLE,)
    assert coupler.state_reads == 1


@pytest.mark.parametrize(
    "kind", [_OLD_STYLE, _WITHOUT_PROPERTIES], ids=["older line coupler", "mask 0900"]
)
async def test_a_coupler_loaded_without_a_load_state_is_not_asked(kind: _Kind) -> None:
    coupler = await _programmed(kind)
    report: PreflightReport = await _run(preflight, coupler)
    assert any(isinstance(payload, FilterTableOpen) for payload in coupler.sent)
    assert not report.has_changes
    assert report.load_states == ()
    assert coupler.state_reads == 0


@pytest.mark.parametrize("object_types", [{0: 0, 1: _ROUTER}, None])
async def test_a_router_object_without_a_filter_table_is_not_asked(
    object_types: dict[int, int] | None,
) -> None:
    # An IP interface has the mask of an IP router, but its procedure loads no filter table.
    device = FakeDevice({0: 0, 1: _ROUTER}, 0x091A)
    application = _with_controls(LdCtrlLoadCompleted(lsm_idx=1))
    cast(Any, application).program.mask_version = "MV-091A"
    report = await LoadProcedureRunner(
        application,
        DownloadImage((), ()),
        DeviceProgrammer(device),
        object_types=object_types,
    ).preflight()
    assert report.load_states == ()
    assert not [
        payload
        for payload in device.sent
        if isinstance(payload, PropertyValueRead)
        and payload.property_id == PID_LOAD_STATE_CONTROL
    ]


def test_the_masks_that_tell_the_load_state_are_those_of_the_master_data() -> None:
    masks = _master().raw.mask_versions
    assert masks is not None
    told: dict[int, int] = {}
    for mask in masks.mask_version:
        for configuration in mask.hawk_configuration_data:
            resources = configuration.resources
            for resource in resources.resource if resources is not None else ():
                if resource.name is ResourceName.GROUP_FILTER_TABLE_LOAD_STATUS:
                    assert resource.location is not None
                    told[mask.mask_version] = resource.location.occurrence or 0
    assert told == {0x0912: 0, 0x091A: 0, 0x2920: 1}
    for mask in masks.mask_version:
        occurrence = filter_table_load_state_occurrence(mask.mask_version)
        assert occurrence == told.get(mask.mask_version)


def _telegrams(coupler: _Coupler) -> list[str]:
    """What was sent, without the many blocks of the filter table."""
    sent: list[str] = []
    for payload in coupler.sent:
        name = type(payload).__name__
        if isinstance(payload, PropertyValueRead | PropertyValueWrite):
            data = f" {payload.data.hex()}" if hasattr(payload, "data") else ""
            name = f"{name} {payload.object_index}/{payload.property_id}{data}"
        if not sent or sent[-1] != name:
            sent.append(name)
    return sent


_LOADING = [
    "PropertyValueWrite 1/5 04000000000000000000",
    "PropertyValueWrite 1/5 01000000000000000000",
    "PropertyDescriptionRead",
    "PropertyValueWrite 1/52 77",
    "PropertyDescriptionRead",
    "PropertyValueWrite 1/53 77",
    "PropertyDescriptionRead",
    "PropertyValueWrite 1/54 17",
    "PropertyDescriptionRead",
    "PropertyValueWrite 1/55 17",
    "FunctionPropertyCommand",
]
_IDENTIFYING = [
    "DeviceDescriptorRead",
    "AuthorizeRequest",
    "PropertyValueRead 0/1",
    "PropertyValueRead 1/1",
]


async def test_a_download_and_an_unload_send_what_they_sent_before() -> None:
    # Recorded before a test of the programming read the load state of the filter table.
    coupler = await _programmed(_LINE_COUPLER)
    assert _telegrams(coupler) == [
        *_IDENTIFYING,
        *_LOADING,
        "PropertyValueRead 0/14",
        "PropertyValueWrite 0/14 04",
        *["FilterTableOpen", "FilterTableWrite"] * 5,
        "PropertyValueWrite 1/5 02000000000000000000",
    ]
    await _run(download, coupler, scope=DownloadScope.UNLOAD)
    assert _telegrams(coupler) == [
        *_IDENTIFYING,
        *_LOADING,
        "PropertyValueWrite 1/5 02000000000000000000",
        "PropertyValueWrite 1/5 04000000000000000000",
        "AuthorizeRequest",
        "PropertyValueWrite 0/54 00",
    ]
