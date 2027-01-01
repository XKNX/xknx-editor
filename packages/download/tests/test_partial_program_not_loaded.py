"""A partial download refused because the application program, or the product's PEI program, is
not completely loaded in the device says so and names the load state (issue #2249)."""

from __future__ import annotations

import importlib
import logging
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.telegram.apci import (
    APCI,
    DeviceDescriptorRead,
    MemoryRead,
    PropertyValueRead,
)
from xsdata.formats.dataclass.parsers import XmlParser

from xknxeditor.download.errors import DownloadError, UnknownLoadState
from xknxeditor.download.image import DownloadImage, build_image
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.partial import (
    DifferentProgramLoaded,
    ProgramNotLoaded,
    application_id,
)
from xknxeditor.download.resources import bundled_mask_resources
from xknxeditor.download.scope import DownloadScope
from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
from xknxeditor.namespaces.intermediate.resource_addr_space_t import ResourceAddrSpace
from xknxeditor.namespaces.intermediate.resource_location_t import ResourceLocation
from xknxeditor.namespaces.intermediate.resource_name_t import ResourceName
from xknxeditor.prod import Application, MasterData

from .conftest import FakeDevice
from .device_mask_support import _writes
from .full_segment_writes_support import _absolute
from .second_program_support import _pei_program
from .wire_audit_support import CaptureDevice, capture_application, capture_master

dl = importlib.import_module("xknxeditor.download.download")

_PARTIAL = (
    DownloadScope.PARAMETERS,
    DownloadScope.GROUP_COMMUNICATION,
    DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION,
)
_MASKS = ("MV-07B0", "MV-0705")
# 7 is a state no device should tell.
_NOT_LOADED = [*(int(s) for s in LoadState if s is not LoadState.LOADED), 7]
_STATUS_ADDRESS = 0xB6EC
_PROCEDURE = (
    "<LoadProcedures><LoadProcedure><LdCtrlConnect />"
    + "".join(
        f'<LdCtrlUnload LsmIdx="{lsm}" /><LdCtrlLoad LsmIdx="{lsm}" />'
        f'<LdCtrlLoadCompleted LsmIdx="{lsm}" />'
        for lsm in (1, 2, 3)
    )
    + "<LdCtrlRestart /><LdCtrlDisconnect /></LoadProcedure></LoadProcedures>"
)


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
    device = FakeDevice({0: 0, 1: 1, 2: 2, 3: 3, 4: 4}, 0x0705)
    device.memory[_STATUS_ADDRESS] = LoadState.LOADED
    device.properties[3, 13] = application_id(app)
    return app, build_image(app), device


def _set_state(device: FakeDevice, state: int) -> None:
    if device.descriptor == 0x07B0:
        device.load_states[4] = cast(LoadState, state)
    else:
        device.memory[_STATUS_ADDRESS] = state


async def _refused[E: DownloadError](
    monkeypatch: pytest.MonkeyPatch,
    product: tuple[Application, DownloadImage, FakeDevice],
    scope: DownloadScope = DownloadScope.PARAMETERS,
    *,
    expected: type[E] = DifferentProgramLoaded,
    **options: Any,
) -> E:
    """The error of the download into the device of ``product``."""
    app, image, device = product
    mask = app.program.mask_version

    async def open_() -> FakeDevice:
        return device

    async def close() -> None:
        return None

    monkeypatch.setattr(
        dl,
        "_connection_manager",
        lambda *_: SimpleNamespace(open=open_, close=close, active_key=None),
    )
    master = SimpleNamespace(raw=capture_master()) if mask == "MV-07B0" else None
    with pytest.raises(expected) as error:
        await dl.download(
            cast(XKNX, SimpleNamespace(current_address="1.1.250")),
            "1.1.5",
            app,
            image=image,
            master=cast(MasterData | None, master),
            scope=scope,
            max_apdu_length=15,
            **options,
        )
    return error.value


def _state_read(mask: str) -> APCI:
    if mask == "MV-0705":
        return MemoryRead(address=_STATUS_ADDRESS, count=1)
    return PropertyValueRead(object_index=4, property_id=5, count=1, start_index=1)


