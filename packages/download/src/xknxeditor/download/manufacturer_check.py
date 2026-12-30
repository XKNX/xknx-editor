"""Whether the device at an address is from the manufacturer of the application.

Devices of all manufacturers have the same masks, so the mask version alone lets a download into
a device of another manufacturer that answers at the address. ETS compares the manufacturer the
device names (PID_MANUFACTURER_ID of the device object) before it writes anything.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Final

from xknx.exceptions import ManagementConnectionError
from xknx.profile.const import ResourceGenericPropertyId

from xknxeditor.namespaces.intermediate.ld_ctrl_compare_prop_t import LdCtrlCompareProp

from .errors import (
    DownloadError,
    OtherManufacturer,
    PropertyAccessRejected,
    UnexpectedAnswer,
)
from .merge import device_mask_version, iter_load_controls
from .partial import PATCHED_MANUFACTURER, program_manufacturer

if TYPE_CHECKING:
    from xknx.telegram.address import IndividualAddress

    from xknxeditor.prod import Application, MasterData

    from .mask_check import DeviceMaskCheck
    from .programmer import DeviceProgrammer

logger = logging.getLogger(__name__)

_PID_MANUFACTURER_ID: Final = ResourceGenericPropertyId.PID_MANUFACTURER_ID

# How often it is asked for, each time over a new connection: a single answer that is lost must
# not let another device through.
MANUFACTURER_READS: Final = 2
# ETS does not read it from a device with this mask.
_UNREAD_MASK = "MV-0701"
# What a device answers that has none stored.
_NO_MANUFACTURER = frozenset({0x0000, 0xFFFF})
# The manufacturer an id starts with, and the one that made it for that one.
_OWN = re.compile(r"M-([0-9A-F]{4})(?:_|$)", re.IGNORECASE)
_ORIGINAL = re.compile(r"-O([0-9A-F]{4})(?:_|$)", re.IGNORECASE)


def _manufacturers_of(element_id: str | None) -> set[int]:
    """The manufacturers in the id of an application program or a product, e.g. 0004 and 000A
    in ``M-0004_A-1152-12-F55A-O000A``."""
    text = element_id or ""
    own = _OWN.match(text)
    found = {own.group(1)} if own is not None else set[str]()
    found.update(_ORIGINAL.findall(text))
    return {int(number, 16) for number in found}


def _compared_manufacturers(application: Application) -> set[int]:
    """The manufacturers the load procedures of ``application`` expect the device to name."""
    procedures = application.load_procedures
    return {
        int.from_bytes(control.inline_data, "big")
        for procedure in (procedures.load_procedure if procedures is not None else ())
        for control in iter_load_controls(procedure.choice)
        if isinstance(control, LdCtrlCompareProp)
        and (
            control.obj_idx == 0 or (control.obj_idx is None and control.obj_type == 0)
        )
        and control.prop_id == _PID_MANUFACTURER_ID
        and len(control.inline_data) == 2
    }


def accepted_manufacturers(
    application: Application,
    application2: Application | None = None,
    product_id: str | None = None,
) -> frozenset[int]:
    """The manufacturers a device that fits ``application`` may name.

    Which one it is where several have to do with a product is not known, so all of them count:
    the application's, the one that made it for that one (``OriginalManufacturer``, the
    ``-Oxxxx`` of its id), both of the second application program and of the product
    (``product_id``), the one the application has written into its program id, and those the
    procedure compares the device with itself, as that of a line coupler does."""
    accepted = _manufacturers_of(product_id)
    for each in (application, application2):
        if each is None:
            continue
        program = each.program
        accepted.add(program_manufacturer(each))
        accepted |= _manufacturers_of(program.id)
        accepted |= _manufacturers_of(program.original_manufacturer)
        accepted |= _compared_manufacturers(each)
        options = program.static.options
        if options is not None and options.legacy_patch_manufacturer_id_in_task_segment:
            accepted.add(PATCHED_MANUFACTURER)
    return frozenset(accepted)


def _turned_off(application: Application | None) -> bool:
    """Whether the product data say not to compare the manufacturer for ``application``."""
    options = application.program.static.options if application is not None else None
    return options is not None and options.legacy_do_not_check_manufacturer_id


class ManufacturerCheck:
    """Compares the manufacturer the device at ``address`` names with those of ``application``
    (see :func:`accepted_manufacturers`), once for a whole download. It reads nothing from a
    device with mask 0701, without ``property_services`` (a BCU 1 has no properties to read
    it from), or when one of the application programs has ``LegacyDoNotCheckManufacturerId``."""

    def __init__(
        self,
        address: IndividualAddress,
        application: Application,
        *,
        mask_check: DeviceMaskCheck,
        master: MasterData | None = None,
        application2: Application | None = None,
        product_id: str | None = None,
        property_services: bool = True,
    ) -> None:
        self._address = address
        self._application = application
        self._accepted = accepted_manufacturers(application, application2, product_id)
        self._mask_check = mask_check
        self._master = master
        self._reads_left = (
            MANUFACTURER_READS
            if property_services
            and device_mask_version(application) != _UNREAD_MASK
            and not _turned_off(application)
            and not _turned_off(application2)
            else 0
        )

    @property
    def pending(self) -> bool:
        """Whether the manufacturer is still to be read."""
        return self._reads_left > 0 and (
            self._mask_check.descriptor is None
            or f"MV-{self._mask_check.descriptor:04X}" != _UNREAD_MASK
        )

    async def compare(self, programmer: DeviceProgrammer) -> bool:
        """Read the manufacturer over an open connection, unless that was done before. Raises
        :class:`~.errors.OtherManufacturer` for a device of another one; one that has none
        stored, or answers with an error, is downloaded into. ``False`` when it did not answer:
        this connection may have ended, so the caller opens a new one and calls this again. It
        asks once more there; without an answer to that either, the download goes on without it,
        over another new connection."""
        if not self.pending:
            return True
        self._reads_left -= 1
        try:
            data = await programmer.read_property(0, _PID_MANUFACTURER_ID)
        except (UnexpectedAnswer, PropertyAccessRejected) as exc:
            logger.info("manufacturer of %s not told: %s", self._address, exc)
            data = b""
        except (ManagementConnectionError, DownloadError) as exc:
            logger.info("manufacturer of %s not readable: %s", self._address, exc)
            return False
        self._reads_left = 0
        found = int.from_bytes(data, "big")
        if (
            len(data) == 2
            and found not in _NO_MANUFACTURER
            and found not in self._accepted
        ):
            raise self._error(found)
        return True

    def _error(self, found: int) -> OtherManufacturer:
        expected = program_manufacturer(self._application)
        return OtherManufacturer(
            self._address, found, expected, self._name(found), self._name(expected)
        )

    def _name(self, manufacturer: int) -> str:
        """The name of ``manufacturer`` in the master data, its id for one they do not have."""
        manufacturer_id = f"M-{manufacturer:04X}"
        names = self._master.manufacturers if self._master is not None else {}
        return names.get(manufacturer_id, manufacturer_id)
