"""A download compares the manufacturer the device names with the application's before it writes
anything, and is refused by a device of another one."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx.exceptions import ManagementConnectionRefused, ManagementConnectionTimeout
from xknx.telegram import IndividualAddress
from xknx.telegram.apci import PropertyValueRead

from xknxeditor.download import unload
from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.download.errors import (
    OtherManufacturer,
    PropertyAccessRejected,
    UnexpectedAnswer,
)
from xknxeditor.download.manufacturer_check import (
    ManufacturerCheck,
    accepted_manufacturers,
)
from xknxeditor.download.mask_check import DeviceMaskCheck
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.scope import DownloadScope
from xknxeditor.namespaces.intermediate.application_program_static_t_options import (
    ApplicationProgramStaticOptions,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_base_choose_t import (
    LdCtrlBaseChoose,
    LdCtrlBaseChooseWhen,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_compare_prop_t import LdCtrlCompareProp
from xknxeditor.prod import Application

from . import serial_number_support
from .conftest import FakeDevice
from .device_mask_support import _writes
from .serial_number_support import (
    _KEY,
    _SERIAL,
    _STORED,
    _Device,
    _download,
    _User,
    dl,
)
from .wire_audit_support import CaptureDevice, capture_application, capture_master

_OWN = b"\x00\xfa"
_OTHER = b"\x00\x08"
_ADDRESS = IndividualAddress("1.1.5")
_PARTIAL = (
    DownloadScope.PARAMETERS,
    DownloadScope.GROUP_COMMUNICATION,
    DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION,
)
_DOWNLOADS = (DownloadScope.FULL, DownloadScope.APPLICATION, *_PARTIAL)
_UNLOADS = (DownloadScope.UNLOAD, DownloadScope.UNLOAD_ALL)

pytestmark = pytest.mark.usefixtures("no_programming_mode")


def _reads_manufacturer(payload: object) -> bool:
    return isinstance(payload, PropertyValueRead) and (
        payload.object_index,
        payload.property_id,
    ) == (0, 12)


class _Made(_Device):
    """A device of ``manufacturer``, which fails the first reads of it with ``errors``."""

    def __init__(self, manufacturer: bytes = _OWN, *errors: Exception) -> None:
        super().__init__()
        self.properties[0, 12] = manufacturer
        self.errors = list(errors)
        self.connections = 0
        self.ended = False

    def connected(self) -> None:
        self.connections += 1
        self.ended = False

    async def request(self, payload: Any, expected: Any) -> Any:
        if self.ended:
            raise ManagementConnectionRefused("disconnected by the peer")
        if _reads_manufacturer(payload) and self.errors:
            self.sent.append(payload)
            error = self.errors.pop(0)
            self.ended = isinstance(error, ManagementConnectionRefused)
            raise error
        return await super().request(payload, expected)

    @property
    def manufacturer_reads(self) -> int:
        return sum(map(_reads_manufacturer, self.sent))


def _security(secured: bool) -> dict[str, Any]:
    # Secured frames carry 13 octets less.
    return (
        {"security": DeviceSecurity(_ADDRESS, _KEY), "max_apdu_length": 28}
        if secured
        else {}
    )


async def _without_the_check(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope, **options: Any
) -> list[str]:
    """What is sent when the manufacturer is not compared."""
    device = _Made()
    with monkeypatch.context() as patched:
        patched.setattr(dl, "ManufacturerCheck", lambda *_, **__: None)
        await _download(monkeypatch, device, scope, **options)
    assert device.manufacturer_reads == 0
    assert _writes(device)
    return [str(payload) for payload in device.sent]


@pytest.mark.parametrize("secured", [False, True])
@pytest.mark.parametrize("scope", _DOWNLOADS)
async def test_a_device_of_another_manufacturer_gets_nothing_written(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope, secured: bool
) -> None:
    device = _Made(_OTHER)
    with pytest.raises(OtherManufacturer) as error:
        await _download(monkeypatch, device, scope, **_security(secured))
    assert (error.value.found, error.value.expected) == (0x0008, 0x00FA)
    assert _writes(device) == []
    assert not device.restarted


async def test_nobody_is_asked_about_the_serial_number_of_such_a_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for scope in _DOWNLOADS:
        device, user = _Made(_OTHER), _User(True)
        with pytest.raises(OtherManufacturer):
            await _download(
                monkeypatch,
                device,
                scope,
                project_serial_number=_STORED,
                confirm_other_device=user,
            )
        assert user.asked == []


@pytest.mark.parametrize("secured", [False, True])
@pytest.mark.parametrize("stored", [None, _SERIAL], ids=["no number", "number"])
@pytest.mark.parametrize("scope", _DOWNLOADS)
async def test_the_right_manufacturer_adds_one_read_before_the_first_write(
    monkeypatch: pytest.MonkeyPatch,
    scope: DownloadScope,
    stored: bytes | None,
    secured: bool,
) -> None:
    options = {"project_serial_number": stored, **_security(secured)}
    before = await _without_the_check(monkeypatch, scope, **options)
    device = _Made()
    await _download(monkeypatch, device, scope, **options)
    sent = [str(payload) for payload in device.sent]
    read = next(i for i, p in enumerate(device.sent) if _reads_manufacturer(p))
    assert not any(payload in device.sent[:read] for payload in _writes(device))
    assert sent[:read] + sent[read + 1 :] == before


async def test_it_needs_no_connection_of_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for scope in _DOWNLOADS:
        undisturbed, device = _Made(), _Made()
        with monkeypatch.context() as patched:
            patched.setattr(dl, "ManufacturerCheck", lambda *_, **__: None)
            await _download(monkeypatch, undisturbed, scope)
        await _download(monkeypatch, device, scope)
        assert device.connections == undisturbed.connections


@pytest.mark.parametrize("scope", _UNLOADS)
async def test_an_unload_does_not_read_it(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope
) -> None:
    async def write(*_: Any, **__: Any) -> None:
        return None

    monkeypatch.setattr(unload, "write_unloaded_address", write)
    device = _Made(_OTHER)
    await _download(monkeypatch, device, scope)
    assert device.manufacturer_reads == 0
    assert _writes(device)


@pytest.mark.parametrize("scope", _DOWNLOADS)
async def test_it_is_not_read_from_a_device_without_properties(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope
) -> None:
    monkeypatch.setattr(dl, "_property_services", lambda *_: False)
    device = _Made(_OTHER)
    await _download(monkeypatch, device, scope)
    assert device.manufacturer_reads == 0


@pytest.mark.parametrize("scope", _DOWNLOADS)
async def test_an_application_can_turn_the_comparison_off(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope
) -> None:
    """``LegacyDoNotCheckManufacturerId``: a device of another manufacturer is loaded as if
    nothing were compared."""
    before = await _without_the_check(monkeypatch, scope)

    def capture() -> tuple[Application, Any]:
        app, image = capture_application()
        assert app.program.static.options is not None
        app.program.static.options.legacy_do_not_check_manufacturer_id = True
        return app, image

    monkeypatch.setattr(serial_number_support, "capture_application", capture)
    device = _Made(_OTHER)
    await _download(monkeypatch, device, scope)
    assert [str(payload) for payload in device.sent] == before


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param([ManagementConnectionTimeout("silent")] * 2, id="nothing"),
        pytest.param([ManagementConnectionRefused("ended")] * 2, id="disconnect"),
        pytest.param([PropertyAccessRejected("no such property")], id="rejected"),
        pytest.param([UnexpectedAnswer("an error")], id="error"),
        pytest.param(b"", id="empty"),
        pytest.param(b"\x00\x00", id="zero"),
        pytest.param(b"\xff\xff", id="erased"),
        pytest.param(b"\x08", id="one octet"),
    ],
)
@pytest.mark.parametrize("stored", [None, _SERIAL], ids=["no number", "number"])
@pytest.mark.parametrize("scope", _DOWNLOADS)
async def test_a_device_that_does_not_tell_it_is_downloaded_as_before(
    monkeypatch: pytest.MonkeyPatch,
    scope: DownloadScope,
    stored: bytes | None,
    answer: bytes | list[Exception],
) -> None:
    undisturbed = _Made()
    await _download(monkeypatch, undisturbed, scope, project_serial_number=stored)
    device = _Made(answer) if isinstance(answer, bytes) else _Made(_OWN, *answer)
    result = await _download(monkeypatch, device, scope, project_serial_number=stored)
    assert [str(p) for p in _writes(device)] == [str(p) for p in _writes(undisturbed)]
    reads = 2 if isinstance(answer, list) and len(answer) == 2 else 1
    assert device.manufacturer_reads == reads
    if scope is DownloadScope.FULL:
        # The serial number is read all the same.
        assert result.answering_serial_number == _SERIAL


@pytest.mark.parametrize(
    "fault",
    [ManagementConnectionTimeout("silent"), ManagementConnectionRefused("ended")],
    ids=["answer lost", "disconnect"],
)
@pytest.mark.parametrize("scope", _DOWNLOADS)
async def test_a_single_disturbance_does_not_let_another_device_through(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope, fault: Exception
) -> None:
    device = _Made(_OTHER, fault)
    with pytest.raises(OtherManufacturer):
        await _download(monkeypatch, device, scope)
    assert _writes(device) == []


# The error


async def test_the_error_names_both_manufacturers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def refused(master: Any) -> OtherManufacturer:
        app, image = capture_application()
        device = _Made(_OTHER)

        async def open_() -> CaptureDevice:
            return device

        async def close() -> None:
            return None

        monkeypatch.setattr(
            dl,
            "_connection_manager",
            lambda *_: SimpleNamespace(open=open_, close=close, active_key=None),
        )
        with pytest.raises(OtherManufacturer) as error:
            await dl.download(
                cast(Any, SimpleNamespace(current_address=IndividualAddress("1.1.9"))),
                _ADDRESS,
                app,
                image=image,
                master=master,
                scope=DownloadScope.APPLICATION,
            )
        return error.value

    raw = capture_master()
    error = await refused(
        SimpleNamespace(
            raw=raw, manufacturers={"M-0008": "GIRA", "M-00FA": "KNX Association"}
        )
    )
    assert (error.found_name, error.expected_name) == ("GIRA", "KNX Association")
    assert "GIRA" in str(error) and "KNX Association" in str(error)
    assert error.address == _ADDRESS
    # One the master data do not list is named by its id.
    error = await refused(
        SimpleNamespace(raw=raw, manufacturers={"M-00FA": "KNX Association"})
    )
    assert error.found_name == "M-0008"


# Which manufacturers fit


def _application(
    app_id: str,
    *,
    manufacturer: str | None = None,
    original: str | None = None,
    patch: bool = False,
    unchecked: bool = False,
    mask: str = "MV-07B0",
    controls: tuple[object, ...] = (),
) -> Application:
    return cast(
        Application,
        SimpleNamespace(
            manufacturer_id=manufacturer or app_id[:6],
            load_procedures=SimpleNamespace(
                load_procedure=[SimpleNamespace(choice=list(controls))]
            ),
            program=SimpleNamespace(
                id=app_id,
                original_manufacturer=original,
                mask_version=mask,
                linkable=False,
                static=SimpleNamespace(
                    options=ApplicationProgramStaticOptions(
                        legacy_patch_manufacturer_id_in_task_segment=patch,
                        legacy_do_not_check_manufacturer_id=unchecked,
                    )
                ),
            ),
        ),
    )


def _compare(manufacturer: bytes, prop_id: int = 12) -> LdCtrlCompareProp:
    return LdCtrlCompareProp(
        obj_idx=0, prop_id=prop_id, start_element=1, count=1, inline_data=manufacturer
    )


def test_every_manufacturer_that_has_to_do_with_the_product_counts() -> None:
    plain = "M-0064_A-7311-21-35AD"
    assert accepted_manufacturers(_application(plain)) == {0x64}
    # Made by another one: by its id, or by the attribute alone.
    assert accepted_manufacturers(_application(f"{plain}-O000C")) == {0x64, 0x0C}
    assert accepted_manufacturers(_application(plain, original="M-000C")) == {
        0x64,
        0x0C,
    }
    # In the folder of another manufacturer than its id names.
    assert accepted_manufacturers(_application(plain, manufacturer="M-0083")) == {
        0x64,
        0x83,
    }
    # The one a program id is patched with (LegacyPatchManufacturerIdInTaskSegment).
    assert accepted_manufacturers(_application(plain, patch=True)) == {0x64, 0x02}
    # The second application program, and the product.
    second = _application("M-0007_A-0001-01-0000-O0008")
    assert accepted_manufacturers(_application(plain), second) == {0x64, 0x07, 0x08}
    product = "M-0004_H-8.20.2F-0-O000A_HP-7072-21-5CC3-O000A"
    assert accepted_manufacturers(_application(plain), product_id=product) == {
        0x64,
        0x04,
        0x0A,
    }


def test_the_one_the_procedure_compares_itself_counts() -> None:
    plain = "M-0064_A-7311-21-35AD"
    choose = LdCtrlBaseChoose(
        param_ref_id="p",
        when=[LdCtrlBaseChooseWhen(default=True, choice=[_compare(b"\x00\x72")])],
    )
    application = _application(
        plain,
        controls=(_compare(b"\x00\x71"), choose, _compare(b"\x00\x05", prop_id=15)),
    )
    assert accepted_manufacturers(application) == {0x64, 0x71, 0x72}


async def _compared(
    application: Application,
    device: FakeDevice,
    application2: Application | None = None,
) -> int:
    mask_check = DeviceMaskCheck(application)
    check = ManufacturerCheck(
        _ADDRESS, application, mask_check=mask_check, application2=application2
    )
    programmer = DeviceProgrammer(cast(Any, device))
    await mask_check.read(programmer)
    assert await check.compare(programmer)
    assert await check.compare(programmer)
    assert not check.pending
    return sum(map(_reads_manufacturer, device.sent))


@pytest.mark.parametrize("found", [0x64, 0x0C])
async def test_a_device_may_name_either_of_two_manufacturers(found: int) -> None:
    device = FakeDevice(descriptor=0x07B0)
    device.properties[0, 12] = found.to_bytes(2, "big")
    assert await _compared(_application("M-0064_A-7311-21-35AD-O000C"), device) == 1


async def test_it_is_not_read_for_mask_0701() -> None:
    """Neither for an application of that mask nor from a device with it."""
    device = FakeDevice(descriptor=0x0701)
    device.properties[0, 12] = _OTHER
    for mask in "MV-0701", "MV-0700":
        application = _application("M-0064_A-7311-21-35AD", mask=mask)
        assert await _compared(application, device) == 0


@pytest.mark.parametrize(
    ("first", "second"), [(True, None), (True, False), (False, True), (True, True)]
)
async def test_either_application_program_can_turn_the_comparison_off(
    first: bool, second: bool | None
) -> None:
    device = FakeDevice(descriptor=0x07B0)
    device.properties[0, 12] = _OTHER
    application = _application("M-0064_A-7311-21-35AD", unchecked=first)
    application2 = (
        None
        if second is None
        else _application("M-0064_A-7312-21-35AD", unchecked=second)
    )
    assert await _compared(application, device, application2) == 0


async def test_a_second_application_program_alone_does_not_turn_it_off() -> None:
    device = FakeDevice(descriptor=0x07B0)
    device.properties[0, 12] = _OTHER
    with pytest.raises(OtherManufacturer):
        await _compared(
            _application("M-0064_A-7311-21-35AD"),
            device,
            _application("M-0064_A-7312-21-35AD"),
        )
