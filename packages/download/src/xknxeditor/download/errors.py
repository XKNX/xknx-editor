"""Exceptions raised while downloading data into a KNX device."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

from xknx.exceptions import (
    ManagementConnectionError,
    ManagementConnectionRefused,
    ManagementConnectionTimeout,
)

from .shared_addresses import SHARED_ADDRESSES

if TYPE_CHECKING:
    from collections.abc import Iterable

    from xknx.telegram.address import IndividualAddress


class ManagementAckTimeout(ManagementConnectionTimeout):
    """Transport ACK retries were exhausted and the connection was closed."""


class ConnectionNotTaken(ManagementAckTimeout):
    """No device on the bus took the connection (a negative L_Data.con of its T_Connect), so
    nothing was sent over it."""


class ConnectionEndedUnanswered(ManagementConnectionRefused):
    """The device acknowledged the frame and ended the connection without an answer. One that is
    busy with another connection ends it without the acknowledgement."""


class FrameNotSent(ManagementConnectionError):
    """The interface confirmed no transmission of a frame, so the device did not get it, as far
    as the interface can tell."""


class ConnectionDisturbed(ManagementConnectionError):
    """A frame to the device was not taken as it should: sending it failed on the way, or the
    device refused it or acknowledged another one."""


class DeviceStoppedAnswering(ManagementConnectionError):
    """The device at ``address`` answered before, but does not any more."""

    def __init__(self, message: str, address: IndividualAddress) -> None:
        super().__init__(message)
        self.address = address


class NoAnswerAfterAddressWrite(ManagementConnectionError):
    """``address`` was written, but no device could be reached there afterwards."""

    def __init__(self, address: IndividualAddress) -> None:
        super().__init__(f"No device answered at {address} after the address write.")
        self.address = address


class NoAnswerAfterRestart(ManagementConnectionError):
    """The device got ``address`` and was restarted, but did not come back."""

    def __init__(self, address: IndividualAddress) -> None:
        super().__init__(
            f"The device at {address} did not answer any more after its restart. Nothing of "
            "its application was written."
        )
        self.address = address


class RestartUnconfirmed(ManagementConnectionError):
    """The restart was sent to the device at ``address``, but the connection was disturbed, so
    whether the device restarted is not known."""

    def __init__(self, address: IndividualAddress) -> None:
        super().__init__(
            f"The restart was sent to {address}, but the connection was disturbed: it is not known "
            "whether the device restarted."
        )
        self.address = address


class DownloadError(Exception):
    """Base class for all download errors."""


class RestartNotTaken(DownloadError):
    """The device at ``address`` went on answering on the connection its restart was sent over:
    it did not restart. What was written before may not be in use yet."""

    def __init__(self, address: IndividualAddress) -> None:
        super().__init__(
            f"The device at {address} did not take the restart: it is still running as before."
        )
        self.address = address


# Why an operation that is complete otherwise may still need a restart of the device.
RestartDoubt = RestartUnconfirmed | RestartNotTaken


class LoadStateError(DownloadError):
    """A Load State Machine did not reach the expected state."""


class UnknownLoadState(LoadStateError):
    """The object ``object_index`` reported the number ``state``, which is no load state."""

    def __init__(self, state: int, object_index: int) -> None:
        super().__init__(
            f"object {object_index} reported unknown load state {state:#04x}"
        )
        self.state = state
        self.object_index = object_index


class InterfaceObjectNotFound(LoadStateError):
    """The device has no interface object of the type a load control addresses. A control's
    ``OnError(Cause=ResourceNotFound)`` handler decides about it."""


# A_Restart_Response error codes (KNX 3/5/2 section 3.7.1.2.3.1, Table 5).
_MASTER_RESET_ERRORS = {
    1: "access denied",
    2: "unsupported erase code",
    3: "invalid channel number",
}


class MasterResetRefused(LoadStateError):
    """The device answered a Master Reset with an error code: it was not reset."""

    def __init__(self, erase_code: int, channel_number: int, error_code: int) -> None:
        reason = _MASTER_RESET_ERRORS.get(error_code)
        super().__init__(
            f"device refused master reset (erase code {erase_code}, channel "
            f"{channel_number}): error code {error_code:#04x}"
            + (f" ({reason})" if reason else "")
        )
        self.error_code = error_code


class LoadStateMachineInError(LoadStateError):
    """The device explicitly reported the ERROR state after a load event."""

    def __init__(self, object_index: int, target: str) -> None:
        super().__init__(
            f"object {object_index} entered ERROR state (expected {target})"
        )
        self.object_index = object_index


class SegmentNotAllocated(LoadStateError):
    """An object reports no memory segment: a zero table reference outside the load state
    Loaded."""


class MemoryWriteNotAcknowledged(DownloadError):
    """A classic memory write received no acknowledgement from the device.

    Some firmwares advertise a large APDU yet only accept short memory services;
    a write sized to the advertised APDU then goes unacknowledged. The download
    retries with shorter frames when this is raised.
    """


class MemoryReadNotAnswered(DownloadError):
    """A memory read that needs a long frame received no response.

    The device may answer it, yet the interface or a coupler on the way drops a frame that
    long. The download and its preflight retry with shorter frames when this is raised.
    """


class PartialDownloadError(DownloadError):
    """A download failed after it had begun changing the device's load state.

    The Load Procedure unloads a device's tables before rewriting them, so a
    failure partway through can leave the device without a valid address /
    association / group-object table - it answers memory reads but no longer
    reacts to its group addresses. This wraps the underlying failure to signal
    that the device is likely left non-functional and needs a successful
    re-download; the original error is the exception's cause (``__cause__``),
    an ``asyncio.CancelledError`` when the download was canceled.

    ``unload``: it was an unload, which may have left a part of the application in the device.

    ``tool_key_loaded`` tells whether the device took the new Tool Key before the download
    ended: it is reached with that key from then on. ``tool_key_sent`` is also set when the
    device did not confirm the key: it uses that one or the one before.
    """

    def __init__(
        self,
        message: str,
        *,
        tool_key_loaded: bool = False,
        tool_key_sent: bool = False,
        unload: bool = False,
    ) -> None:
        super().__init__(message)
        self.unload = unload
        self.tool_key_loaded = tool_key_loaded
        self.tool_key_sent = tool_key_sent or tool_key_loaded


class VerificationError(DownloadError):
    """Data read back from the device does not match the data written."""


class UnexpectedAnswer(VerificationError):
    """The device answered a request with something else than what belongs to it, with an error
    or with incomplete data."""


class InsufficientApduLength(VerificationError):
    """A service needs a longer APDU than the connection allows, e.g. a property whose single
    element does not fit a standard frame. Nothing is sent: the operation needs the interface,
    the device and every coupler between them to take long frames."""

    def __init__(self, usable: int, restricted_by: str, required: int) -> None:
        super().__init__(
            f"insufficient APDU length (restricted to {usable} by {restricted_by}, "
            f"required: {required})"
        )
        self.usable = usable
        self.restricted_by = restricted_by
        self.required = required


class CompareMismatch(VerificationError):
    """Valid response data differs from the comparison or verification image.

    Unlike malformed responses, this failure can match a control's
    ``OnError(Cause=CompareMismatch)`` handler.
    """

    error_code = 0xC0042B09

    def __init__(
        self,
        message: str,
        *,
        object_index: int | None = None,
        property_id: int | None = None,
        expected: bytes | None = None,
        read: bytes | None = None,
        mask: bytes | None = None,
        object_label: str | None = None,
        product_text: str | None = None,
    ) -> None:
        super().__init__(message)
        # The manufacturer's text for it, in the language of the product data.
        self.product_text = product_text
        self.object_index = object_index
        self.property_id = property_id
        self.expected = expected
        self.read = read
        self.mask = mask
        # The object as messages show it (e.g. "type 40960 instance 1" for an object addressed
        # by type); None shows the object index.
        self.object_label = object_label

    def with_message(
        self, message: str, product_text: str | None = None
    ) -> CompareMismatch:
        """The same mismatch with another message, which has the manufacturer's text."""
        return CompareMismatch(
            message,
            object_index=self.object_index,
            property_id=self.property_id,
            expected=self.expected,
            read=self.read,
            mask=self.mask,
            object_label=self.object_label,
            product_text=product_text,
        )

    @property
    def expected_text(self) -> str | None:
        """The octets the application expects; those the mask excludes are shown as ``xx``. Only
        their number when they hold a key."""
        if self.expected is None:
            return None
        if hidden := self._key_text(self.expected):
            return hidden
        mask = self.mask or b""
        mask += b"\xff" * max(0, len(self.expected) - len(mask))
        return " ".join(
            "xx" if m == 0 else f"{b:02X}"
            for b, m in zip(self.expected, mask, strict=False)
        )

    @property
    def read_text(self) -> str | None:
        """The octets the device reported, or only their number when they hold a key."""
        if self.read is None:
            return None
        return self._key_text(self.read) or self.read.hex(" ").upper()

    def _key_text(self, data: bytes) -> str | None:
        """What to show instead of ``data`` when it holds a key, else ``None``."""
        # Imported here: the modules that name the key properties import this one.
        from .log_text import data_text

        if self.property_id is None:
            return None
        text = data_text(self.property_id, data)
        return None if text == data.hex() else text

    @property
    def details(self) -> str | None:
        """What the device reported against what the application expects, for a property
        compare; octets the mask excludes are shown as ``xx``."""
        expected, read = self.expected_text, self.read_text
        if self.property_id is None or expected is None or read is None:
            return None
        name = _PROPERTY_NAMES.get(self.property_id) if self.object_index == 0 else None
        if self.property_id == _PID_PROGRAM_VERSION:
            name = "application version"
        obj = self.object_label if self.object_label is not None else self.object_index
        what = name or f"property {self.property_id} of object {obj}"
        return f"The device reports {what} {read}, the application expects {expected}."


