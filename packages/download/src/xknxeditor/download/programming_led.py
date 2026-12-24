"""Switch the programming LED of one device, to find it among others of its kind.

The LED shows the programming mode: while it is on, the device also takes an individual address that
is written by broadcast. So who switches it on has to switch it off again."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from xknx.telegram.address import IndividualAddress

from xknxeditor.namespaces.intermediate.resource_name_t import ResourceName

from .commissioning import set_programming_mode
from .errors import (
    ProgrammingModeError,
    ProgrammingModeNotSwitchable,
    VerificationError,
)
from .merge import mask_authorize_levels
from .programmer import FREE_ACCESS_KEY, DeviceProgrammer
from .resources import mask_resources
from .session import apdu_overhead, management_session

if TYPE_CHECKING:
    from collections.abc import Callable

    from xknx import XKNX
    from xknx.telegram.address import IndividualAddressableType

    from xknxeditor.prod import MasterData

    from .data_secure import DeviceSecurity

logger = logging.getLogger(__name__)


async def switch_programming_led(
    xknx: XKNX,
    individual_address: IndividualAddressableType,
    on: bool,
    *,
    security: DeviceSecurity | None = None,
    master: MasterData | None = None,
    access_key: int = FREE_ACCESS_KEY,
    before_write: Callable[[], None] | None = None,
) -> None:
    """Switch the programming mode of the device at ``individual_address`` and read it back.

    ``before_write`` is called right before the device is written: after that the LED may be on also
    when this fails. Raises :class:`ProgrammingModeNotSwitchable`, with nothing written, when the
    device can't be switched over the bus, and :class:`ProgrammingModeError` when it stays as it
    was."""
    address = IndividualAddress(individual_address)
    manager = management_session(xknx, address, security)
    connection = await manager.open()
    try:
        programmer = DeviceProgrammer(connection, apdu_overhead=apdu_overhead(security))
        mask_id = f"MV-{await programmer.read_device_descriptor():04X}"
        resources = mask_resources(master, mask_id)
        prop = memory = None
        if resources is not None:
            prop = resources.property_ref(ResourceName.PROGRAMMING_MODE)
            memory = resources.memory_address(ResourceName.PROGRAMMING_MODE)
        if resources is None or (prop is None and memory is None):
            raise ProgrammingModeNotSwitchable(str(address), mask_id, secured=False)
        try:
            # Whether one octet fits a telegram: asked before anything is written.
            if prop is not None:
                programmer.property_chunk_size(1)
            else:
                _ = programmer.memory_chunk_size
        except VerificationError as exc:
            raise ProgrammingModeNotSwitchable(
                str(address), mask_id, secured=True
            ) from exc
        if security is None and mask_authorize_levels(
            master.raw if master is not None else None, mask_id
        ):
            await programmer.authorize_best(access_key)
        if before_write is not None:
            before_write()
        not_switched = ProgrammingModeError(
            f"The programming LED of {address} did not switch {'on' if on else 'off'}."
        )
        try:
            await set_programming_mode(programmer, resources, on)
            if prop is not None:
                value = await programmer.read_property(*prop)
            else:
                assert memory is not None
                value = await programmer.read_memory(memory, 1)
        except VerificationError as exc:
            raise not_switched from exc
        if not value or bool(value[0] & 1) != on:
            raise not_switched
        logger.debug("Switched the programming LED of %s, on: %s", address, on)
    finally:
        await manager.close()
