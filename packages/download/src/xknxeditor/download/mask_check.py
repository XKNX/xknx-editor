"""Whether a device is of the type an application is for, by its mask version.

A device tells its mask version as device descriptor type 0, whatever is loaded in it. A
download reads it before it writes anything, so an application does not get into another
device that answers at the address (a replaced device, or one address given twice).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from xknx.exceptions import ManagementConnectionTimeout

from .errors import DownloadError, ManagementAckTimeout, VerificationError

if TYPE_CHECKING:
    from xknxeditor.prod import Application, MasterData

    from .programmer import DeviceProgrammer

logger = logging.getLogger(__name__)

# What a device that only takes secured management answers in the clear: it tells no mask.
_NO_MASK = 0xFFFF
# The mask of products that are no bus device ("Dummy"): it says nothing about a device.
_DUMMY_MASK = "MV-0001"

# The older masks whose applications a device takes as well (DownwardCompatibleMasks of the
# KNX master data), for a download without master data or with one that does not list them yet.
COMPATIBLE_MASKS: dict[str, tuple[str, ...]] = {
    "MV-0011": ("MV-0010",),
    "MV-0012": ("MV-0010", "MV-0011"),
    "MV-0013": ("MV-0010", "MV-0011", "MV-0012", "MV-1012", "MV-1013"),
    "MV-0020": ("MV-0010", "MV-0011", "MV-0012"),
    "MV-0021": ("MV-0010", "MV-0011", "MV-0012", "MV-0020"),
    "MV-0701": ("MV-0700",),
    "MV-0910": ("MV-0900",),
    "MV-0911": ("MV-0900", "MV-0910"),
    "MV-0912": ("MV-0911", "MV-0910"),
    "MV-091A": ("MV-0910", "MV-0911", "MV-0912"),
    "MV-1011": ("MV-0010", "MV-0011"),
    "MV-1012": ("MV-0010", "MV-0011", "MV-0012", "MV-1011"),
    "MV-1013": ("MV-0010", "MV-0011", "MV-0012", "MV-1011", "MV-1012"),
}


class IncompatibleMaskVersion(DownloadError):
    """The device's mask version does not fit the application."""

    def __init__(self, found: str, expected: str) -> None:
        super().__init__(f"Incompatible mask version: {found} instead of {expected}")
        self.found = found
        self.expected = expected


class DeviceMaskCheck:
    """Compares the mask version of the device with the one ``application`` is for.

    One check goes through a whole download: ``descriptor`` keeps what the device at the
    address answered, so it is asked only once.
    """

    def __init__(
        self, application: Application, master: MasterData | None = None
    ) -> None:
        self._program = application.program
        self._raw = master.raw if master is not None else None
        self.descriptor: int | None = None
        self._unreadable = False

    @property
    def expected(self) -> str:
        """The mask version id the application names, e.g. "MV-07B0"."""
        return self._program.mask_version

    @property
    def any_device(self) -> bool:
        """Whether the application does not depend on the mask version of the device."""
        return self._program.linkable or self.expected == _DUMMY_MASK

    def fits(self, descriptor: int) -> bool:
        """Whether a device with this device descriptor takes the application: it has the
        application's mask version, or one the master data declares compatible with it."""
        mask = f"MV-{descriptor:04X}"
        # A System 300 application names its mask with the configuration
        # (MV-0300-01000001000000000000); the device descriptor is the mask alone (0300).
        return (
            self.expected.startswith(mask)
            or self.any_device
            or self.expected in COMPATIBLE_MASKS.get(mask, ())
            or self.expected in self._declared_compatible(mask)
        )

    def _declared_compatible(self, mask: str) -> set[str]:
        """The compatible masks of ``mask`` in the download's own master data."""
        versions = self._raw.mask_versions if self._raw is not None else None
        return {
            compatible.ref_id
            for version in (versions.mask_version if versions is not None else ())
            if version.id == mask and version.downward_compatible_masks is not None
            for compatible in version.downward_compatible_masks.downward_compatible_mask
        }

    def refuses(self, descriptor: int) -> bool:
        """Whether a device that answers this descriptor is of another type; not one that
        does not tell its mask."""
        return descriptor != _NO_MASK and not self.fits(descriptor)

    def error(self, descriptor: int) -> IncompatibleMaskVersion:
        """The error for a device with another ``descriptor``."""
        return IncompatibleMaskVersion(f"MV-{descriptor:04X}", self.expected)

    def check(self, descriptor: int) -> None:
        """Take the descriptor of the device to download into. Raises
        :class:`IncompatibleMaskVersion` when it is of another type."""
        self.descriptor = descriptor
        if self.refuses(descriptor):
            raise self.error(descriptor)

    async def read(self, programmer: DeviceProgrammer) -> None:
        """Read and check the device's descriptor, unless it was read already.

        A device that takes the request but does not answer it is downloaded unchecked. A
        failure of the connection itself is raised, as any other first request would.
        """
        if self.descriptor is not None or self._unreadable:
            return
        try:
            descriptor = await programmer.read_device_descriptor()
        except ManagementAckTimeout:
            raise
        except (ManagementConnectionTimeout, VerificationError) as exc:
            logger.warning("download: the device does not tell its mask: %s", exc)
            self._unreadable = True
            return
        self.check(descriptor)