def product_message(text: str) -> str:
    """A message of the product data (the manufacturer's text) as an error shows it: marked as the
    product's and quoted, so it stands apart from the editor's own text around it."""
    return f'Product message: "{text.strip().rstrip(".")}".'


_PID_PROGRAM_VERSION = 13
# Device object (index 0) properties a load procedure compares to identify a device.
_PROPERTY_NAMES = {11: "serial number", 12: "manufacturer ID", 78: "hardware type"}


# Error reported for a rejected write to a protected or non-existing resource.
# A device answers such a write with a
# 0-element response; a Load Procedure can map this error to success with an
# LdCtrlMapError bracket.
RESOURCE_WRITE_PROTECTED_ERROR = 3221498632
RESOURCE_READ_PROTECTED_ERROR = 0xC0042B07


class PropertyAccessRejected(VerificationError):
    """A property access was rejected by the device (0 elements returned).

    A device answers a property access to a protected or non-existing resource
    (e.g. an absent interface object) with a 0-element response. A Load Procedure
    can bracket such an access with ``LdCtrlMapError`` to tolerate it, so this is a
    distinct, catchable subtype rather than a bare verification failure. The
    ``error_code`` is the value the rejection maps to, matched against a procedure's
    armed error mappings.
    """

    def __init__(
        self,
        message: str,
        *,
        error_code: int = RESOURCE_WRITE_PROTECTED_ERROR,
        product_text: str | None = None,
    ) -> None:
        """Record the error value the rejection corresponds to, and the manufacturer's text for
        it (``product_text``)."""
        super().__init__(message)
        self.product_text = product_text
        self.error_code = error_code


