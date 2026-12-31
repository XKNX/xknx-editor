"""The couplers between the interface and a device, and the APDU length they pass.

A coupler forwards a frame only up to its own maximum APDU length, so a download over a
coupler that passes less than the interface and the device take loses its long frames
(issue #245: a line coupler that passes APDU 55). The route follows the KNX topology of
the individual addresses: a line ``a.l`` hangs on its line coupler ``a.l.0``, an area
``a`` on its area coupler ``a.0.0`` on the backbone.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Awaitable, Callable, Hashable, Iterable
from dataclasses import dataclass
from threading import Lock

from xknx.exceptions import XKNXException
from xknx.profile.const import (
    ResourceGenericPropertyId,
    ResourceObjectType,
    ResourceRouterPropertyId,
)
from xknx.telegram import IndividualAddress

from xknxeditor.namespaces.intermediate.resource_addr_space_t import ResourceAddrSpace
from xknxeditor.namespaces.intermediate.resource_location_t import ResourceLocation
from xknxeditor.namespaces.intermediate.resource_name_t import ResourceName

from .data_secure import KeysNotAccepted
from .errors import (
    ConnectionDisturbed,
    ConnectionNotTaken,
    DownloadError,
    FrameNotSent,
    LoadStateError,
    ManagementAckTimeout,
    PropertyAccessRejected,
)
from .programmer import (
    DEFAULT_MAX_APDU_LENGTH,
    MAX_NEGOTIATED_APDU_LENGTH,
    PID_MAX_APDU_LENGTH,
    ConnectionManager,
    DeviceProgrammer,
)
from .resources import mask_resources

logger = logging.getLogger(__name__)

# Couplers of these masks have no interface objects to report the APDU length they pass:
# they pass standard frames (MV-0900, MV-0910, MV-0911: TP couplers; MV-1900: a powerline
# coupler).
_STANDARD_FRAME_COUPLER_MASKS = frozenset({0x0900, 0x0910, 0x0911, 0x1900})
# Where a coupler reports the APDU length it passes when its mask does not say: in the
# first router object.
_DEFAULT_ROUTING_LOCATION = ResourceLocation(
    address_space=ResourceAddrSpace.PROPERTY,
    interface_object_ref=ResourceObjectType.OBJECT_ROUTER.value,
    property_id=ResourceRouterPropertyId.PID_MAX_APDU_LENGTH_ROUTER.value,
)
# A line coupler of this mask and manufacturer that reports 255 passes 56 octets.
_LINE_COUPLER_MASK = 0x0912
_LINE_COUPLER_MANUFACTURER = 0x0002
_LINE_COUPLER_REPORTED = 255
_LINE_COUPLER_ROUTING_APDU_LENGTH = 56


def _couplers_up(
    address: IndividualAddress, shared_area: bool
) -> list[IndividualAddress]:
    """The couplers from ``address``'s line up to the backbone, or to its area's main line
    when the other end of the route is in the same area."""
    area, line = address.area, address.main
    couplers: list[IndividualAddress] = []
    if line:
        couplers.append(IndividualAddress(f"{area}.{line}.0"))
    if area and not shared_area:
        couplers.append(IndividualAddress(f"{area}.0.0"))
    return couplers


def route_couplers(
    interface: IndividualAddress, device: IndividualAddress
) -> list[IndividualAddress]:
    """The couplers a frame from ``interface`` to ``device`` passes, in that order.

    A coupler at either end is reached on its own side and is not part of the route.
    """
    return [coupler for coupler, _downwards in route_steps(interface, device)]


def route_steps(
    interface: IndividualAddress, device: IndividualAddress
) -> list[tuple[IndividualAddress, bool]]:
    """The couplers of :func:`route_couplers`, each with whether the frame passes it
    downwards, from its primary side (the backbone's) to its secondary one."""
    if (interface.area, interface.main) == (device.area, device.main):
        return []
    shared_area = interface.area == device.area
    route = [
        *((coupler, False) for coupler in _couplers_up(interface, shared_area)),
        *((coupler, True) for coupler in reversed(_couplers_up(device, shared_area))),
    ]
    return [step for step in route if step[0] not in (interface, device)]


# How a secured session fails to open although the coupler may be there: it has none of the keys, or
# the question, which needs a long frame, did not reach it.
_SECURED_QUESTION_FAILED = (
    KeysNotAccepted,
    ManagementAckTimeout,
    FrameNotSent,
    ConnectionDisturbed,
)


@dataclass(frozen=True, slots=True)
class CouplerAnswer:
    """What came back when a coupler was asked which APDU length it passes."""

    # The length it told, ``None`` when it did not tell one.
    length: int | None
    # Whether it is there: it answered its device descriptor.
    reached: bool


_NOBODY = CouplerAnswer(None, reached=False)


async def route_max_apdu_length(
    couplers: Iterable[IndividualAddress],
    connect: Callable[[IndividualAddress], ConnectionManager],
    connect_plain: Callable[[IndividualAddress], ConnectionManager | None] = lambda _: (
        None
    ),
    *,
    kept: KeptAnswers | None = None,
    keys: Callable[[IndividualAddress], Hashable] = lambda _: None,
) -> int | None:
    """The largest APDU all ``couplers`` pass: the smallest of what each of them passes (see
    :func:`read_max_routing_apdu_length`).

    ``connect`` gives the connection manager for a coupler, secured where its key is known. For
    such a coupler ``connect_plain`` gives one in the clear (``None`` for the others), used when
    it does not take the secured question: it was replaced, or passes standard frames only. A
    coupler that cannot be reached (no connection, no device descriptor) does not limit the route
    (``None`` when none does): the memory-service fallback of the download still finds the size
    such a line takes. One that answers but fails to tell what it passes passes 15 octets. Once
    the route is down to 15, the couplers after it are not asked. A coupler whose answer is
    ``kept`` is not asked again, unless it is reached with other ``keys`` now.
    """
    kept = kept if kept is not None else KeptAnswers()
    limits: list[int] = []
    for coupler in couplers:
        if limits and min(limits) <= DEFAULT_MAX_APDU_LENGTH:
            break
        answer = await kept.answer(
            coupler,
            keys(coupler),
            lambda coupler: ask_coupler(coupler, connect, connect_plain),
        )
        if answer.length is not None:
            limits.append(answer.length)
        elif answer.reached:
            logger.debug(
                "route coupler %s does not tell its max routing APDU length, using %d",
                coupler,
                DEFAULT_MAX_APDU_LENGTH,
            )
            limits.append(DEFAULT_MAX_APDU_LENGTH)
    return min(limits, default=None)


async def ask_coupler(
    coupler: IndividualAddress,
    connect: Callable[[IndividualAddress], ConnectionManager],
    connect_plain: Callable[[IndividualAddress], ConnectionManager | None] = lambda _: (
        None
    ),
) -> CouplerAnswer:
    """Ask ``coupler`` for the largest APDU it passes, over ``connect`` and ``connect_plain`` as
    for :func:`route_max_apdu_length`. A failed question does not raise."""
    answer = _NOBODY
    try:
        answer = await _coupler_answer(coupler, connect(coupler))
    except (DownloadError, XKNXException) as err:
        failed = isinstance(err, _SECURED_QUESTION_FAILED)
        # Not when no device took the connection at all.
        if failed and not isinstance(err, ConnectionNotTaken):
            plain = connect_plain(coupler)
            if plain is not None:
                logger.info("route coupler %s, asking in the clear: %s", coupler, err)
                with contextlib.suppress(DownloadError, XKNXException):
                    answer = await _coupler_answer(coupler, plain)
    logger.debug(
        "route coupler %s: max routing APDU length %s",
        coupler,
        answer.length if answer.length is not None else "unknown",
    )
    return answer


class KeptAnswers:
    """What the couplers told, for the downloads and tests that follow over the same connection.

    A length is kept until :meth:`forget` or :meth:`forget_all`. That a coupler did not tell one,
    or was not reached, may only have been a disturbance: it is kept while ``keep_failed`` says so
    (operations wait that would ask the same again) and until :meth:`forget_failed`. Answers are
    asked for on the connection's event loop and may be forgotten from any thread."""

    def __init__(self) -> None:
        self.keep_failed: Callable[[], bool] = lambda: False
        self._answers: dict[IndividualAddress, tuple[Hashable, CouplerAnswer]] = {}
        self._lock = Lock()
        # Counts what was forgotten: an answer asked for before that is not kept.
        self._forgotten = 0

    async def answer(
        self,
        coupler: IndividualAddress,
        keys: Hashable,
        ask: Callable[[IndividualAddress], Awaitable[CouplerAnswer]],
    ) -> CouplerAnswer:
        """What ``coupler`` told when it was reached with the same ``keys``, else what it tells
        ``ask`` now."""
        with self._lock:
            known = self._answers.get(coupler)
            forgotten = self._forgotten
        if known is not None and known[0] == keys:
            return known[1]
        answer = await ask(coupler)
        keep = answer.length is not None or self.keep_failed()
        with self._lock:
            if keep and forgotten == self._forgotten:
                self._answers[coupler] = keys, answer
            elif known is not None:
                self._answers.pop(coupler, None)
        return answer

    def forget(self, *couplers: IndividualAddress) -> None:
        """These may pass something else now: ask them again."""
        with self._lock:
            self._forgotten += 1
            for coupler in couplers:
                self._answers.pop(coupler, None)

    def forget_all(self) -> None:
        with self._lock:
            self._forgotten += 1
            self._answers.clear()

    def forget_failed(self) -> None:
        """Ask those again that told no length."""
        with self._lock:
            self._answers = {
                coupler: known
                for coupler, known in self._answers.items()
                if known[1].length is not None
            }


class RouteLimits:
    """What the couplers on the way to several devices pass, each of them asked once with
    ``ask`` (see :func:`ask_coupler`). For one run: a coupler that did not tell, or that nobody
    is at, is not asked again either."""

    def __init__(
        self, ask: Callable[[IndividualAddress], Awaitable[CouplerAnswer]]
    ) -> None:
        self._ask = ask
        self._answers: dict[IndividualAddress, CouplerAnswer] = {}

    async def limit(
        self,
        couplers: Iterable[IndividualAddress],
        canceled: Callable[[], bool] = lambda: False,
    ) -> int | None:
        """The smallest length ``couplers`` told, ``None`` when none told one. Unlike
        :func:`route_max_apdu_length`, a coupler that is there and does not tell sets no limit:
        whoever reads over it finds the length with shorter and shorter frames. Once the route
        is down to 15, the couplers after it are not asked, nor is any once ``canceled``."""
        lowest: int | None = None
        for coupler in couplers:
            if lowest is not None and lowest <= DEFAULT_MAX_APDU_LENGTH:
                break
            if coupler not in self._answers:
                if canceled():
                    break
                self._answers[coupler] = await self._ask(coupler)
            length = self._answers[coupler].length
            if length is not None:
                lowest = length if lowest is None else min(lowest, length)
        return lowest


async def _coupler_answer(
    coupler: IndividualAddress, manager: ConnectionManager
) -> CouplerAnswer:
    """What ``coupler`` tells of the largest APDU it passes, asked over ``manager``. Raises when
    it cannot be reached."""
    try:
        programmer = DeviceProgrammer(await manager.open())
        mask = await programmer.read_device_descriptor()
        try:
            length = await read_max_routing_apdu_length(programmer, mask)
            return CouplerAnswer(length, reached=True)
        except (DownloadError, XKNXException) as err:
            logger.debug(
                "route coupler %s: max routing APDU length not read (%s)", coupler, err
            )
        return CouplerAnswer(
            await _limit_without_object_types(manager, mask), reached=True
        )
    finally:
        with contextlib.suppress(DownloadError, XKNXException):
            await manager.close()


async def _limit_without_object_types(
    manager: ConnectionManager, mask: int
) -> int | None:
    """The largest APDU a coupler of ``mask`` passes, when it does not tell the types of its
    interface objects; ``None`` when it does not tell the length either.

    A coupler in security mode that is asked in the clear lets anyone read the lengths, but not
    PID_OBJECT_TYPE (AccessPolicy 3FF/1FF and 3FF/0CC in the KNX master data). The property its
    mask names is therefore read by object type, then PID_MAX_APDU_LENGTH of the device object.
    Each on a connection of its own: a device ends one after a question it left unanswered.
    """

    async def by_object_type(programmer: DeviceProgrammer) -> bytes:
        location = _routing_location(mask)
        if (
            location is None
            or location.address_space is not ResourceAddrSpace.PROPERTY
            or location.interface_object_ref is None
            or location.property_id is None
        ):
            return b""
        return await programmer.read_property_ext(
            location.interface_object_ref,
            location.occurrence + 1,
            location.property_id,
        )

    async def of_the_device_object(programmer: DeviceProgrammer) -> bytes:
        return await programmer.read_property(0, PID_MAX_APDU_LENGTH)

    for read in (by_object_type, of_the_device_object):
        with contextlib.suppress(DownloadError, XKNXException):
            await manager.close()
            programmer = DeviceProgrammer(await manager.open())
            data = await read(programmer)
            if data:
                return await _passed_length(programmer, mask, data)
    return None


async def read_max_routing_apdu_length(
    programmer: DeviceProgrammer, mask: int | None = None
) -> int:
    """The largest APDU the coupler connected to with ``programmer`` passes (``mask``: its
    device descriptor, read when not given).

    A coupler of a mask without interface objects passes standard frames (15). Another one
    reports it where its mask's ``MaxRoutingApduLength`` resource says, in its router object
    (``PID_MAX_APDU_LENGTH_ROUTER``) when the mask is unknown; without that property, its
    device object's ``PID_MAX_APDU_LENGTH`` counts, and 15 without that one either. A length
    outside 15..254 counts as 15, except a line coupler of mask 0912 of manufacturer 0002
    reporting 255, which passes 56 octets. Raises when the coupler does not tell the types of
    its objects.
    """
    if mask is None:
        mask = await programmer.read_device_descriptor()
    if mask in _STANDARD_FRAME_COUPLER_MASKS:
        return DEFAULT_MAX_APDU_LENGTH
    data = await _read_routing_resource(programmer, _routing_location(mask))
    if not data:
        data = await programmer.read_property(0, PID_MAX_APDU_LENGTH)
    if not data:
        return DEFAULT_MAX_APDU_LENGTH
    return await _passed_length(programmer, mask, data)


async def _passed_length(programmer: DeviceProgrammer, mask: int, data: bytes) -> int:
    """The APDU length a coupler of ``mask`` passes that reports ``data`` (see
    :func:`read_max_routing_apdu_length`)."""
    length = int.from_bytes(data[:2], "big")
    if (
        length == _LINE_COUPLER_REPORTED
        and mask == _LINE_COUPLER_MASK
        and int.from_bytes(
            await programmer.read_property(
                0, ResourceGenericPropertyId.PID_MANUFACTURER_ID
            ),
            "big",
        )
        == _LINE_COUPLER_MANUFACTURER
    ):
        logger.info(
            "line coupler reports max routing APDU length %d, using %d",
            length,
            _LINE_COUPLER_ROUTING_APDU_LENGTH,
        )
        return _LINE_COUPLER_ROUTING_APDU_LENGTH
    if DEFAULT_MAX_APDU_LENGTH <= length <= MAX_NEGOTIATED_APDU_LENGTH:
        return length
    logger.warning(
        "coupler reports max routing APDU length %d, using %d",
        length,
        DEFAULT_MAX_APDU_LENGTH,
    )
    return DEFAULT_MAX_APDU_LENGTH


def _routing_location(mask: int) -> ResourceLocation | None:
    """Where a coupler of ``mask`` reports the APDU length it passes: its mask's
    ``MaxRoutingApduLength`` resource (``None`` when the mask has none), the router object's
    property when the mask is unknown."""
    resources = mask_resources(None, f"MV-{mask:04X}")
    if resources is None:
        return _DEFAULT_ROUTING_LOCATION
    return resources.location(ResourceName.MAX_ROUTING_APDU_LENGTH)


async def _read_routing_resource(
    programmer: DeviceProgrammer, location: ResourceLocation | None
) -> bytes:
    """The value of a ``MaxRoutingApduLength`` property resource, empty when the coupler
    does not have the object or the property. Raises when it does not tell the types of its
    objects."""
    if location is None or location.property_id is None:
        return b""
    reference = location.interface_object_ref
    if location.address_space is ResourceAddrSpace.PROPERTY and reference is not None:
        try:
            index = await programmer.locate_object(reference, location.occurrence)
        except LoadStateError:
            # Without the router object, or did it not even tell the type of its device object?
            await programmer.locate_object(ResourceObjectType.OBJECT_DEVICE)
            return b""
    elif (
        location.address_space is ResourceAddrSpace.SYSTEM_PROPERTY
        and reference is not None
    ):
        index = reference
    else:
        return b""
    try:
        return await programmer.read_property(index, location.property_id)
    except PropertyAccessRejected:
        return b""
