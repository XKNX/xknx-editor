"""The texts of failed address assignments, downloads and unloads in the Operations panel."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx.exceptions import (
    CommunicationError,
    ConfirmationError,
    ManagementConnectionError,
    ManagementConnectionRefused,
    ManagementConnectionTimeout,
)
from xknx.telegram import IndividualAddress

from editor_gui.strings import get_locale, set_locale
from xknxeditor.app.plugins.connection.lost_connection import InterfaceConnectionLost
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import (
    BusAction,
    OperationState,
    ProgramQueue,
    QueueItem,
)
from xknxeditor.download import errors as e
from xknxeditor.download.communication_path import CommunicationPathError
from xknxeditor.download.data_secure import (
    BackboneKeyNotWritten,
    KeyRequired,
    KeysNotAccepted,
    SecureProgrammingError,
)
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.partial import (
    DifferentProgramLoaded,
    GroupTablesNotLoaded,
    ProgramNotLoaded,
)
from xknxeditor.download.preflight import LoadablePart
from xknxeditor.download.programmer import ApduRestriction
from xknxeditor.download.scope import DownloadScope

_ADDRESS = IndividualAddress("1.1.5")
_OTHER = IndividualAddress("1.1.9")
_NEW = IndividualAddress("15.15.255")
_SERIAL = bytes.fromhex("00FA12345678")
_STORED = bytes.fromhex("00FA0A0B0C0D")
_DETAIL = "technical detail"


@pytest.fixture(autouse=True)
def _language() -> Iterator[None]:  # pyright: ignore[reportUnusedFunction]
    before = get_locale()
    yield
    set_locale(before)


def _caused[E: BaseException](error: E, cause: BaseException) -> E:
    error.__cause__ = cause
    return error


_STATES: dict[int, Callable[[], str]] = {
    LoadState.UNLOADED: lambda: S.LOAD_STATE_UNLOADED,
    LoadState.LOADING: lambda: S.LOAD_STATE_LOADING,
    LoadState.ERROR: lambda: S.LOAD_STATE_ERROR,
    LoadState.UNLOADING: lambda: S.LOAD_STATE_UNLOADING,
    LoadState.LOAD_COMPLETING: lambda: S.LOAD_STATE_LOAD_COMPLETING,
}

# Each kind of error, its text, and the values from its fields that the text has to show.
_KINDS: list[tuple[BaseException, Callable[[], str], tuple[str, ...]]] = [
    (
        GroupTablesNotLoaded(
            [
                (LoadablePart.ADDRESS_TABLE, LoadState.UNLOADED),
                (LoadablePart.ASSOCIATION_TABLE, LoadState.ERROR),
            ]
        ),
        lambda: S.GROUP_TABLES_NOT_LOADED.format(
            tables=f"{S.TABLE_NAME_ADDRESS}, {S.TABLE_NAME_ASSOCIATION}",
            scope=S.SCOPE_APPLICATION,
        ),
        (),
    ),
    (DifferentProgramLoaded(_DETAIL), lambda: S.DIFFERENT_PROGRAM_LOADED, ()),
    *(
        (
            ProgramNotLoaded(_DETAIL, state),
            lambda text=text: S.APPLICATION_PROGRAM_NOT_LOADED.format(
                state=text(), scope=S.SCOPE_APPLICATION
            ),
            (),
        )
        for state, text in _STATES.items()
    ),
    (
        ProgramNotLoaded(_DETAIL, LoadState.ERROR, pei_program=True),
        lambda: S.PEI_PROGRAM_NOT_LOADED.format(
            state=S.LOAD_STATE_ERROR, scope=S.SCOPE_APPLICATION
        ),
        ("PEI",),
    ),
    (
        ProgramNotLoaded(_DETAIL, 7),
        lambda: S.APPLICATION_PROGRAM_NOT_LOADED.format(
            state=S.LOAD_STATE_UNKNOWN.format(number=7), scope=S.SCOPE_APPLICATION
        ),
        ("7",),
    ),
    (e.NoDeviceInProgrammingMode(), lambda: S.NO_DEVICE_IN_PROGRAMMING_MODE, ()),
    (e.NoDeviceToAddress(_DETAIL), lambda: S.NO_DEVICE_IN_PROGRAMMING_MODE, ()),
    (
        e.SeveralDevicesInProgrammingMode([_OTHER, _ADDRESS]),
        lambda: S.SEVERAL_IN_PROGRAMMING_MODE.format(devices="1.1.5, 1.1.9"),
        ("1.1.5", "1.1.9"),
    ),
    (
        e.SeveralDevicesToAddress([_NEW, _ADDRESS]),
        lambda: S.SEVERAL_IN_PROGRAMMING_MODE.format(
            devices=f"1.1.5, {S.ONE_NEW_DEVICE.format(address=_NEW)}"
        ),
        ("1.1.5", "15.15.255"),
    ),
    (
        e.SeveralDevicesToAddress([_NEW, _NEW]),
        lambda: S.SEVERAL_IN_PROGRAMMING_MODE.format(
            devices=S.SEVERAL_NEW_DEVICES.format(address=_NEW)
        ),
        ("15.15.255",),
    ),
    (
        e.SeveralDevicesInProgrammingMode([_OTHER, _OTHER]),
        lambda: S.SEVERAL_IN_PROGRAMMING_MODE.format(
            devices=S.SEVERAL_DEVICES_AT_ADDRESS.format(address=_OTHER)
        ),
        ("1.1.9",),
    ),
    (
        e.OtherDeviceInProgrammingMode(_OTHER, _ADDRESS),
        lambda: S.OTHER_IN_PROGRAMMING_MODE.format(found="1.1.9", expected="1.1.5"),
        ("1.1.9", "1.1.5"),
    ),
    (
        e.ProgrammingModeStillOn(_DETAIL, _ADDRESS),
        lambda: S.PROGRAMMING_MODE_LEFT_ON.format(address="1.1.5"),
        ("1.1.5",),
    ),
    (
        e.SerialNumberNotFoundError(_DETAIL, _SERIAL),
        lambda: S.SERIAL_NUMBER_NOT_FOUND.format(serial="00FA:12345678"),
        ("00FA:12345678",),
    ),
    (
        e.SerialNumberNotReadable(_DETAIL, _ADDRESS),
        lambda: S.SERIAL_NUMBER_NOT_READABLE.format(address="1.1.5"),
        ("1.1.5",),
    ),
    (
        e.AddressNotTaken(_DETAIL, _SERIAL, _ADDRESS),
        lambda: S.ADDRESS_NOT_TAKEN.format(serial="00FA:12345678", address="1.1.5"),
        ("00FA:12345678", "1.1.5"),
    ),
    (
        e.SerialNumberDiffers(_DETAIL, _SERIAL, _STORED),
        lambda: S.SERIAL_NUMBER_DIFFERS.format(
            found="00FA:12345678", stored="00FA:0A0B0C0D"
        ),
        ("00FA:12345678", "00FA:0A0B0C0D"),
    ),
    (
        e.OtherManufacturer(_ADDRESS, 0x0008, 0x0064, "GIRA", "Example"),
        lambda: S.OTHER_MANUFACTURER.format(found="GIRA", expected="Example"),
        ("GIRA", "Example"),
    ),
    (
        e.SerialNumberNotCompared(_DETAIL, _STORED),
        lambda: S.SERIAL_NUMBER_NOT_COMPARED.format(stored="00FA:0A0B0C0D"),
        ("00FA:0A0B0C0D",),
    ),
    (
        e.AddressTaken(_ADDRESS),
        lambda: S.ADDRESS_TAKEN.format(address="1.1.5"),
        ("1.1.5",),
    ),
    (
        e.NoAnswerAfterAddressWrite(_ADDRESS),
        lambda: S.ADDRESS_NOT_CONFIRMED.format(address="1.1.5"),
        ("1.1.5",),
    ),
    (
        e.NoAnswerAfterRestart(_ADDRESS),
        lambda: S.NO_ANSWER_AFTER_RESTART.format(address="1.1.5"),
        ("1.1.5",),
    ),
    (
        e.RestartNotTaken(_ADDRESS),
        lambda: S.RESTART_NOT_TAKEN.format(address="1.1.5"),
        ("1.1.5",),
    ),
    (
        e.RestartUnconfirmed(_ADDRESS),
        lambda: S.RESTART_NOT_KNOWN,
        (),
    ),
    (KeysNotAccepted(_DETAIL), lambda: S.KEYS_NOT_ACCEPTED, ()),
    (KeyRequired(_DETAIL), lambda: S.KEY_REQUIRED, ()),
    (BackboneKeyNotWritten(_DETAIL), lambda: S.BACKBONE_KEY_NOT_WRITTEN, ()),
    (e.ToolKeyNotTaken(_DETAIL), lambda: S.TOOL_KEY_NOT_TAKEN, ()),
    (e.MasterDataRequired(_DETAIL), lambda: S.MASTER_DATA_REQUIRED, ()),
    (e.MasterResetRefused(2, 0, 1), lambda: S.RESET_REFUSED_ACCESS, ()),
    (e.MasterResetRefused(2, 0, 2), lambda: S.RESET_REFUSED_TYPE, ()),
    (e.MasterResetRefused(2, 0, 7), lambda: S.RESET_REFUSED.format(code=7), ("7",)),
    (e.TooManyEntries(_DETAIL), lambda: S.TOO_MANY_ENTRIES, ()),
    (
        e.InsufficientApduLength(15, ApduRestriction.DEVICE, 34),
        lambda: S.DEVICE_TELEGRAMS_TOO_SHORT.format(usable=15, required=34),
        ("15", "34"),
    ),
    (
        e.InsufficientApduLength(15, ApduRestriction.INTERFACE, 34),
        lambda: S.CONNECTION_TELEGRAMS_TOO_SHORT.format(usable=15, required=34),
        ("15", "34"),
    ),
    (e.CompareMismatch(_DETAIL), lambda: S.CONTENT_DIFFERS, ()),
    (
        e.CompareMismatch(
            _DETAIL,
            object_index=0,
            property_id=78,
            expected=b"\x00\x11\x22",
            read=b"\x00\x11\x33",
            mask=b"\x00\xff\xff",
        ),
        lambda: S.VALUE_DIFFERS.format(
            read="00 11 33", expected="xx 11 22", object=0, property=78
        ),
        ("00 11 33", "xx 11 22", "78"),
    ),
    # A property that holds a key (56: the tool key): only how long the values are.
    (
        e.CompareMismatch(
            _DETAIL,
            object_index=4,
            property_id=56,
            expected=bytes(range(16)),
            read=bytes(range(16, 32)),
        ),
        lambda: S.VALUE_DIFFERS.format(
            read="<16 octets>", expected="<16 octets>", object=4, property=56
        ),
        ("<16 octets>", "56"),
    ),
    (e.PropertyAccessRejected(_DETAIL), lambda: S.ACCESS_REFUSED, ()),
    (e.MemoryReadNotAnswered(_DETAIL), lambda: S.MEMORY_NOT_ANSWERED, ()),
    (e.MemoryWriteNotAcknowledged(_DETAIL), lambda: S.MEMORY_NOT_ANSWERED, ()),
    (e.UnexpectedAnswer(_DETAIL), lambda: S.UNEXPECTED_ANSWER, ()),
    (e.LoadStateError(_DETAIL), lambda: S.LOAD_STEP_FAILED, ()),
    (e.LoadStateMachineInError(3, "LOADED"), lambda: S.LOAD_STEP_FAILED, ()),
    (
        e.DeviceStoppedAnswering(_DETAIL, _ADDRESS),
        lambda: S.DEVICE_STOPPED_ANSWERING.format(address="1.1.5"),
        ("1.1.5",),
    ),
    (e.ConnectionDisturbed(_DETAIL), lambda: S.CONNECTION_DISTURBED, ()),
    (ManagementConnectionRefused(_DETAIL), lambda: S.CONNECTION_ENDED, ()),
    (e.ConnectionEndedUnanswered(_DETAIL), lambda: S.CONNECTION_ENDED, ()),
    (e.FrameNotSent(_DETAIL), lambda: S.TELEGRAM_NOT_SENT, ()),
    (CommunicationError(_DETAIL), lambda: S.TELEGRAM_NOT_SENT, ()),
]


def _item(**fields: Any) -> QueueItem:
    fields.setdefault("scope", DownloadScope.PARAMETERS)
    return QueueItem(node_id=1, address="1.1.5", name="", **fields)


def _describe(item: QueueItem, error: BaseException) -> str | None:
    plugin = SimpleNamespace(
        _api=SimpleNamespace(project=SimpleNamespace(devices=[], download_generation=0))
    )
    return OperationsService._describe_program_error(cast(Any, plugin), item, error)  # pyright: ignore[reportPrivateUsage]


def _failed(error: BaseException, item: QueueItem | None = None) -> str:
    """What the Operations panel shows, and MCP returns, for an operation that ended so."""
    future: Future[Any] = Future()
    queue = ProgramQueue(
        is_busy=lambda: False,
        start=lambda _item: future,
        error_text=OperationsService.program_error_text,
        describe_error=_describe,
    )
    queue.enqueue(item or _item())
    future.set_exception(error)
    (ended,) = queue.history
    assert ended.state is OperationState.FAILED and ended.message is not None
    return ended.message


@pytest.mark.parametrize("language", ["en", "de"])
@pytest.mark.parametrize(
    ("error", "text", "values"),
    [pytest.param(*k, id=f"{i}-{type(k[0]).__name__}") for i, k in enumerate(_KINDS)],
)
def test_each_kind_of_error_has_its_text(
    error: BaseException,
    text: Callable[[], str],
    values: tuple[str, ...],
    language: str,
) -> None:
    english = str(error)
    set_locale(language)
    message = _failed(error)
    assert message == text()
    assert all(value in message for value in values)
    # The technical text is for the log.
    assert _DETAIL not in message
    assert str(error) == english
    if language == "de":
        set_locale("en")
        assert text() != message


@pytest.mark.parametrize(
    "error",
    [
        ManagementConnectionError("something new"),
        e.DownloadError("something new"),
        e.VerificationError("something new"),
        e.ImageError("something new"),
        e.ProgrammingModeError("something new"),
        e.SerialNumberNotFoundError("something new"),
        e.AddressInUseError("something new"),
        SecureProgrammingError("something new"),
        RuntimeError("something new"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_an_error_without_a_text_is_shown_with_its_own(error: BaseException) -> None:
    set_locale("de")
    assert _failed(error) == "something new"


def test_the_message_of_the_manufacturer_is_shown_as_such() -> None:
    rejected = e.PropertyAccessRejected("x", product_text=" Firmware passt nicht. ")
    product = S.PRODUCT_MESSAGE.format(text="Firmware passt nicht")
    assert _failed(rejected) == product
    compared = e.CompareMismatch(
        "x",
        object_index=4,
        property_id=13,
        expected=b"\x01",
        read=b"\x02",
        object_label="type 40960 instance 1",
        product_text="Firmware passt nicht",
    )
    values = S.VALUE_DIFFERS.format(
        read="02", expected="01", object="type 40960 instance 1", property=13
    )
    assert _failed(compared) == f"{product} {values}"
    # An empty one tells nothing.
    assert _failed(e.CompareMismatch("x", product_text=" ")) == S.CONTENT_DIFFERS


def test_what_an_operation_left_behind_is_told_with_its_cause() -> None:
    left = S.PROGRAMMING_MODE_LEFT_ON.format(address="1.1.9 / 1.1.5")
    keys = KeysNotAccepted("x")
    error = _caused(e.ProgrammingModeLeftOn("x", _OTHER, _ADDRESS), keys)
    assert _failed(error) == f"{S.KEYS_NOT_ACCEPTED} {left}"
    unknown = _caused(e.ProgrammingModeStillOn("x", _ADDRESS), RuntimeError("Broken."))
    text = S.PROGRAMMING_MODE_LEFT_ON.format(address="1.1.5")
    assert _failed(unknown) == f"Broken. {text}"
    # Also when the interface did not confirm in time, which has a text of its own.
    slow = _caused(e.ProgrammingModeLeftOn("x", _ADDRESS), ConfirmationError("x"))
    assert _failed(slow) == (
        f"{S.INTERFACE_NOT_CONFIRMING} {text} {S.SLOW_CONNECTION_HINT}"
    )
    partial = _caused(e.PartialDownloadError("x"), e.ToolKeyNotTaken("x"))
    assert _failed(partial) == S.PARTIAL_DOWNLOAD_FAILED.format(
        cause=S.TOOL_KEY_NOT_TAKEN
    )


def test_a_lost_connection_is_told_instead_of_what_it_caused() -> None:
    lost = InterfaceConnectionLost("KNX/IP interface not connected")
    unanswered = _caused(e.NoAnswerAfterAddressWrite(_ADDRESS), lost)
    assert OperationsService.program_error_text(unanswered) == S.CONNECTION_LOST
    # A restart that was sent before may have arrived.
    unknown = _caused(e.RestartUnconfirmed(_ADDRESS), lost)
    assert OperationsService.program_error_text(unknown) == S.RESTART_NOT_KNOWN
    # What was left behind is told all the same.
    error = _caused(e.ProgrammingModeLeftOn("x", _ADDRESS), unanswered)
    assert OperationsService.program_error_text(error) == (
        f"{S.CONNECTION_LOST} {S.PROGRAMMING_MODE_LEFT_ON.format(address=_ADDRESS)}"
    )


def test_a_connection_error_without_a_text_of_its_own_tells_its_cause() -> None:
    # As xknx reports a telegram it could not send.
    set_locale("de")
    refused = CommunicationError("interface unavailable")
    error = _caused(ManagementConnectionError("Error while sending Telegram"), refused)
    assert _failed(error) == S.TELEGRAM_NOT_SENT
    partial = _caused(e.PartialDownloadError("x"), error)
    assert _failed(partial) == S.PARTIAL_DOWNLOAD_FAILED.format(
        cause=S.TELEGRAM_NOT_SENT
    )
    # A cause without a text tells no more than the error itself.
    error = _caused(ManagementConnectionError("something new"), RuntimeError("Broken"))
    assert _failed(error) == "something new"


def test_a_canceled_overwrite_tells_of_the_programming_mode() -> None:
    set_locale("de")
    future: Future[Any] = Future()
    queue = ProgramQueue(
        is_busy=lambda: False,
        start=lambda _item: future,
        cancel=lambda _future: None,
        error_text=OperationsService.program_error_text,
    )
    queue.enqueue(_item())
    queue.cancel_current()
    future.set_exception(
        _caused(
            e.ProgrammingModeLeftOn("canceled", _OTHER, _ADDRESS),
            asyncio.CancelledError(),
        )
    )
    (ended,) = queue.history
    assert ended.state is OperationState.CANCELED
    left = S.PROGRAMMING_MODE_LEFT_ON.format(address="1.1.9 / 1.1.5")
    assert ended.message == f"{S.OPERATION_CANCELED_BY_USER} {left}"


def test_the_cause_is_told_where_it_has_a_text() -> None:
    keys = KeysNotAccepted("x")
    used = S.ADDRESS_USED_BY_OTHER_DEVICE.format(address="1.1.5")
    error: BaseException = e.AddressUsedByOtherDevice(_ADDRESS, _DETAIL)
    assert _failed(_caused(error, keys)) == f"{used} {S.KEYS_NOT_ACCEPTED}"
    path = S.COMMUNICATION_PATH_NOT_OPENED.format(coupler="1.1.0")
    error = CommunicationPathError(IndividualAddress("1.1.0"), _DETAIL)
    assert _failed(_caused(error, keys)) == f"{path} {S.KEYS_NOT_ACCEPTED}"
    assert _failed(_caused(error, RuntimeError(_DETAIL))) == path
    written = S.ADDRESS_NOT_CONFIRMED.format(address="1.1.5")
    error = e.NoAnswerAfterAddressWrite(_ADDRESS)
    assert _failed(_caused(error, keys)) == f"{written} {S.KEYS_NOT_ACCEPTED}"
    # That nobody answered is not told twice.
    silent = _caused(error, ManagementConnectionTimeout("x"))
    assert _failed(silent) == f"{written} {S.NO_RESPONSE_HINT}"


def _device(*, secure: bool) -> Any:
    facts = SimpleNamespace(is_secure_enabled=secure)
    return SimpleNamespace(
        app=SimpleNamespace(facts=facts), individual_address="1.1.5", name=""
    )


@pytest.mark.parametrize(
    ("secure", "key", "without_key"),
    [(True, False, True), (True, True, False), (False, False, False)],
)
def test_a_device_addressed_without_a_key(
    secure: bool, key: bool, without_key: bool
) -> None:
    service = ConnectionService()
    ring = SimpleNamespace(
        device_security=lambda _address: object() if key else None,
        is_loaded=lambda: True,
    )
    service.keyring = cast(Any, ring)
    operations = cast(Any, SimpleNamespace(_api=SimpleNamespace(connection=service)))
    addressed = OperationsService._addressed_without_key(  # pyright: ignore[reportPrivateUsage]
        operations, _device(secure=secure)
    )
    assert addressed is without_key


def test_no_answer_names_knx_secure_only_for_a_device_without_a_key() -> None:
    timeout = ManagementConnectionTimeout("x")
    secure = S.NO_RESPONSE_SECURE_HINT
    expected = f"{S.DEVICE_NOT_RESPONDING} {S.NO_RESPONSE_HINT}"
    assert _failed(timeout) == expected
    assert _failed(timeout, _item(without_key=True)) == f"{expected} {secure}"
    # A full download of a new device, and one that failed on the way.
    new = _failed(timeout, _item(without_key=True, scope=DownloadScope.FULL))
    assert new.endswith(f"{S.NO_RESPONSE_NEW_DEVICE_HINT} {secure}")
    partial = _caused(e.PartialDownloadError("x"), timeout)
    assert _failed(partial, _item(without_key=True)).endswith(
        f"{S.NO_RESPONSE_HINT} {secure}"
    )
    # A device that is there: nothing to check on the way to it.
    used = _caused(e.AddressUsedByOtherDevice(_ADDRESS, "x"), timeout)
    text = f"{S.ADDRESS_USED_BY_OTHER_DEVICE.format(address='1.1.5')} {S.DEVICE_NOT_RESPONDING}"
    assert _failed(used) == text
    assert _failed(used, _item(without_key=True)) == f"{text} {secure}"
    # Another error than no answer says nothing of it.
    assert secure not in _failed(e.ToolKeyNotTaken("x"), _item(without_key=True))
    # Nor does the one that says itself that the key is missing.
    assert _failed(KeyRequired("x"), _item(without_key=True)) == S.KEY_REQUIRED


@pytest.mark.parametrize(
    ("tool_key", "info", "without_key"),
    [(None, None, True), (b"key", None, False), (b"key", False, True)],
    ids=["download", "download with a Tool Key", "device info"],
)
def test_the_operation_notes_at_its_start_that_no_key_is_used(
    tool_key: bytes | None, info: bool | None, without_key: bool
) -> None:
    """A download that gives the device its Tool Key starts with a key; reading the device does
    not."""
    device = _device(secure=True)
    operations = cast(Any, object.__new__(OperationsService))
    operations._api = SimpleNamespace(
        connection=ConnectionService(),
        project=SimpleNamespace(
            find_device_by_node_id=lambda _node: device,
            require_unchanged=lambda: None,
            download_tool_key=lambda _device: tool_key,
        ),
    )
    operations._matches_download_target = lambda *_args: True

    class Reached(Exception):
        pass

    def stop(*_args: object) -> None:
        raise Reached

    # As far as it has to get.
    operations._start_device_info = stop
    operations._api.project.download_ip_secure = stop
    item = _item(device_info=info)
    with pytest.raises(Reached):
        operations._start_queued(item)
    assert item.without_key is without_key


def test_a_device_with_a_key_of_the_project_is_reached_with_it() -> None:
    service = ConnectionService()
    keys: list[Any] = [SimpleNamespace(held=(bytes(16),), fdsk=None)]
    service.project_keys = lambda _device: keys[0]
    assert service.has_key(_device(secure=True))
    # Its certificate alone: the device is still addressed in the clear.
    keys[0] = SimpleNamespace(held=(), fdsk=bytes(16))
    assert not service.has_key(_device(secure=True))


def test_the_log_keeps_the_technical_text_of_an_action() -> None:
    logged: list[dict[str, Any]] = []
    operations = cast(Any, object.__new__(OperationsService))
    operations._api = SimpleNamespace(
        log=SimpleNamespace(info=lambda _event, **fields: logged.append(fields)),
        project=SimpleNamespace(devices=[], download_generation=0),
    )
    action = BusAction("memory_read", "Read Memory", start=lambda: None)
    error = e.UnexpectedAnswer("no memory response for address 0x4000")
    assert operations._describe_error(_item(action=action), error) is None
    assert [entry["error"] for entry in logged] == [str(error)]