class PropertyAddressVoid(PropertyAccessRejected):
    """An extended property write addressed a missing object, property or element."""


class PropertyDataTypeConflict(PropertyAccessRejected):
    """The device rejected a property write with E_DATA_TYPE_CONFLICT: the data does not suit
    the property, e.g. a new length for an array whose length cannot be set."""


class UnsupportedProcedureError(DownloadError):
    """The Load Procedure contains a step that is not supported."""


class MasterDataRequired(UnsupportedProcedureError):
    """The procedure comes from the KNX master data, which the caller did not give."""


class ImageError(DownloadError):
    """The download image could not be assembled from the application data."""


class TooManyEntries(ImageError):
    """The project has more group addresses, links or keys for the device than it holds."""


class ToolKeyNotTaken(DownloadError):
    """The device did not take its new Tool Key: it still uses the one before."""


class ProgrammingModeError(DownloadError):
    """No device, or more than one, is in programming mode for an address download."""


class NoDeviceInProgrammingMode(ProgrammingModeError):
    """No device is in programming mode."""

    def __init__(self, message: str = "No device is in programming mode.") -> None:
        super().__init__(message)


class SeveralDevicesInProgrammingMode(ProgrammingModeError):
    """More than one device is in programming mode. ``addresses`` are those they answered with,
    in ascending order, one for each answer: devices that share an address are in it as often as
    they answered. Others may be in programming mode as well."""

    def __init__(self, addresses: Iterable[IndividualAddress]) -> None:
        self.addresses = tuple(sorted(addresses, key=lambda address: address.raw))
        devices = ", ".join(
            _answered(address, count)
            for address, count in Counter(self.addresses).items()
        )
        super().__init__(f"More than one device is in programming mode: {devices}.")


