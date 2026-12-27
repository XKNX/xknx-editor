"""What the errors of an address assignment, a download or an unload tell the user, in the user's
language: what happened and what to do. The values come from the fields of the error; its own
English text, with the technical details, goes to the log."""

from __future__ import annotations

import asyncio

from xknx.exceptions import (
    CommunicationError,
    ManagementConnectionError,
    ManagementConnectionRefused,
    ManagementConnectionTimeout,
)

from xknxeditor.app.device_info import serial_text
from xknxeditor.app.plugins.connection.lost_connection import connection_lost
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.download.communication_path import (
    CommunicationPathError,
    SecureSystemBroadcastBlocked,
)
from xknxeditor.download.data_secure import (
    BackboneKeyNotWritten,
    KeyRequired,
    KeysNotAccepted,
)
from xknxeditor.download.errors import (
    AddressNotAnswering,
    AddressNotTaken,
    AddressTaken,
    AddressUsedByOtherDevice,
    CompareMismatch,
    ConnectionDisturbed,
    DeviceBusyError,
    DeviceStoppedAnswering,
    FrameNotSent,
    InsufficientApduLength,
    LoadStateError,
    MasterDataRequired,
    MasterResetRefused,
    MemoryReadNotAnswered,
    MemoryWriteNotAcknowledged,
    NoAnswerAfterAddressWrite,
    NoAnswerAfterRestart,
    NoDeviceInProgrammingMode,
    OtherDeviceInProgrammingMode,
    PartialDownloadError,
    ProgrammingModeLeftOn,
    ProgrammingModeStillOn,
    PropertyAccessRejected,
    RestartNotTaken,
    RestartUnconfirmed,
    SerialNumberDiffers,
    SerialNumberNotCompared,
    SerialNumberNotFoundError,
    SerialNumberNotReadable,
    SeveralDevicesInProgrammingMode,
    ToolKeyNotTaken,
    TooManyEntries,
    UnexpectedAnswer,
)
from xknxeditor.download.partial import DifferentProgramLoaded, IncompatibleMaskVersion
from xknxeditor.download.programmer import ApduRestriction
from xknxeditor.download.timeouts import confirmation_timed_out


def download_error_text(error: BaseException) -> str | None:
    """The text of ``error``; None for one the editor does not explain, which is shown with its
    own text."""
    # What an operation left behind comes first, whatever ended it.
    if isinstance(error, PartialDownloadError) and error.__cause__ is not None:
        text = S.PARTIAL_UNLOAD_FAILED if error.unload else S.PARTIAL_DOWNLOAD_FAILED
        return text.format(cause=_cause(error.__cause__))
    if isinstance(error, ProgrammingModeLeftOn | ProgrammingModeStillOn):
        return _left_in_programming_mode(error)
    # Before what kept it from being known: the restart is on its way all the same.
    if isinstance(error, RestartUnconfirmed):
        return S.RESTART_NOT_KNOWN
    # Whatever it kept from working: not the device is to blame.
    if connection_lost(error):
        return S.CONNECTION_LOST
    if isinstance(error, ManagementConnectionTimeout):
        return S.DEVICE_NOT_RESPONDING
    if confirmation_timed_out(error):
        return S.INTERFACE_NOT_CONFIRMING
    return (
        _address_error_text(error)
        or _device_error_text(error)
        or _connection_error_text(error)
    )


def _cause(cause: BaseException) -> str:
    return download_error_text(cause) or str(cause)


def _with_cause(text: str, error: BaseException) -> str:
    """``text``, and what the cause of ``error`` tells, when it has a text."""
    cause = error.__cause__
    more = download_error_text(cause) if cause is not None else None
    return f"{text} {more}" if more else text


def _left_in_programming_mode(
    error: ProgrammingModeLeftOn | ProgrammingModeStillOn,
) -> str:
    addresses = (
        error.addresses
        if isinstance(error, ProgrammingModeLeftOn)
        else (error.address,)
    )
    text = S.PROGRAMMING_MODE_LEFT_ON.format(address=" / ".join(map(str, addresses)))
    cause = error.__cause__
    if cause is None or isinstance(cause, asyncio.CancelledError):
        return text
    return f"{_cause(cause)} {text}"


