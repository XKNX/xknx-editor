"""A full download reads the serial number of the device that already has the address, before it
writes anything, so that the project can note it, and asks when it is not the project's. So do
the other downloads when the project has one; an unload fails then without a question."""

from __future__ import annotations

import importlib
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.exceptions import ManagementConnectionRefused, ManagementConnectionTimeout
from xknx.telegram import IndividualAddress
from xknx.telegram.apci import DeviceDescriptorRead, PropertyValueRead

from xknxeditor.download import commissioning, unload
from xknxeditor.download.data_secure import DeviceSecurity, SecureProgrammingError
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.errors import (
    SerialNumberDeclined,
    SerialNumberDiffers,
    SerialNumberTakenOver,
)
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.mask_check import IncompatibleMaskVersion
from xknxeditor.download.partial import DifferentProgramLoaded
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod import MasterData

from .device_mask_support import _writes
from .wire_audit_support import CaptureDevice, capture_application, capture_master

dl = importlib.import_module("xknxeditor.download.download")

_SERIAL = bytes.fromhex("00FA12345678")


def _reads_serial_number(payload: object) -> bool:
    return isinstance(payload, PropertyValueRead) and (
        payload.object_index,
        payload.property_id,
    ) == (0, 11)


class _Device(CaptureDevice):
    """Notes what it was sent before its serial number was read."""

    def __init__(self, serial: bytes | None = _SERIAL) -> None:
        super().__init__()
        self.sent_before: list[object] | None = None
        if serial is not None:
            self.properties[0, 11] = serial

    async def request(self, payload: Any, expected: Any) -> Any:
        if _reads_serial_number(payload):
            self.sent_before = list(self.sent)
        return await super().request(payload, expected)

    def connected(self) -> None:
        """A new connection to the device was opened."""


async def _download(
    monkeypatch: pytest.MonkeyPatch,
    device: _Device,
    scope: DownloadScope = DownloadScope.FULL,
    **options: Any,
) -> DownloadResult:
    app, image = capture_application()

    async def open_() -> CaptureDevice:
        device.connected()
        return device

    async def close() -> None:
        return None

    monkeypatch.setattr(
        dl,
        "_connection_manager",
        lambda _xknx, _address, security: SimpleNamespace(
            open=open_, close=close, active_key=security and security.tool_key
        ),
    )
    return await dl.download(
        cast(XKNX, SimpleNamespace(current_address=IndividualAddress("1.1.250"))),
        "1.1.5",
        app,
        image=image,
        master=cast(
            MasterData, SimpleNamespace(raw=capture_master(), manufacturers={})
        ),
        scope=scope,
        commission=True,
        **{"max_apdu_length": 15, **options},
    )