def _answered(address: IndividualAddress, count: int) -> str:
    if address in SHARED_ADDRESSES:
        return f"{'several new devices' if count > 1 else 'a new device'} ({address})"
    return f"several devices with the address {address}" if count > 1 else str(address)


class NoDeviceToAddress(NoDeviceInProgrammingMode, ManagementConnectionError):
    """:class:`NoDeviceInProgrammingMode` while a new device gets its address: callers know
    this one as a failed connection, as xknx reports it."""


class SeveralDevicesToAddress(
    SeveralDevicesInProgrammingMode, ManagementConnectionError
):
    """:class:`SeveralDevicesInProgrammingMode`, as :class:`NoDeviceToAddress`."""


class OtherDeviceInProgrammingMode(ProgrammingModeError):
    """The device in programming mode has the address ``found``, not ``expected``."""

    def __init__(self, found: IndividualAddress, expected: IndividualAddress) -> None:
        super().__init__(
            f"Device {found} is in programming mode instead of {expected}."
        )
        self.found = found
        self.expected = expected


class ProgrammingModeStillOn(ProgrammingModeError):
    """The device at ``address`` is, or may be, still in programming mode after an unload. What
    ended the unload, if anything, is the exception's cause (``__cause__``)."""

    def __init__(self, message: str, address: IndividualAddress) -> None:
        super().__init__(message)
        self.address = address


class ProgrammingModeNotSwitchable(ProgrammingModeError):
    """The programming mode of this device can't be switched over the bus: the editor does not know
    how for its type (``mask_id``). Nothing was written."""

    def __init__(self, address: str, mask_id: str) -> None:
        super().__init__(
            f"The programming LED of {address} can't be switched over the bus: the editor does not "
            f"know how for its type ({mask_id}). Press the programming button on the device instead."
        )
        self.address = address
        self.mask_id = mask_id


class AddressInUseError(DownloadError):
    """The individual address to download is already used by another device."""


class AddressTaken(AddressInUseError):
    """A device answers at ``address``, which another one should get."""

    def __init__(self, address: IndividualAddress) -> None:
        super().__init__(
            f"The individual address {address} is already in use by another device."
        )
        self.address = address


class DeviceBusyError(AddressInUseError):
    """The device at the address refused the connection: something else is connected to it."""

    def __init__(self, address: IndividualAddress) -> None:
        super().__init__(
            f"The device at {address} refused the connection. It may be busy with another "
            "connection, e.g. of another program. Try again in a moment."
        )
        self.address = address


class AddressUsedByOtherDevice(AddressInUseError):
    """A device answers at the address, but it can't be downloaded (``reason``)."""

    def __init__(self, address: IndividualAddress, reason: str) -> None:
        super().__init__(
            f"A device already uses the address {address}, but it can't be programmed: "
            f"{reason}"
        )
        self.address = address
        self.reason = reason