def _address_error_text(error: BaseException) -> str | None:
    """An error about which device gets the address, or about the address."""
    if isinstance(error, NoDeviceInProgrammingMode):
        return S.NO_DEVICE_IN_PROGRAMMING_MODE
    if isinstance(error, SeveralDevicesInProgrammingMode):
        return S.SEVERAL_IN_PROGRAMMING_MODE
    if isinstance(error, OtherDeviceInProgrammingMode):
        return S.OTHER_IN_PROGRAMMING_MODE.format(
            found=error.found, expected=error.expected
        )
    if isinstance(error, AddressNotTaken) and error.serial_number is not None:
        return S.ADDRESS_NOT_TAKEN.format(
            serial=serial_text(error.serial_number), address=error.address
        )
    if isinstance(error, SerialNumberNotReadable):
        return _with_cause(
            S.SERIAL_NUMBER_NOT_READABLE.format(address=error.address), error
        )
    if isinstance(error, SerialNumberNotFoundError) and error.serial_number is not None:
        return S.SERIAL_NUMBER_NOT_FOUND.format(serial=serial_text(error.serial_number))
    if isinstance(error, SerialNumberDiffers):
        return S.SERIAL_NUMBER_DIFFERS.format(
            found=serial_text(error.found), stored=serial_text(error.stored)
        )
    if isinstance(error, SerialNumberNotCompared):
        return S.SERIAL_NUMBER_NOT_COMPARED.format(stored=serial_text(error.stored))
    if isinstance(error, DeviceBusyError):
        return S.DEVICE_BUSY.format(address=error.address)
    if isinstance(error, AddressNotAnswering):
        return S.ADDRESS_NOT_ANSWERING.format(address=error.address)
    if isinstance(error, AddressUsedByOtherDevice):
        return _with_cause(
            S.ADDRESS_USED_BY_OTHER_DEVICE.format(address=error.address), error
        )
    if isinstance(error, AddressTaken):
        return S.ADDRESS_TAKEN.format(address=error.address)
    if isinstance(error, NoAnswerAfterAddressWrite):
        text = S.ADDRESS_NOT_CONFIRMED.format(address=error.address)
        # That it did not respond is said already.
        if isinstance(error.__cause__, ManagementConnectionTimeout):
            return text
        return _with_cause(text, error)
    if isinstance(error, NoAnswerAfterRestart):
        return S.NO_ANSWER_AFTER_RESTART.format(address=error.address)
    return None


def _device_error_text(error: BaseException) -> str | None:
    """An error of the device, its application or its keys."""
    if isinstance(error, DifferentProgramLoaded):
        return S.DIFFERENT_PROGRAM_LOADED
    if isinstance(error, MasterDataRequired):
        return S.MASTER_DATA_REQUIRED
    if isinstance(error, IncompatibleMaskVersion):
        return S.INCOMPATIBLE_MASK_VERSION.format(
            found=error.found, expected=error.expected
        )
    if isinstance(error, MasterResetRefused):
        match error.error_code:
            case 1:
                return S.RESET_REFUSED_ACCESS
            case 2:
                return S.RESET_REFUSED_TYPE
            case code:
                return S.RESET_REFUSED.format(code=code)
    if isinstance(error, RestartNotTaken):
        return S.RESTART_NOT_TAKEN.format(address=error.address)
    if isinstance(error, KeysNotAccepted):
        return S.KEYS_NOT_ACCEPTED
    if isinstance(error, KeyRequired):
        return S.KEY_REQUIRED
    if isinstance(error, BackboneKeyNotWritten):
        return S.BACKBONE_KEY_NOT_WRITTEN
    if isinstance(error, ToolKeyNotTaken):
        return S.TOOL_KEY_NOT_TAKEN
    if isinstance(error, TooManyEntries):
        return S.TOO_MANY_ENTRIES
    if isinstance(error, InsufficientApduLength):
        text = (
            S.DEVICE_TELEGRAMS_TOO_SHORT
            if error.restricted_by == ApduRestriction.DEVICE
            else S.CONNECTION_TELEGRAMS_TOO_SHORT
        )
        return text.format(usable=error.usable, required=error.required)
    if isinstance(error, CompareMismatch):
        return _mismatch_text(error)
    if isinstance(error, PropertyAccessRejected):
        return _product_text(error.product_text) or S.ACCESS_REFUSED
    if isinstance(error, MemoryReadNotAnswered | MemoryWriteNotAcknowledged):
        return S.MEMORY_NOT_ANSWERED
    if isinstance(error, UnexpectedAnswer):
        return S.UNEXPECTED_ANSWER
    if isinstance(error, LoadStateError):
        return S.LOAD_STEP_FAILED
    return None


def _product_text(text: str | None) -> str | None:
    """The manufacturer's text, marked as such."""
    if not text or not text.strip():
        return None
    return S.PRODUCT_MESSAGE.format(text=text.strip().rstrip("."))


def _mismatch_text(error: CompareMismatch) -> str:
    product = _product_text(error.product_text)
    if (
        error.property_id is None
        or (read := error.read_text) is None
        or (expected := error.expected_text) is None
    ):
        return product or S.CONTENT_DIFFERS
    text = S.VALUE_DIFFERS.format(
        read=read,
        expected=expected,
        object=error.object_label
        if error.object_label is not None
        else error.object_index,
        property=error.property_id,
    )
    return f"{product} {text}" if product else text


def _connection_error_text(error: BaseException) -> str | None:
    """An error of the connection to the device, or of the interface."""
    if isinstance(error, SecureSystemBroadcastBlocked):
        return S.SECURE_SYSTEM_BROADCAST_BLOCKED.format(coupler=error.coupler)
    if isinstance(error, CommunicationPathError):
        return _with_cause(
            S.COMMUNICATION_PATH_NOT_OPENED.format(coupler=error.coupler), error
        )
    if isinstance(error, DeviceStoppedAnswering):
        return S.DEVICE_STOPPED_ANSWERING.format(address=error.address)
    if isinstance(error, ConnectionDisturbed):
        return S.CONNECTION_DISTURBED
    if isinstance(error, ManagementConnectionRefused):
        return S.CONNECTION_ENDED
    if isinstance(error, FrameNotSent | CommunicationError):
        return S.TELEGRAM_NOT_SENT
    # xknx's error for a telegram it could not send: only its cause tells what went wrong.
    if type(error) is ManagementConnectionError and error.__cause__ is not None:
        return download_error_text(error.__cause__)
    return None