@pytest.mark.parametrize("scope", _PARTIAL)
@pytest.mark.parametrize("mask", _MASKS)
async def test_only_the_mask_the_manufacturer_and_the_state_are_read(
    monkeypatch: pytest.MonkeyPatch, mask: str, scope: DownloadScope
) -> None:
    for state in _NOT_LOADED:
        product = _product(mask)
        _set_state(product[2], state)
        await _refused(monkeypatch, product, scope, expected=DownloadError)
        assert list(map(str, product[2].sent)) == [
            str(DeviceDescriptorRead(descriptor=0)),
            str(
                PropertyValueRead(
                    object_index=0, property_id=12, count=1, start_index=1
                )
            ),
            str(_state_read(mask)),
        ]


@pytest.mark.parametrize("state", _NOT_LOADED)
@pytest.mark.parametrize("mask", _MASKS)
async def test_an_application_that_is_not_loaded_is_named_with_its_state(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    mask: str,
    state: int,
) -> None:
    product = _product(mask)
    _set_state(product[2], state)
    with caplog.at_level(logging.WARNING):
        error = await _refused(monkeypatch, product)
    assert isinstance(error, ProgramNotLoaded)
    assert (error.state, error.pei_program) == (state, False)
    name = "unknown, 7" if state == 7 else LoadState(state).name
    assert str(error) == (
        "The application program in the device is not completely loaded "
        f"(load state: {name}). Nothing was written. Load the whole application."
    )
    # The log keeps its text.
    assert (
        "Partial download not possible because application program not loaded: "
        f"load status={state}"
    ) in caplog.text


@pytest.mark.parametrize("mask", _MASKS)
async def test_another_application_keeps_its_message(
    monkeypatch: pytest.MonkeyPatch, mask: str
) -> None:
    product = _product(mask)
    index = 4 if mask == "MV-07B0" else 3
    product[2].properties[index, 13] = b"\x00\xfa\x99\x99\x01"
    error = await _refused(monkeypatch, product)
    assert type(error) is DifferentProgramLoaded
    assert "does not comply with the projected application program" in str(error)
    assert "different application program" in error.reason


async def test_an_empty_answer_names_no_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def empty(*_: object) -> bytes:
        return b""

    monkeypatch.setattr("xknxeditor.download.partial.read_resource", empty)
    error = await _refused(monkeypatch, _product("MV-0705"))
    assert type(error) is DifferentProgramLoaded
    assert "load status=None" in error.reason


@pytest.mark.parametrize("state", _NOT_LOADED)
async def test_a_pei_program_that_is_not_loaded_is_named(
    monkeypatch: pytest.MonkeyPatch, state: int
) -> None:
    bundled = bundled_mask_resources("MV-07B0")
    assert bundled is not None
    # The master data may have its load status, the bundled table does not.
    status = ResourceLocation(
        address_space=ResourceAddrSpace.SYSTEM_PROPERTY,
        interface_object_ref=5,
        property_id=5,
        start_address=0,
    )
    locations = {**bundled._by_name, ResourceName.PEIPROG_LOAD_STATUS: status}
    resources = replace(bundled, _by_name=locations)
    monkeypatch.setattr(
        "xknxeditor.download.resources.mask_resources", lambda *_: resources
    )
    product = _product("MV-07B0")
    device = product[2]
    device.load_states[5] = cast(LoadState, state)
    error = await _refused(monkeypatch, product, application2=_pei_program())
    assert isinstance(error, ProgramNotLoaded)
    assert (error.state, error.pei_program) == (state, True)
    assert str(error).startswith("The PEI program in the device is not completely")
    assert error.reason == (
        "Partial download not possible because PEI program not loaded: "
        f"load status={state}"
    )
    assert _writes(cast(CaptureDevice, device)) == []

    # Without one in the product nothing of it is missing in the device.
    if state == LoadState.UNLOADED:
        return
    product = _product("MV-07B0")
    product[2].load_states[5] = cast(LoadState, state)
    kind = UnknownLoadState if state == 7 else DifferentProgramLoaded
    assert type(await _refused(monkeypatch, product, expected=kind)) is kind


async def test_a_preferred_partial_download_ends_at_an_unknown_state_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    product = _product("MV-07B0")
    options = product[0].program.static.options
    assert options is not None
    options.prefer_partial_download_if_application_loaded = True
    _set_state(product[2], 7)
    error = await _refused(
        monkeypatch, product, DownloadScope.FULL, expected=UnknownLoadState
    )
    assert str(error) == "object 4 reported unknown load state 0x07"