class AddressNotAnswering(AddressInUseError):
    """A device acknowledged at the address to download, but did not answer in time: the address
    is not free."""

    def __init__(self, address: IndividualAddress) -> None:
        super().__init__(
            f"A device at {address} acknowledges, but does not answer, so the address is not "
            "free. Check which device it is and restart it, or use another address. Then try "
            "again."
        )
        self.address = address


class ProgrammingModeLeftOn(ProgrammingModeError):
    """An address download ended early, and the device it had to switch to programming mode may
    still be in it: it could not be switched off again. What ended it is the exception's cause (``__cause__``), an
    ``asyncio.CancelledError`` when it was canceled."""

    def __init__(self, reason: str, *addresses: IndividualAddress) -> None:
        where = " or ".join(map(str, addresses))
        super().__init__(
            f"{reason.rstrip('.')}. The device at {where} may still be in programming mode, as "
            "it could not be switched off again. Check its programming LED and press its "
            "programming button if the LED is on, or it may take the next address that is "
            "downloaded."
        )
        self.addresses = addresses


class SerialNumberNotFoundError(DownloadError):
    """No device answers to the serial number an address download is addressed to
    (``serial_number``, None when there is none to look for)."""

    def __init__(self, message: str, serial_number: bytes | None = None) -> None:
        super().__init__(message)
        self.serial_number = serial_number


class SerialNumberNotReadable(SerialNumberNotFoundError):
    """The device at ``address`` gets its new address by its serial number, which it did not
    tell."""

    def __init__(self, message: str, address: IndividualAddress) -> None:
        super().__init__(message)
        self.address = address


class AddressNotTaken(SerialNumberNotFoundError, ManagementConnectionError):
    """The device with ``serial_number`` did not confirm the ``address`` written to it."""

    def __init__(
        self, message: str, serial_number: bytes, address: IndividualAddress
    ) -> None:
        super().__init__(message, serial_number)
        self.address = address


class SerialNumberMismatchError(DownloadError):
    """The device in programming mode is not the secured device with the serial number of its
    device certificate, or the one at the address not the project's."""


class SerialNumberDiffers(SerialNumberMismatchError):
    """The device has the serial number ``found``, the project ``stored`` for it."""

    def __init__(self, message: str, found: bytes, stored: bytes) -> None:
        super().__init__(message)
        self.found = found
        self.stored = stored


class OtherManufacturer(DownloadError):
    """The device at ``address`` is from the manufacturer ``found``, the application from
    ``expected``; with their names."""

    def __init__(
        self,
        address: IndividualAddress,
        found: int,
        expected: int,
        found_name: str,
        expected_name: str,
    ) -> None:
        super().__init__(
            f"The device at {address} is from the manufacturer {found_name} ({found:04X}), "
            f"the application from {expected_name} ({expected:04X}). The application was not "
            "downloaded."
        )
        self.address = address
        self.found = found
        self.expected = expected
        self.found_name = found_name
        self.expected_name = expected_name


class SerialNumberNotCompared(SerialNumberMismatchError):
    """The device in programming mode did not tell its serial number, which has to be
    ``stored``, the one of the device certificate."""

    def __init__(self, message: str, stored: bytes) -> None:
        super().__init__(message)
        self.stored = stored


class SerialNumberDeclined(SerialNumberMismatchError):
    """The user did not take over the serial number of the device found: the download is
    canceled."""


class SerialNumberTakenOver(DownloadError):
    """The user took over the serial number of the device found: the download starts again with
    it (and its device certificate).

    ``has_address``: the device answered at the address of the project's device; ``key`` is the
    one it did so with over a secured connection."""

    def __init__(
        self,
        serial_number: bytes,
        *,
        has_address: bool = False,
        key: bytes | None = None,
    ) -> None:
        super().__init__(
            f"The serial number {serial_number.hex().upper()} of the device was taken over."
        )
        self.serial_number = serial_number
        self.has_address = has_address
        self.key = key


class InterfaceNotConfirming(DownloadError):
    """The interface did not confirm a frame to the device in time (no L_Data.con), so whether
    the device is there is unknown. A slow connection needs a longer confirmation timeout."""