@pytest.mark.usefixtures("no_programming_mode")
async def test_the_serial_number_is_read_before_anything_is_written(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = _Device()
    result = await _download(monkeypatch, device)
    assert result.answering_serial_number == _SERIAL
    # That is not the one of a device that got its address in programming mode.
    assert result.serial_number is None
    assert device.sent_before is not None
    assert not any(payload in device.sent_before for payload in _writes(device))


@pytest.mark.usefixtures("no_programming_mode")
async def test_a_device_that_does_not_tell_it_is_downloaded_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Silent(_Device):
        async def request(self, payload: Any, expected: Any) -> Any:
            if _reads_serial_number(payload):
                raise ManagementConnectionTimeout("no response")
            return await super().request(payload, expected)

    for device in Silent(), _Device(b""):
        result = await _download(monkeypatch, device)
        assert result.answering_serial_number is None
        assert _writes(device)


@pytest.mark.usefixtures("no_programming_mode")
@pytest.mark.parametrize("scope", [DownloadScope.FULL, DownloadScope.APPLICATION])
async def test_it_is_only_read_where_it_exists(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope
) -> None:
    # A BCU 1 has no properties to read it from.
    monkeypatch.setattr(dl, "_property_services", lambda *_: False)
    device, user = _Device(), _User(False)
    result = await _download(
        monkeypatch,
        device,
        scope,
        project_serial_number=_STORED,
        confirm_other_device=user,
    )
    assert result.answering_serial_number is None
    assert device.sent_before is None
    assert user.asked == []


async def test_a_new_device_reports_the_one_read_in_programming_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def absent(*_: Any) -> None:
        return None

    async def program(*_: Any, **__: Any) -> bytes:
        return _SERIAL

    monkeypatch.setattr(dl, "_device_descriptor", absent)
    monkeypatch.setattr(commissioning, "program_individual_address", program)
    device = _Device()
    result = await _download(monkeypatch, device)
    assert result.serial_number == _SERIAL
    assert result.answering_serial_number is None
    assert device.sent_before is None


# Another device than the project's

_STORED = bytes.fromhex("00FA0A0B0C0D")
_KEY = bytes(range(16))


class _User:
    """Answers the question whether to load the device that answered."""

    def __init__(self, answer: bool) -> None:
        self.answer = answer
        self.asked: list[tuple[bytes, bytes]] = []

    async def __call__(self, found: bytes, stored: bytes) -> bool:
        self.asked.append((found, stored))
        return self.answer


@pytest.mark.parametrize("secured", [False, True])
@pytest.mark.parametrize("answer", [False, True])
async def test_another_device_is_only_loaded_after_a_yes(
    monkeypatch: pytest.MonkeyPatch, answer: bool, secured: bool
) -> None:
    device, user = _Device(), _User(answer)
    security = DeviceSecurity(IndividualAddress("1.1.5"), _KEY)
    with pytest.raises(
        SerialNumberTakenOver if answer else SerialNumberDeclined
    ) as error:
        await _download(
            monkeypatch,
            device,
            project_serial_number=_STORED,
            confirm_other_device=user,
            security=security if secured else None,
        )
    assert user.asked == [(_SERIAL, _STORED)]
    # Also after a yes: the download starts again with the serial number taken over.
    assert _writes(device) == []
    if isinstance(error.value, SerialNumberTakenOver):
        assert error.value.serial_number == _SERIAL
        assert error.value.has_address
        # The key it was reached with tells whose it is.
        assert error.value.key == (_KEY if secured else None)


async def test_another_device_stops_the_download_without_anyone_to_ask(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = _Device()
    with pytest.raises(SerialNumberDiffers) as error:
        await _download(monkeypatch, device, project_serial_number=_STORED)
    assert error.value.found == bytes.fromhex("00FA12345678")
    assert error.value.stored == bytes.fromhex("00FA0A0B0C0D")
    assert "00FA12345678" in str(error.value) and "00FA0A0B0C0D" in str(error.value)
    assert _writes(device) == []


@pytest.mark.usefixtures("no_programming_mode")
@pytest.mark.parametrize(
    ("found", "stored"),
    [
        (_SERIAL, _SERIAL),
        (_SERIAL, None),
        (b"", _STORED),
        # Numbers that cannot tell a device apart.
        (bytes(6), _STORED),
        (_SERIAL, bytes(6)),
    ],
)
async def test_nobody_is_asked_without_two_different_serial_numbers(
    monkeypatch: pytest.MonkeyPatch, found: bytes, stored: bytes | None
) -> None:
    device, user = _Device(found), _User(False)
    await _download(
        monkeypatch, device, project_serial_number=stored, confirm_other_device=user
    )
    assert user.asked == []
    assert _writes(device)


async def test_a_device_of_another_type_is_refused_without_a_question(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device, user = _Device(), _User(True)
    device.descriptor = 0x0701
    with pytest.raises(IncompatibleMaskVersion):
        await _download(
            monkeypatch,
            device,
            project_serial_number=_STORED,
            confirm_other_device=user,
        )
    assert user.asked == []


# The other downloads and unloading

_PARTIAL = (
    DownloadScope.PARAMETERS,
    DownloadScope.GROUP_COMMUNICATION,
    DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION,
)
_DOWNLOADS = (DownloadScope.APPLICATION, *_PARTIAL)
_UNLOADS = (DownloadScope.UNLOAD, DownloadScope.UNLOAD_ALL)


@pytest.fixture
def unloaded_addresses(monkeypatch: pytest.MonkeyPatch) -> list[bytes | None]:
    """The serial numbers the address of an unload of everything was written by."""
    written: list[bytes | None] = []

    async def write(_xknx: Any, _address: Any, serial: bytes | None, **_: Any) -> None:
        written.append(serial)

    monkeypatch.setattr(unload, "write_unloaded_address", write)
    return written


def _telegrams(device: CaptureDevice) -> list[str]:
    return [str(payload) for payload in device.sent]


async def _telegrams_without_a_number(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope
) -> list[str]:
    """What is sent when the project has no serial number: nothing is compared."""
    device = _Device()
    await _download(monkeypatch, device, scope)
    if scope is not DownloadScope.UNLOAD_ALL:
        assert device.sent_before is None
    assert _writes(device)
    return _telegrams(device)


@pytest.mark.usefixtures("unloaded_addresses")
@pytest.mark.parametrize("scope", [*_DOWNLOADS, *_UNLOADS])
async def test_the_same_number_adds_one_read_before_the_first_write(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope
) -> None:
    before = await _telegrams_without_a_number(monkeypatch, scope)
    device, user = _Device(), _User(False)
    await _download(
        monkeypatch,
        device,
        scope,
        project_serial_number=_SERIAL,
        confirm_other_device=user,
    )
    sent = _telegrams(device)
    compared = next(i for i, p in enumerate(device.sent) if _reads_serial_number(p))
    assert not any(payload in device.sent[:compared] for payload in _writes(device))
    assert sent[:compared] + sent[compared + 1 :] == before
    assert user.asked == []


@pytest.mark.parametrize("secured", [False, True])
@pytest.mark.parametrize("answer", [False, True])
@pytest.mark.parametrize("scope", _DOWNLOADS)
async def test_every_download_asks_about_another_device(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope, answer: bool, secured: bool
) -> None:
    device, user = _Device(), _User(answer)
    security = DeviceSecurity(IndividualAddress("1.1.5"), _KEY)
    with pytest.raises(
        SerialNumberTakenOver if answer else SerialNumberDeclined
    ) as error:
        await _download(
            monkeypatch,
            device,
            scope,
            project_serial_number=_STORED,
            confirm_other_device=user,
            security=security if secured else None,
        )
    assert user.asked == [(_SERIAL, _STORED)]
    assert _writes(device) == []
    if isinstance(error.value, SerialNumberTakenOver):
        assert error.value.serial_number == _SERIAL
        assert error.value.has_address
        assert error.value.key == (_KEY if secured else None)


@pytest.mark.parametrize("secured", [False, True])
@pytest.mark.parametrize("scope", _DOWNLOADS)
async def test_after_a_yes_the_other_device_gets_the_whole_application(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope, secured: bool
) -> None:
    """As the editor goes on: with the number taken over, and everything but the address."""
    options: dict[str, Any] = {}
    if secured:
        # Secured frames carry 13 octets less.
        options["max_apdu_length"] = 28
        options["security"] = DeviceSecurity(IndividualAddress("1.1.5"), _KEY)
    expected = _Device()
    await _download(monkeypatch, expected, DownloadScope.APPLICATION, **options)
    device, user = _Device(), _User(True)
    options["confirm_other_device"] = user
    with pytest.raises(SerialNumberTakenOver) as error:
        await _download(
            monkeypatch, device, scope, project_serial_number=_STORED, **options
        )
    assert _writes(device) == []
    await _download(
        monkeypatch,
        device,
        scope.for_another_device,
        project_serial_number=error.value.serial_number,
        **options,
    )
    assert user.asked == [(_SERIAL, _STORED)]
    assert _writes(device)
    assert list(map(str, _writes(device))) == list(map(str, _writes(expected)))


def test_only_a_part_of_the_application_becomes_the_whole_of_it() -> None:
    parts = {DownloadScope.PARTIAL, *_PARTIAL}
    assert {
        scope for scope in DownloadScope if scope.for_another_device is not scope
    } == parts
    assert {scope.for_another_device for scope in parts} == {DownloadScope.APPLICATION}


@pytest.mark.parametrize("scope", [*_DOWNLOADS, *_UNLOADS])
async def test_without_anyone_to_ask_it_fails_and_an_unload_never_asks(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope
) -> None:
    device, user = _Device(), _User(True)
    with pytest.raises(SerialNumberDiffers) as error:
        await _download(
            monkeypatch,
            device,
            scope,
            project_serial_number=_STORED,
            confirm_other_device=user if scope in _UNLOADS else None,
        )
    assert (error.value.found, error.value.stored) == (_SERIAL, _STORED)
    assert "00FA12345678" in str(error.value) and "00FA0A0B0C0D" in str(error.value)
    assert user.asked == []
    assert _writes(device) == []


async def test_the_question_is_asked_with_the_connection_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The user may take longer to answer than the device keeps a connection open."""
    device = _Device()
    connections: list[str] = []

    async def confirm(_found: bytes, _stored: bytes) -> bool:
        connections.append("asked")
        return False

    async def open_() -> CaptureDevice:
        connections.append("open")
        return device

    async def close() -> None:
        connections.append("close")

    def manager(*_: Any) -> Any:
        return SimpleNamespace(open=open_, close=close, active_key=None)

    app, image = capture_application()
    monkeypatch.setattr(dl, "_connection_manager", manager)
    with pytest.raises(SerialNumberDeclined):
        await dl.download(
            cast(XKNX, object()),
            "1.1.5",
            app,
            image=image,
            master=cast(MasterData, SimpleNamespace(raw=capture_master())),
            scope=DownloadScope.APPLICATION,
            project_serial_number=_STORED,
            confirm_other_device=confirm,
        )
    assert connections == ["open", "close", "asked"]


@pytest.mark.usefixtures("unloaded_addresses")
@pytest.mark.parametrize("stored", [None, bytes(6)], ids=["none", "suspicious"])
@pytest.mark.parametrize("scope", [*_DOWNLOADS, *_UNLOADS])
async def test_nothing_is_read_without_a_number_that_tells_the_device_apart(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope, stored: bytes | None
) -> None:
    before = await _telegrams_without_a_number(monkeypatch, scope)
    device = _Device()
    await _download(monkeypatch, device, scope, project_serial_number=stored)
    assert _telegrams(device) == before


class _Unreadable(_Device):
    """Fails the reads of its serial number before the first write with ``error``, or answers
    them with ``serial``."""

    def __init__(self, serial: bytes = _SERIAL, error: Exception | None = None) -> None:
        super().__init__(serial)
        self.error = error

    async def request(self, payload: Any, expected: Any) -> Any:
        if (
            _reads_serial_number(payload)
            and self.error is not None
            and not _writes(self)
        ):
            self.sent.append(payload)
            raise self.error
        return await super().request(payload, expected)


@pytest.mark.usefixtures("unloaded_addresses")
@pytest.mark.parametrize("answer", ["nothing", "empty", "suspicious"])
@pytest.mark.parametrize("scope", [*_DOWNLOADS, *_UNLOADS])
async def test_a_number_that_cannot_be_compared_changes_nothing_after_it(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope, answer: str
) -> None:
    before = await _telegrams_without_a_number(monkeypatch, scope)
    device = {
        "nothing": lambda: _Unreadable(error=ManagementConnectionTimeout("silent")),
        "empty": lambda: _Unreadable(b""),
        "suspicious": lambda: _Unreadable(bytes(6)),
    }[answer]()
    user = _User(False)
    await _download(
        monkeypatch,
        device,
        scope,
        project_serial_number=_STORED,
        confirm_other_device=user,
    )
    assert user.asked == []
    sent = _telegrams(device)
    compared = next(i for i, p in enumerate(device.sent) if _reads_serial_number(p))
    if scope is DownloadScope.UNLOAD_ALL and answer != "nothing":
        # Its own way to the unloaded address depends on the number, after the procedure.
        assert _writes(device)
        return
    # One that fails is read once more, and then no more.
    reads = 2 if answer == "nothing" else 1
    assert all(map(_reads_serial_number, device.sent[compared : compared + reads]))
    assert sent[:compared] + sent[compared + reads :] == before


class _Disturbed(_Device):
    """A single disturbance, before anything is written: the answer to the read of the serial
    number is lost (``answer``), or the device ends the connection during that read
    (``serial number``) or the one of its mask (``mask``)."""

    def __init__(self, disturbance: str) -> None:
        super().__init__()
        self.disturbance: str | None = disturbance
        self.ended = False

    def connected(self) -> None:
        self.ended = False

    async def send_data(self, payload: Any, wait_for_ack: bool = True) -> None:
        if self.ended:
            raise ManagementConnectionRefused("disconnected by the peer")
        await super().send_data(payload, wait_for_ack)

    async def request(self, payload: Any, expected: Any) -> Any:
        if self.ended:
            raise ManagementConnectionRefused("disconnected by the peer")
        if self.disturbance == "mask":
            disturbed = isinstance(payload, DeviceDescriptorRead)
        else:
            disturbed = self.disturbance is not None and _reads_serial_number(payload)
        if not disturbed:
            return await super().request(payload, expected)
        self.ended = self.disturbance != "answer"
        ended_at_number = self.disturbance == "serial number"
        self.disturbance = None
        if ended_at_number:
            raise ManagementConnectionRefused("disconnected by the peer")
        raise ManagementConnectionTimeout("no response")


_DISTURBED = [
    (scope, disturbance)
    for scope in (DownloadScope.FULL, *_DOWNLOADS, *_UNLOADS)
    for disturbance in ("answer", "serial number", "mask")
    # The others read the mask on a connection before, and fail with it.
    if disturbance != "mask" or scope in (DownloadScope.APPLICATION, *_UNLOADS)
]


@pytest.mark.usefixtures("no_programming_mode", "unloaded_addresses")
@pytest.mark.parametrize(("scope", "disturbance"), _DISTURBED)
async def test_a_single_disturbance_does_not_let_another_device_through(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope, disturbance: str
) -> None:
    device, user = _Disturbed(disturbance), _User(False)
    with pytest.raises(
        SerialNumberDiffers if scope in _UNLOADS else SerialNumberDeclined
    ):
        await _download(
            monkeypatch,
            device,
            scope,
            project_serial_number=_STORED,
            confirm_other_device=user,
        )
    assert device.disturbance is None
    assert user.asked == ([] if scope in _UNLOADS else [(_SERIAL, _STORED)])
    assert _writes(device) == []


@pytest.mark.usefixtures("no_programming_mode", "unloaded_addresses")
@pytest.mark.parametrize(("scope", "disturbance"), _DISTURBED)
async def test_the_project_s_device_is_written_as_ever_after_a_single_disturbance(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope, disturbance: str
) -> None:
    undisturbed, device, user = _Device(), _Disturbed(disturbance), _User(False)
    for each in undisturbed, device:
        await _download(
            monkeypatch,
            each,
            scope,
            project_serial_number=_SERIAL,
            confirm_other_device=user,
        )
    assert device.disturbance is None
    assert user.asked == []
    assert _writes(device)
    assert list(map(str, _writes(device))) == list(map(str, _writes(undisturbed)))


@pytest.mark.usefixtures("no_programming_mode")
async def test_a_number_nothing_is_compared_with_is_read_only_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = _Unreadable(error=ManagementConnectionTimeout("silent"))
    await _download(monkeypatch, device)
    assert sum(map(_reads_serial_number, device.sent)) == 1


@pytest.mark.parametrize("scope", _PARTIAL)
@pytest.mark.parametrize("loaded", ["another application", "none"])
async def test_a_partial_download_refuses_another_application_without_a_question(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope, loaded: str
) -> None:
    device, user = _Device(), _User(True)
    if loaded == "none":
        device.load_states[4] = LoadState.UNLOADED
    else:
        device.properties[4, 13] = bytes.fromhex("00fa099910")
    with pytest.raises(DifferentProgramLoaded):
        await _download(
            monkeypatch,
            device,
            scope,
            project_serial_number=_STORED,
            confirm_other_device=user,
        )
    assert user.asked == []
    assert _writes(device) == []


@pytest.mark.parametrize("scope", [DownloadScope.APPLICATION, DownloadScope.PARAMETERS])
async def test_a_device_that_accepts_no_key_fails_as_before(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope
) -> None:
    user = _User(True)
    app, image = capture_application()

    async def open_() -> CaptureDevice:
        raise SecureProgrammingError("no key fits")

    async def close() -> None:
        return None

    monkeypatch.setattr(
        dl, "_connection_manager", lambda *_: SimpleNamespace(open=open_, close=close)
    )
    with pytest.raises(SecureProgrammingError, match="no key fits"):
        await dl.download(
            cast(XKNX, object()),
            "1.1.5",
            app,
            image=image,
            master=cast(MasterData, SimpleNamespace(raw=capture_master())),
            scope=scope,
            security=DeviceSecurity(IndividualAddress("1.1.5"), _KEY),
            project_serial_number=_STORED,
            confirm_other_device=user,
        )
    assert user.asked == []


async def test_an_unload_by_a_reset_compares_it_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(dl, "unloads_by_master_reset", lambda _application: True)
    device = _Device()
    with pytest.raises(SerialNumberDiffers):
        await _download(
            monkeypatch, device, DownloadScope.UNLOAD_ALL, project_serial_number=_STORED
        )
    assert device.master_reset is None
    result = await _download(
        monkeypatch, device, DownloadScope.UNLOAD_ALL, project_serial_number=_SERIAL
    )
    assert result.factory_reset
    assert device.master_reset is not None


async def test_an_unload_without_a_procedure_compares_it_before_what_follows(
    monkeypatch: pytest.MonkeyPatch, unloaded_addresses: list[bytes | None]
) -> None:
    monkeypatch.setattr(dl, "_resolve_controls", lambda *_, **__: [])
    device = _Device()
    for other in _Disturbed("answer"), _Disturbed("serial number"), device:
        with pytest.raises(SerialNumberDiffers):
            await _download(
                monkeypatch,
                other,
                DownloadScope.UNLOAD_ALL,
                project_serial_number=_STORED,
            )
        assert _writes(other) == []
    assert unloaded_addresses == []
    await _download(
        monkeypatch, device, DownloadScope.UNLOAD_ALL, project_serial_number=_SERIAL
    )
    assert len(unloaded_addresses) == 1
