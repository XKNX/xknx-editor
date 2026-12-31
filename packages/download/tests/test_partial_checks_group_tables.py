"""A partial download refuses, before it writes anything, a device whose address or association
table is not loaded when it does not load that table itself (issue #2217)."""

from __future__ import annotations

import importlib
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.exceptions import ManagementConnectionTimeout
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import (
    APCI,
    MemoryRead,
    MemoryResponse,
    PropertyValueRead,
    PropertyValueResponse,
)
from xsdata.formats.dataclass.parsers import XmlParser

from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.download.image import DownloadImage, build_image
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.partial import (
    GroupTablesNotLoaded,
    TableState,
    application_id,
    tables_left_out,
)
from xknxeditor.download.preflight import LoadablePart
from xknxeditor.download.resources import bundled_mask_resources
from xknxeditor.download.scope import DownloadScope
from xknxeditor.namespaces.intermediate.hawk_configuration_data_t import (
    HawkConfigurationData,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_load_completed_t import (
    LdCtrlLoadCompleted,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_proc_type_t import LdCtrlProcType
from xknxeditor.namespaces.intermediate.ld_ctrl_unload_t import LdCtrlUnload
from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
from xknxeditor.prod import Application, MasterData

from .conftest import FakeDevice
from .device_mask_support import _writes
from .full_segment_writes_support import _absolute
from .wire_audit_support import CaptureDevice, capture_application, capture_master

dl = importlib.import_module("xknxeditor.download.download")

_PARAMETERS = DownloadScope.PARAMETERS
_PARTIAL = (
    _PARAMETERS,
    DownloadScope.GROUP_COMMUNICATION,
    DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION,
)
_OTHERS = (DownloadScope.FULL, DownloadScope.APPLICATION, DownloadScope.UNLOAD)
_MASKS = ("MV-0705", "MV-0701", "MV-07B0")
_TABLES = {1: LoadablePart.ADDRESS_TABLE, 2: LoadablePart.ASSOCIATION_TABLE}
_TYPES = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4}

# A product procedure of a BIM M112: the tables and the application in segments of their own.
_PROCEDURE = (
    "<LoadProcedures><LoadProcedure><LdCtrlConnect />"
    + "".join(f'<LdCtrlUnload LsmIdx="{lsm}" />' for lsm in (1, 2, 3))
    + "".join(
        f'<LdCtrlLoad LsmIdx="{lsm}" />'
        f'<LdCtrlAbsSegment LsmIdx="{lsm}" SegType="0" Address="{address}" Size="8"'
        f' Access="0" MemType="3" SegFlags="128" />'
        f'<LdCtrlTaskSegment LsmIdx="{lsm}" Address="{address}" />'
        f'<LdCtrlLoadCompleted LsmIdx="{lsm}" />'
        for lsm, address in ((1, 0x4100), (2, 0x4200), (3, 0x4000))
    )
    + "<LdCtrlRestart /><LdCtrlDisconnect /></LoadProcedure></LoadProcedures>"
)


def _master(mask: str) -> MasterData:
    if mask == "MV-07B0":
        return cast(MasterData, SimpleNamespace(raw=capture_master()))
    objects = "".join(
        f'<InterfaceObject Index="{index}" ObjectType="{kind}" />'
        for index, kind in _TYPES.items()
    )
    configuration = XmlParser().from_string(
        f"<HawkConfigurationData><InterfaceObjects>{objects}</InterfaceObjects>"
        "</HawkConfigurationData>",
        HawkConfigurationData,
    )
    version = SimpleNamespace(
        id=mask, hawk_configuration_data=[configuration], management_model=None
    )
    masks = SimpleNamespace(mask_version=[version])
    return cast(MasterData, SimpleNamespace(raw=SimpleNamespace(mask_versions=masks)))


def _product(mask: str) -> tuple[Application, DownloadImage, FakeDevice]:
    """An application, its image, and a device it is loaded in."""
    if mask == "MV-07B0":
        app, image = capture_application()
        return app, image, CaptureDevice()
    app = _absolute()
    app.program.mask_version = mask
    app.program.static.load_procedures = XmlParser().from_string(
        _PROCEDURE, LoadProcedures
    )
    device = FakeDevice(_TYPES, int(mask.removeprefix("MV-"), 16))
    device.load_states = dict.fromkeys((1, 2, 3), LoadState.LOADED)
    device.load_states[4] = LoadState.UNLOADED
    device.properties[3, 13] = application_id(app)
    return app, build_image(app), device


async def _download(
    monkeypatch: pytest.MonkeyPatch,
    mask: str,
    scope: DownloadScope,
    prepare: Callable[[FakeDevice], object] = lambda device: None,
    *,
    checked: bool = True,
    device_type: Callable[[FakeDevice], FakeDevice] = lambda device: device,
    **options: Any,
) -> FakeDevice:
    """The device after the download; ``checked`` False downloads as before the check."""
    app, image, device = _product(mask)
    device = device_type(device)
    prepare(device)

    async def open_() -> FakeDevice:
        return device

    async def close() -> None:
        return None

    with monkeypatch.context() as patch:
        patch.setattr(
            dl,
            "_connection_manager",
            lambda _xknx, _address, security: SimpleNamespace(
                open=open_, close=close, active_key=security and security.tool_key
            ),
        )
        if mask != "MV-07B0":
            # The master data above has the mask's objects only.
            patch.setattr(
                "xknxeditor.download.resources.mask_resources",
                lambda *_: bundled_mask_resources(mask),
            )
        if not checked:
            patch.setattr(dl, "_tables_left_out", lambda *_: ())
        try:
            await dl.download(
                cast(XKNX, SimpleNamespace(current_address="1.1.250")),
                "1.1.5",
                app,
                image=image,
                master=_master(mask),
                scope=scope,
                max_apdu_length=15,
                **options,
            )
        except GroupTablesNotLoaded as error:
            assert _writes(cast(CaptureDevice, device)) == []
            error.add_note("nothing written")
            raise
    assert _writes(cast(CaptureDevice, device))
    return device


def _set(table: int, state: LoadState) -> Callable[[FakeDevice], object]:
    return lambda device: device.load_states.update({table: state})


@pytest.mark.parametrize("secured", [False, True])
@pytest.mark.parametrize("table", _TABLES)
@pytest.mark.parametrize("mask", _MASKS)
async def test_a_table_that_is_not_loaded_stops_a_parameters_download(
    monkeypatch: pytest.MonkeyPatch, mask: str, table: int, secured: bool
) -> None:
    security = (
        DeviceSecurity(IndividualAddress("1.1.5"), bytes(range(16)))
        if secured
        else None
    )
    for state in LoadState:
        if state is LoadState.LOADED:
            continue
        with pytest.raises(GroupTablesNotLoaded) as error:
            await _download(
                monkeypatch, mask, _PARAMETERS, _set(table, state), security=security
            )
        assert error.value.tables == (_TABLES[table],)
        assert error.value.__notes__ == ["nothing written"]
        assert _TABLES[table].label in str(error.value)
        assert state.name in str(error.value)


@pytest.mark.parametrize("mask", _MASKS)
async def test_both_tables_are_named(
    monkeypatch: pytest.MonkeyPatch, mask: str
) -> None:
    def unload(device: FakeDevice) -> None:
        device.load_states.update(dict.fromkeys(_TABLES, LoadState.UNLOADED))

    with pytest.raises(GroupTablesNotLoaded) as error:
        await _download(monkeypatch, mask, _PARAMETERS, unload)
    assert error.value.tables == tuple(_TABLES.values())


@pytest.mark.parametrize("table", _TABLES)
@pytest.mark.parametrize("scope", _PARTIAL[1:])
@pytest.mark.parametrize("mask", _MASKS)
async def test_a_table_the_download_loads_itself_is_not_checked(
    monkeypatch: pytest.MonkeyPatch, mask: str, scope: DownloadScope, table: int
) -> None:
    unloaded = _set(table, LoadState.UNLOADED)
    device = await _download(monkeypatch, mask, scope, unloaded)
    assert device.load_states[table] is LoadState.LOADED
    before = await _download(monkeypatch, mask, scope, unloaded, checked=False)
    assert list(map(str, device.sent)) == list(map(str, before.sent))


def _state_reads(mask: str) -> list[APCI]:
    if mask == "MV-0701":
        return [
            MemoryRead(address=0xB6EA, count=1),
            MemoryRead(address=0xB6EB, count=1),
        ]
    return [
        PropertyValueRead(object_index=table, property_id=5, count=1, start_index=1)
        for table in _TABLES
    ]


@pytest.mark.parametrize("scope", [*_PARTIAL, *_OTHERS])
@pytest.mark.parametrize("mask", _MASKS)
async def test_with_loaded_tables_only_their_states_are_read_in_addition(
    monkeypatch: pytest.MonkeyPatch, mask: str, scope: DownloadScope
) -> None:
    if scope is DownloadScope.UNLOAD and mask != "MV-07B0":
        pytest.skip("the Unload procedure comes from the master data")
    before = await _download(monkeypatch, mask, scope, checked=False)
    device = await _download(monkeypatch, mask, scope)
    sent, expected = list(map(str, device.sent)), list(map(str, before.sent))
    if scope is not _PARAMETERS:
        assert sent == expected
        return
    # Both in a row, before the first write.
    reads = list(map(str, _state_reads(mask)))
    first = next(i for i in range(len(sent)) if sent[i : i + 2] == reads)
    assert sent[:first] + sent[first + 2 :] == expected
    assert _writes(cast(CaptureDevice, device))[0] not in device.sent[:first]


def _is_state_read(payload: APCI) -> bool:
    if isinstance(payload, MemoryRead):
        return payload.address in (0xB6EA, 0xB6EB)
    return (
        isinstance(payload, PropertyValueRead)
        and payload.property_id == 5
        and payload.object_index in _TABLES
    )


@pytest.mark.parametrize("answer", ["refused", "silent", "unknown state"])
@pytest.mark.parametrize("mask", _MASKS)
async def test_a_device_that_does_not_tell_a_state_is_loaded_as_before(
    monkeypatch: pytest.MonkeyPatch, mask: str, answer: str
) -> None:
    asked: list[APCI] = []

    def reluctant(device: FakeDevice) -> FakeDevice:
        request = device.request

        async def answered(payload: APCI, expected: type[APCI] | None) -> Telegram:
            if not _is_state_read(payload):
                return await request(payload, expected)
            asked.append(payload)
            if answer == "silent":
                raise ManagementConnectionTimeout("no answer")
            data = b"" if answer == "refused" else b"\x77"
            if isinstance(payload, MemoryRead):
                return FakeDevice._telegram(MemoryResponse(payload.address, data))
            assert isinstance(payload, PropertyValueRead)
            return FakeDevice._telegram(
                PropertyValueResponse(
                    object_index=payload.object_index,
                    property_id=5,
                    count=len(data),
                    start_index=1,
                    data=data,
                )
            )

        monkeypatch.setattr(device, "request", answered)
        return device

    monkeypatch.setattr("xknxeditor.download.programmer._TRANSIENT_RETRY_DELAY", 0.0)
    device = await _download(monkeypatch, mask, _PARAMETERS, device_type=reluctant)
    assert asked
    before = await _download(monkeypatch, mask, _PARAMETERS, checked=False)
    assert list(map(str, device.sent)) == list(map(str, before.sent))


def _completed(
    table: int, applies_to: LdCtrlProcType = LdCtrlProcType.AUTO, **target: int
) -> LdCtrlLoadCompleted:
    return LdCtrlLoadCompleted(applies_to=applies_to, **(target or {"lsm_idx": table}))


def test_only_tables_the_full_download_loads_count() -> None:
    address = TableState(LoadablePart.ADDRESS_TABLE, 1)
    association = TableState(LoadablePart.ASSOCIATION_TABLE, 2)

    def left_out(
        full: list[object], partial: list[object], mask: str = "MV-07B0"
    ) -> tuple[TableState, ...]:
        return tables_left_out(full, partial, _TYPES, mask)

    both: list[object] = [_completed(2), _completed(1)]
    assert left_out(both, []) == (address, association)
    assert left_out([_completed(1), _completed(3)], []) == (address,)
    assert left_out(both, [_completed(1)]) == (association,)
    # Unloaded again at the end, or completed in another download only.
    assert left_out([*both, LdCtrlUnload(lsm_idx=2)], []) == (address,)
    assert left_out([_completed(1, LdCtrlProcType.PAR)], []) == ()
    # Addressed by the type of its object, but not another object of that type.
    assert left_out([_completed(1, obj_type=1)], []) == (address,)
    assert left_out([_completed(1, obj_type=1, occurrence=1)], []) == ()
    # Two objects of the type: which one it is only the device could tell.
    twice = {**_TYPES, 7: 1}
    assert tables_left_out([_completed(1, obj_type=1)], [], twice, "MV-07B0") == ()
    # In memory, and masks for which it is not known.
    assert left_out(both, [], "MV-0701") == (
        TableState(LoadablePart.ADDRESS_TABLE, 1, 0xB6EA),
        TableState(LoadablePart.ASSOCIATION_TABLE, 2, 0xB6EB),
    )
    assert left_out(both, [], "MV-0012") == ()
    assert left_out(both, [], "MV-9999") == ()


async def test_a_full_procedure_that_does_not_resolve_stops_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(dl, "_full_procedure", lambda *_: None)
    await _download(monkeypatch, "MV-0705", _PARAMETERS, _set(1, LoadState.UNLOADED))
