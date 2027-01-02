"""Program a configured device onto the bus, or preview what a download would change.

Bridges a GUI :class:`~xknxeditor.app.device.Device` (which holds a live evaluator with the
current parameter state) to the ``xknxeditor.download`` package: the download image is
built directly from the device's evaluator, so the bytes reflect exactly what the
editor shows.
"""

from __future__ import annotations

import contextlib
import functools
import logging
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from xknx.io.const import DEFAULT_INDIVIDUAL_ADDRESS as ROUTING_ADDRESS
from xknx.profile.const import ResourceDevicePropertyId, ResourceGenericPropertyId
from xknx.telegram import IndividualAddress

from xknxeditor.app.device import address_order

# Import from the concrete modules: the package also has a ``preflight`` submodule,
# so ``from xknxeditor.download import preflight`` is ambiguous to type checkers.
from xknxeditor.download import route
from xknxeditor.download.download import download, preflight
from xknxeditor.download.errors import ConnectionNotTaken
from xknxeditor.download.image import (
    build_image,
    coupler_status_bytes,
    with_second_program,
)
from xknxeditor.download.preflight import ByteRange, memory_key
from xknxeditor.download.scope import DownloadScope

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Generator, Sequence
    from collections.abc import Set as AbstractSet

    from xknx import XKNX
    from xknx.telegram import IndividualAddress

    from xknxeditor.app.device import Device
    from xknxeditor.catalog.core.hardware import FactoryData
    from xknxeditor.download.data_secure import DeviceSecurity
    from xknxeditor.download.download import DownloadResult
    from xknxeditor.download.image import DownloadImage, GroupCommunication
    from xknxeditor.download.ip_config import IpDeviceConfig
    from xknxeditor.download.ip_secure import IpSecureConfig
    from xknxeditor.download.preflight import (
        PreflightReport,
        PropertyDiff,
        SegmentDiff,
    )
    from xknxeditor.download.programmer import ConnectionManager, DeviceProgrammer
    from xknxeditor.prod import Application, MasterData
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI


logger = logging.getLogger(__name__)


class DeviceProgrammingError(RuntimeError):
    """A device cannot be programmed as configured (no app, no address, ...)."""


def _application(device: Device) -> Application:
    if device.app is None:
        raise DeviceProgrammingError("device has no application program")
    return device.app


def _image_for(
    device: Device,
    group_communication: GroupCommunication | None = None,
    factory_image: FactoryData | None = None,
) -> DownloadImage:
    """The download image of ``device``; ``factory_image`` is its product's ``LoadedImage``
    and its stamp."""
    from xknxeditor.app.plugin_providers import prepared_for
    from xknxeditor.download.factory_image import (
        FactoryImageError,
        parse_factory_image,
        parse_factory_stamp,
    )

    prepared = prepared_for(device, group_communication)
    if prepared is not None:
        return prepared.image
    application = _application(device)
    # An application without parameters (e.g. a USB interface) has no dynamic UI: the image
    # has nothing to encode, the procedure still loads it.
    ui = device.dynamic_ui
    try:
        factory = parse_factory_image(factory_image.image if factory_image else None)
        if factory is not None and factory_image is not None:
            factory = replace(factory, stamp=parse_factory_stamp(factory_image.stamp))
    except FactoryImageError as exc:
        raise DeviceProgrammingError(
            f"the product's factory image is invalid: {exc}"
        ) from exc
    return build_image(
        application,
        ui=ui,
        group_communication=group_communication,
        factory_image=factory,
    )


def download_image(
    device: Device, group_communication: GroupCommunication | None = None
) -> DownloadImage:
    """The memory a download writes into ``device``: its application's image, with its
    product's factory image and second application program."""
    factory = device.factory_image() if device.factory_image is not None else None
    image = _image_for(device, group_communication, factory)
    second = (
        device.second_application() if device.second_application is not None else None
    )
    return image if second is None else with_second_program(image, second)


def _address(device: Device) -> str:
    if not device.individual_address:
        raise DeviceProgrammingError("device has no individual address")
    return device.individual_address


# PID_ERROR_CODE / PID_PROGMODE are the two Device Object properties the KNX standard makes
# universally readable without any application knowledge. PID_ERROR_CODE carries a
# DPT_ErrorClass_System (DPT 20.011) value; PID_PROGMODE bit 0 is the programming-mode LED state.
_PID_ERROR_CODE = ResourceGenericPropertyId.PID_ERROR_CODE
_PID_PROGMODE = ResourceDevicePropertyId.PID_PROGMODE

# DPT_ErrorClass_System (20.011), values 0-18 per the KNX standard (03_07_02 Datapoint Types).
_ERROR_CLASS: dict[int, str] = {
    0: "no fault",
    1: "general device fault",
    2: "communication fault",
    3: "configuration fault",
    4: "hardware fault",
    5: "software fault",
    6: "insufficient non-volatile memory",
    7: "insufficient volatile memory",
    8: "memory allocation with size 0",
    9: "CRC error",
    10: "watchdog reset detected",
    11: "invalid opcode detected",
    12: "general protection fault",
    13: "maximal table length exceeded",
    14: "undefined load command received",
    15: "group address table is not sorted",
    16: "invalid connection number (TSAP)",
    17: "invalid group object number (ASAP)",
    18: "group object type exceeds PID_MAX_APDU_LENGTH - 2",
}


def error_class_text(code: int | None) -> str | None:
    """Human-readable label for a DPT_ErrorClass_System code, or the raw code if unknown."""
    if code is None:
        return None
    return _ERROR_CLASS.get(code, f"error code {code}")


@dataclass
class DeviceOverview:
    """What a device reports about itself over the bus: its mask version, application id
    (manufacturer/number/version), the descriptive Device-Object dossier and a light diagnosis
    (error class + programming mode). This is the *actual programmed* state read live, as opposed
    to the project's planned configuration. Read-only."""

    mask_version: int | None = None
    manufacturer: str | None = None
    application_number: int | None = None
    application_version: int | None = None
    serial_number: str | None = None
    order_info: str | None = None
    hardware_type: str | None = None
    error_code: int | None = None
    programming_mode: bool | None = None

    @property
    def error_text(self) -> str | None:
        return error_class_text(self.error_code)


async def read_device_overview(xknx: XKNX, address: str) -> DeviceOverview:
    """Read a device's general info over a single point-to-point connection (read-only): mask
    version, application id and the Device-Object dossier (serial number, order info, hardware
    type). Composes the ``xknxeditor.recover`` primitives; the connection is always closed again."""
    from xknx.exceptions import XKNXException
    from xknx.telegram import IndividualAddress

    from xknxeditor.download import DeviceProgrammer
    from xknxeditor.download.errors import DownloadError
    from xknxeditor.download.session import XknxBusConnection
    from xknxeditor.recover import read_application_id, read_dossier

    async def _prop(programmer: DeviceProgrammer, pid: int) -> bytes:
        # Best-effort: a device that does not expose the property answers empty, not an error.
        try:
            return await programmer.read_property(0, pid)
        except (DownloadError, XKNXException):
            return b""

    target = IndividualAddress(address)
    connection = await xknx.management.connect(target)
    try:
        programmer = DeviceProgrammer(XknxBusConnection(connection))
        mask = await programmer.read_device_descriptor()
        app = await read_application_id(programmer, mask_version=mask)
        dossier = await read_dossier(programmer)
        error_raw = await _prop(programmer, _PID_ERROR_CODE)
        progmode_raw = await _prop(programmer, _PID_PROGMODE)
    finally:
        with contextlib.suppress(Exception):
            await xknx.management.disconnect(target)

    if app is not None:
        manufacturer = app.manufacturer_id
    elif dossier.manufacturer_id is not None:
        manufacturer = f"M-{dossier.manufacturer_id:04X}"
    else:
        manufacturer = None
    return DeviceOverview(
        mask_version=mask,
        manufacturer=manufacturer,
        application_number=app.application_number if app is not None else None,
        application_version=app.application_version if app is not None else None,
        serial_number=dossier.serial_number,
        order_info=dossier.order_info,
        hardware_type=dossier.hardware_type,
        error_code=error_raw[0] if error_raw else None,
        programming_mode=bool(progmode_raw[0] & 0x01) if progmode_raw else None,
    )


@dataclass
class ScannedDevice:
    """One device found in programming mode: its individual address plus the dossier read off the
    bus (``overview``), or ``error`` when that read failed (the device answered the broadcast but a
    point-to-point read did not complete)."""

    address: str
    overview: DeviceOverview | None = None
    error: str | None = None


# Default individual address of a factory-fresh / unprogrammed device.
DEFAULT_INDIVIDUAL_ADDRESS = "15.15.255"


def unloaded_individual_address(
    device: Device, master: MasterData | None = None
) -> str:
    """The individual address an unload of everything gives ``device``: that of its mask, which is
    another one for a coupler. Without the ``master`` data, which the unload loads first, from the
    table of the masks."""
    from xknx.telegram import IndividualAddress

    from xknxeditor.download.merge import device_mask_version
    from xknxeditor.download.resources import bundled_mask_resources
    from xknxeditor.download.unload import unloaded_address
    from xknxeditor.namespaces.intermediate.hawk_configuration_data_t_features_feature_name import (
        HawkConfigurationDataFeaturesFeatureName as MaskFeature,
    )

    if device.app is None:
        return DEFAULT_INDIVIDUAL_ADDRESS
    mask = device_mask_version(device.app)
    if master is None:
        resources = bundled_mask_resources(mask)
        address = (
            resources.feature(MaskFeature.UNLOADED_INDIVIDUAL_ADDRESS)
            if resources is not None
            else None
        )
        if address is not None:
            return str(IndividualAddress(address))
    return str(unloaded_address(master.raw if master is not None else None, mask))


async def scan_programming_mode_devices(
    xknx: XKNX, timeout: float = 3.0
) -> list[ScannedDevice]:
    """Find every device currently in programming mode and read its dossier.

    Broadcasts an individual-address read (all devices in programming mode answer with their
    address), then reads each one's :class:`DeviceOverview` over a point-to-point connection. A
    device that answers the broadcast but fails the follow-up read is still returned, with its
    ``error`` set, so the user sees it was present."""
    # Imported from the package, where tests replace it.
    from xknx.management.procedures import (
        nm_individual_address_read,  # pyright: ignore[reportPrivateImportUsage]
    )

    addresses = await nm_individual_address_read(xknx, timeout=timeout)
    seen: set[str] = set()
    results: list[ScannedDevice] = []
    for address in sorted(addresses, key=lambda a: address_order(str(a))):
        text = str(address)
        # A device retransmits its response several times within the timeout window, so the same
        # address can appear more than once; read each device only once.
        if text in seen:
            continue
        seen.add(text)
        try:
            overview = await read_device_overview(xknx, text)
            results.append(ScannedDevice(text, overview=overview))
        except Exception as exc:  # bus timeout / device dropped the link mid-read
            results.append(ScannedDevice(text, error=str(exc)))
    return results


def segment_keys(device: Device, ui: DynamicUI) -> dict[str, int]:
    """The ``memory_key`` of the first octet of each of the device's code segments; the key of
    a further octet is that much higher."""
    code = device.app.program.static.code if device.app is not None else None
    user: set[str] = set()
    objects: dict[str, int] = {}
    if code is not None:
        user.update(s.id for s in code.absolute_segment if s.user_memory)
        objects.update((s.id, s.load_state_machine) for s in code.relative_segment)
    return {
        segment_id: memory_key(
            base, user=segment_id in user, relative_object=objects.get(segment_id)
        )
        for segment_id, base in ui.segment_base_addrs().items()
    }


def runtime_managed_addresses(device: Device) -> set[int]:
    """Memory addresses of system parameters the device sets at runtime.

    These are parameters with access "None" (not user configurable, also not through a
    reference with an access of its own), e.g. a download-detection byte the application
    firmware overwrites after a download. A byte shared with a setting is none of them, nor
    is one whose value follows from a setting although its parameters are hidden: one of
    several variants on the same bits, or the result of a calculation or an Assign (see
    :meth:`~xknxeditor.prod.parser_v2.encode.WrittenFields.cells_following_settings`), nor
    is one of the tables a DALI gateway keeps of its lines (see
    :func:`~xknxeditor.dali.gira_tables.is_line_data`): a download that changes those can make
    it forget lamps.
    A pre-flight difference at such an address is expected and benign, so the
    result view can annotate it instead of flagging a real change. An address in the
    user memory or a relative segment is kept by its ``memory_key``. A TP1 line coupler
    adds the octets it keeps itself (see
    :func:`~xknxeditor.download.image.coupler_status_bytes`).
    """
    ui = device.dynamic_ui
    if ui is None or device.app is None:
        return set()
    from xknxeditor.dali.gira_tables import is_line_data
    from xknxeditor.download.merge import device_mask_version
    from xknxeditor.namespaces.intermediate.access_t import Access
    from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer

    indexer = ApplicationIndexer(device.app.program)
    keys = segment_keys(device, ui)
    addresses: set[int] = set(coupler_status_bytes(device_mask_version(device.app)))
    # A reference's own access goes before its parameter's.
    settable = {
        ref.ref_id
        for ref in indexer.parameter_refs.values()
        if ref.access not in (None, Access.NONE)
    }
    system = {
        parameter_id
        for parameter_id, parameter in indexer.parameters.items()
        if getattr(parameter, "access", None) is Access.NONE
        and not is_line_data(device.app.id, parameter.name)
    } - settable
    hidden = {
        cell
        for cell, parameters in ui.written_parameter_cells().items()
        if cell[0] in keys and parameters <= system
    }
    if hidden:
        hidden -= ui.written_fields().cells_following_settings()
    addresses.update(keys[segment_id] + offset for segment_id, offset in hidden)
    return addresses


def parameter_driven_bits(device: Device) -> dict[int, int]:
    """Memory address -> bitmask of bits an active parameter actually writes.

    A pre-flight rewrites a whole byte as soon as one parameter touches it, so a
    byte can differ from the device in a bit no active parameter drives (the byte is
    written for a neighbour parameter and the shared bit is only set to the segment
    seed / application default). This map lets the result view separate, within a
    changed byte, the bits carrying a real configured value (in the mask) from the
    bits merely reset to the default (not in the mask, so a difference there means
    the device holds an older/stale value programming will normalise). An address in
    the user memory or a relative segment is kept by its ``memory_key``.
    """
    ui = device.dynamic_ui
    if ui is None:
        return {}
    keys = segment_keys(device, ui)
    driven: dict[int, int] = {}
    for segment_id, mask in ui.written_bit_mask().items():
        key = keys.get(segment_id)
        if key is None:
            continue
        for offset, bits in enumerate(mask):
            if bits:
                driven[key + offset] = driven.get(key + offset, 0) | bits
    return driven


# A changed byte a pre-flight would write falls into one of three classes; only the first is
# an actual configuration change the operator intends, the other two are benign.
PREFLIGHT_CONFIG = "config"  # a changed bit carries a real configured parameter value
PREFLIGHT_DEFAULT = "default"  # changed bits only reset to the application default
PREFLIGHT_RUNTIME = "runtime"  # device-managed byte the firmware sets itself
# Memory without a difference the device did not return all octets of: no match.
PREFLIGHT_NOT_READ = "not_read"

# What a pre-flight as a whole found (see ``preflight_verdict``): one word for the window, its
# exported text and MCP.
VERDICT_DIFFERENT = "different"  # a configured value differs
VERDICT_NOT_LOADED = "not_loaded"  # the device does not run what it holds
VERDICT_NOTHING_COMPARED = "nothing_compared"
VERDICT_INCOMPLETE = (
    "incomplete"  # no difference found, but not everything was compared
)
VERDICT_BENIGN = "only_benign"  # only differences without a meaning
VERDICT_MATCH = "match"


class EveryBit(Mapping[int, int]):
    """Stands in for ``parameter_driven_bits`` when they cannot be worked out: every bit counts
    as one a parameter sets, so no difference is taken for a mere default."""

    def __getitem__(self, key: int) -> int:
        return 0xFF

    def __iter__(self) -> Iterator[int]:
        return iter(())

    def __len__(self) -> int:
        return 0


def preflight_byte_category(
    address: int,
    changed_bits: int,
    runtime_addresses: AbstractSet[int],
    driven_bits: Mapping[int, int],
) -> str:
    """Classify one changed byte from the bits that differ from the device.

    A device-managed (runtime) byte is benign; otherwise a changed bit an active parameter
    writes is a real configured change, while a changed bit no parameter drives is only reset
    to the application default (the device holds an older value) and is likewise benign.
    """
    if address in runtime_addresses:
        return PREFLIGHT_RUNTIME
    if changed_bits & driven_bits.get(address, 0):
        return PREFLIGHT_CONFIG
    return PREFLIGHT_DEFAULT


def _segment_changed_bits(segment: SegmentDiff, offset: int) -> int:
    """Bits that differ from the device at ``offset`` within ``segment``."""
    planned = segment.planned[offset]
    current = segment.current[offset] if offset < len(segment.current) else 0
    return planned ^ current


def preflight_segment_ranges(
    segment: SegmentDiff,
    runtime_addresses: AbstractSet[int],
    driven_bits: Mapping[int, int],
) -> list[tuple[ByteRange, str]]:
    """The changed ranges of one memory segment with their class, a range split where the
    class of its bytes changes; a step of the procedure (see ``SegmentDiff.procedure_step``)
    is device-managed, as is an octet the download corrects in the product's data
    (``SegmentDiff.corrected_bytes``), the flags of a group object communicating neither
    in the device nor after the download (``SegmentDiff.unused_object_flags``) a default,
    another byte of a group communication table (``SegmentDiff.table_bytes``) configured."""
    if segment.procedure_step:
        return [(r, PREFLIGHT_RUNTIME) for r in segment.changed_ranges]
    result: list[tuple[ByteRange, str]] = []
    for byte_range in segment.changed_ranges:
        for i in range(byte_range.length):
            offset = byte_range.start + i
            category = (
                PREFLIGHT_RUNTIME
                if offset in segment.corrected_bytes
                else PREFLIGHT_DEFAULT
                if offset in segment.unused_object_flags
                else PREFLIGHT_CONFIG
                if segment.configuration or offset in segment.table_bytes
                else PREFLIGHT_RUNTIME
                # An octet seen changing in the device is kept by its address there.
                if segment.memory_key(offset) in runtime_addresses
                else preflight_byte_category(
                    segment.parameter_key(offset),
                    _segment_changed_bits(segment, offset),
                    runtime_addresses,
                    driven_bits,
                )
            )
            if result and i and result[-1][1] == category:
                last = result[-1][0]
                result[-1] = (ByteRange(last.start, last.length + 1), category)
            else:
                result.append((ByteRange(offset, 1), category))
    return result


def preflight_segment_counts(
    segment: SegmentDiff,
    runtime_addresses: AbstractSet[int],
    driven_bits: Mapping[int, int],
) -> tuple[int, int, int]:
    """Return ``(config, default, runtime)`` changed-byte counts for one memory segment; a
    step of the procedure (see ``SegmentDiff.procedure_step``) is device-managed."""
    counts = {PREFLIGHT_CONFIG: 0, PREFLIGHT_DEFAULT: 0, PREFLIGHT_RUNTIME: 0}
    for byte_range, category in preflight_segment_ranges(
        segment, runtime_addresses, driven_bits
    ):
        counts[category] += byte_range.length
    return (
        counts[PREFLIGHT_CONFIG],
        counts[PREFLIGHT_DEFAULT],
        counts[PREFLIGHT_RUNTIME],
    )


def preflight_segment_category(
    segment: SegmentDiff,
    runtime_addresses: AbstractSet[int],
    driven_bits: Mapping[int, int],
) -> str | None:
    """The most actionable class of a memory segment's changed bytes (config, then default,
    then runtime), ``None`` when the download would not change it."""
    if not segment.changed:
        return None
    config, default, runtime = preflight_segment_counts(
        segment, runtime_addresses, driven_bits
    )
    if config:
        return PREFLIGHT_CONFIG
    if default:
        return PREFLIGHT_DEFAULT
    if runtime:
        return PREFLIGHT_RUNTIME
    return None


def preflight_property_category(prop: PropertyDiff) -> str | None:
    """A changed property write is a configured value, unless it is a step of the procedure
    (device-managed) or the procedure's own fixed value, which no parameter sets (a default:
    the device's application may keep its own value there); ``None`` when the download would
    not change it."""
    if not prop.changed:
        return None
    if prop.procedure_step:
        return PREFLIGHT_RUNTIME
    return PREFLIGHT_DEFAULT if prop.fixed else PREFLIGHT_CONFIG


@dataclass(frozen=True, slots=True)
class PreflightClassification:
    """A pre-flight's changed bytes split into config / default / runtime (see the category
    constants). Only ``config_bytes`` is an intended configuration change; the rest is benign.
    ``config_locations`` counts the memory segments carrying a configured byte plus every changed
    property write (property writes are configured values, except the procedure's own steps, which
    count as device-managed, and its own fixed values, which count as defaults)."""

    config_bytes: int
    default_bytes: int
    runtime_bytes: int
    config_locations: int

    @property
    def actionable(self) -> bool:
        """Whether the download would change any real configured value."""
        return self.config_bytes > 0


def classify_preflight(
    report: PreflightReport,
    runtime_addresses: AbstractSet[int],
    driven_bits: Mapping[int, int],
) -> PreflightClassification:
    """Split a pre-flight report's changed bytes into config / default / runtime totals."""
    # Addresses the device was observed rewriting during the preview are device-managed
    # too, not just the statically known access-"None" parameters.
    if report.device_written:
        runtime_addresses = set(runtime_addresses) | report.device_written
    config = default = runtime = config_locations = 0
    for segment in report.changed_segments:
        c, d, r = preflight_segment_counts(segment, runtime_addresses, driven_bits)
        config += c
        default += d
        runtime += r
        if c:
            config_locations += 1
    for prop in report.changed_properties:
        category = preflight_property_category(prop)
        if category == PREFLIGHT_RUNTIME:
            runtime += prop.changed_bytes
        elif category == PREFLIGHT_DEFAULT:
            default += prop.changed_bytes
        else:
            config += prop.changed_bytes
            config_locations += 1
    return PreflightClassification(config, default, runtime, config_locations)


def preflight_verdict(report: PreflightReport, classes: PreflightClassification) -> str:
    """What the pre-flight found as a whole, the most important first (``VERDICT_...``). Only
    ``VERDICT_MATCH`` and ``VERDICT_BENIGN`` say that the device carries the configuration."""
    if classes.config_locations:
        return VERDICT_DIFFERENT
    if report.not_loaded:
        return VERDICT_NOT_LOADED
    if report.nothing_compared:
        return VERDICT_NOTHING_COMPARED
    if report.incomplete:
        return VERDICT_INCOMPLETE
    if classes.default_bytes or classes.runtime_bytes:
        return VERDICT_BENIGN
    return VERDICT_MATCH


async def _route_limited(
    xknx: XKNX,
    couplers: Sequence[IndividualAddress],
    interface_max_apdu_length: int | None,
    kept: route.KeptAnswers | None = None,
) -> int | None:
    """The interface's maximum APDU length, lowered to what the couplers pass (#245). A coupler
    commissioned securely is asked with its key: it may not answer in the clear. One whose answer
    is ``kept`` is asked again only once its keys have changed."""
    from xknxeditor.download.communication_path import coupler_security

    if not couplers or _standard_frames_only(interface_max_apdu_length):
        return interface_max_apdu_length

    def keys(coupler: IndividualAddress) -> tuple[bytes, ...]:
        security = coupler_security(xknx, coupler)
        return security.keys if security is not None else ()

    limit = await route.route_max_apdu_length(
        couplers, *_coupler_sessions(xknx), kept=kept, keys=keys
    )
    return _lower(interface_max_apdu_length, limit)


def _forget_route(
    couplers: Sequence[IndividualAddress], kept: route.KeptAnswers | None
) -> Callable[[], None] | None:
    """What a download calls when it lost a long frame: one of the ``couplers`` may pass less
    than it told."""
    if kept is None or not couplers:
        return None
    return functools.partial(kept.forget, *couplers)


@contextlib.contextmanager
def _forgetting_route_on_failure(
    couplers: Sequence[IndividualAddress], kept: route.KeptAnswers | None
) -> Generator[None]:
    """Ask the ``couplers`` again after an operation that failed: one may pass another length than
    it told, which the frames that got no answer do not always show. Not when no device took the
    connection, as nothing was sent over it."""
    try:
        yield
    except ConnectionNotTaken:
        raise
    except Exception:
        if kept is not None:
            kept.forget(*couplers)
        raise


async def over_route[T](
    xknx: XKNX,
    couplers: Sequence[IndividualAddress],
    interface_max_apdu_length: int | None,
    kept: route.KeptAnswers | None,
    operation: Callable[[int | None], Awaitable[T]],
) -> T:
    """Run ``operation`` on a device behind ``couplers`` with the maximum APDU length of the
    interface, lowered to what they pass. As for a download, what they told is ``kept`` for the
    next operation, and they are asked again after one that failed."""
    limit = await _route_limited(xknx, couplers, interface_max_apdu_length, kept)
    with _forgetting_route_on_failure(couplers, kept):
        return await operation(limit)


def _standard_frames_only(interface_max_apdu_length: int | None) -> bool:
    """Whether the interface takes no longer frames than the standard ones. No coupler is asked
    then: these pass every one, and a secured question does not fit in them."""
    from xknxeditor.download.programmer import DEFAULT_MAX_APDU_LENGTH

    return (
        interface_max_apdu_length is not None
        and interface_max_apdu_length <= DEFAULT_MAX_APDU_LENGTH
    )


def _lower(first: int | None, second: int | None) -> int | None:
    """The lower one of two limits, ``None`` for no limit."""
    known = [value for value in (first, second) if value is not None]
    return min(known, default=None)


def _coupler_sessions(
    xknx: XKNX, *, routed: bool = True
) -> tuple[
    Callable[[IndividualAddress], ConnectionManager],
    Callable[[IndividualAddress], ConnectionManager | None],
]:
    """How a coupler is asked: with its key when it has one, and in the clear when it has one
    and does not take it (see :func:`xknxeditor.download.route.ask_coupler`). Not ``routed``,
    nothing is written to the couplers before it, and one they block does not answer."""
    from xknxeditor.download.communication_path import coupler_security
    from xknxeditor.download.session import management_session

    return (
        lambda address: management_session(
            xknx, address, coupler_security(xknx, address), routed=routed
        ),
        lambda address: (
            management_session(xknx, address, None, routed=routed)
            if coupler_security(xknx, address) is not None
            else None
        ),
    )


# The addresses without an area and a line are on the backbone.
_BACKBONE = IndividualAddress("0.0.0")


class ReadingRoutes:
    """The ways from the interface to the devices one run reads. The couplers on them are asked
    what they pass, each once per run and without writing anything to one. They follow from the
    addresses alone, as a device is often read without a project: a coupler asked may not exist.
    None is asked any more once the run is ``canceled``."""

    def __init__(self, xknx: XKNX, canceled: Callable[[], bool]) -> None:
        self._xknx = xknx
        self._canceled = canceled
        connect, connect_plain = _coupler_sessions(xknx, routed=False)
        self._limits = route.RouteLimits(
            lambda coupler: route.ask_coupler(coupler, connect, connect_plain)
        )
        # What got through on a way where longer frames did not.
        self._got_through: dict[tuple[IndividualAddress, ...], int] = {}

    def _couplers(self, device: IndividualAddress) -> tuple[IndividualAddress, ...]:
        interface = self._xknx.current_address
        if interface == ROUTING_ADDRESS:
            # What xknx sends from over IP routing. The editor is on the backbone then, not on
            # the line of that address.
            interface = _BACKBONE
        return tuple(route.route_couplers(interface, device))

    async def to(
        self, device: IndividualAddress, interface_max_apdu_length: int | None
    ) -> tuple[int | None, bool]:
        """The interface's maximum APDU length lowered to what the couplers on the way to
        ``device`` told they pass, or to what :meth:`got_through` on it when none told, and
        whether there are couplers on it that have to be reckoned with: one may not have told.
        Asks nobody for a device on the interface's own line, or when the interface takes
        standard frames only."""
        if _standard_frames_only(interface_max_apdu_length):
            return interface_max_apdu_length, False
        couplers = self._couplers(device)
        limit = await self._limits.limit(couplers, self._canceled)
        if limit is None:
            limit = self._got_through.get(couplers)
        return _lower(interface_max_apdu_length, limit), bool(couplers)

    def got_through(self, device: IndividualAddress, max_apdu_length: int) -> None:
        """Reading ``device`` succeeded with this length after longer frames had failed: the
        devices reached over the same couplers are read with it from the start, unless a
        coupler told what it passes: the failure may have been a mere disturbance."""
        if couplers := self._couplers(device):
            self._got_through[couplers] = max_apdu_length


async def with_device_tables(
    application: Application,
    connect: Callable[[], Awaitable[DeviceProgrammer]],
    report: PreflightReport,
) -> PreflightReport:
    """``report`` with the group addresses and links the device holds, read when its group
    tables differ: the report has no more of them than the download writes, so what the device
    has more is not in it. Unchanged when they cannot be read: the test is done, and does not
    fail for it."""
    from xknxeditor.download.tables import GroupLink, GroupTableContents
    from xknxeditor.recover.read_config import read_group_communication

    if not any(
        i in segment.table_bytes
        for segment in report.changed_segments
        for changed in segment.changed_ranges
        for i in range(changed.start, changed.start + changed.length)
    ):
        return report
    try:
        read = await read_group_communication(
            await connect(), application, links_only=True
        )
    except Exception as exc:
        logger.info("group tables of the device not read: %s", exc)
        return report
    return replace(
        report,
        device_tables=GroupTableContents(
            tuple(read.group_addresses),
            None
            if read.unread
            else tuple(
                GroupLink(link.group_address, link.group_object_number, link.sending)
                for link in read.links
            ),
        ),
    )


async def eval_device(
    xknx: XKNX,
    device: Device,
    scope: DownloadScope = DownloadScope.FULL,
    group_communication: GroupCommunication | None = None,
    master: MasterData | None = None,
    security: DeviceSecurity | None = None,
    ip_config: IpDeviceConfig | None = None,
    memory_service_count: int | None = None,
    interface_max_apdu_length: int | None = None,
    factory_image: FactoryData | None = None,
    second_application: Application | None = None,
    access_key: int = 0xFFFFFFFF,
    route_couplers: Sequence[IndividualAddress] = (),
    coupler_answers: route.KeptAnswers | None = None,
) -> PreflightReport:
    """Dry run: report what programming ``device`` would change, writing nothing.

    ``master`` supplies the mask version's default procedures; it is required for
    an ``UNLOAD`` scope and for applications with a default/merged procedure style.
    ``security`` (KNX Data Secure tool key) secures the point-to-point reads when the
    device is commissioned secure; ``None`` reads in the clear.
    ``interface_max_apdu_length`` (the connected interface's maximum) limits the frames,
    ``memory_service_count`` is the learned limit it starts with (see
    :mod:`xknxeditor.app.memory_cap_cache`).
    ``factory_image`` is the product's ``LoadedImage`` (see ``Device.factory_image``),
    ``second_application`` its second application program (``Device.second_application``),
    ``access_key`` the project's access key. ``route_couplers`` are the couplers between
    the interface and the device; the frames stay within what they pass, and
    ``coupler_answers`` keeps what they told for the next operation. Where the group
    tables differ, the report has the device's own ones as well (``device_tables``).
    """
    from xknxeditor.app.plugin_providers import prepared_for

    prepared = prepared_for(device, group_communication)
    if prepared is not None:
        prepared.check_scope(scope)
    interface_max_apdu_length = await _route_limited(
        xknx, route_couplers, interface_max_apdu_length, coupler_answers
    )
    application = _application(device)
    with _forgetting_route_on_failure(route_couplers, coupler_answers):
        return await preflight(
            xknx,
            _address(device),
            application,
            master=master,
            image=prepared.image
            if prepared is not None
            else _image_for(device, group_communication, factory_image),
            prepared=prepared,
            scope=scope,
            security=security,
            ip_config=ip_config,
            memory_service_count=memory_service_count,
            interface_max_apdu_length=interface_max_apdu_length,
            application2=second_application,
            access_key=access_key,
            read_more=functools.partial(with_device_tables, application),
            long_frame_lost=_forget_route(route_couplers, coupler_answers),
        )


_PARAMETER_SCOPES = frozenset(
    {
        DownloadScope.FULL,
        DownloadScope.APPLICATION,
        DownloadScope.PARAMETERS,
        DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION,
    }
)


async def _ask_to_forget(
    xknx: XKNX,
    device: Device,
    security: DeviceSecurity | None,
    interface_max_apdu_length: int | None,
    confirm: Callable[[int | None], Awaitable[bool]] | None,
) -> None:
    """Before a DALI gateway gets the project's tables: ask ``confirm`` when it would forget
    lamps or sensors the project does not know, with their number, or None when it did not tell
    all. Without ``confirm`` the download fails then."""
    from xknxeditor.app.plugins.project.messages import S
    from xknxeditor.app.programming_dali import devices_to_forget
    from xknxeditor.download.partial import FullDownloadDeclined

    forgotten = await devices_to_forget(
        xknx, device, security, interface_max_apdu_length=interface_max_apdu_length
    )
    if forgotten == 0:
        return
    if confirm is None:
        raise DeviceProgrammingError(S.download_forgets(forgotten))
    if not await confirm(forgotten):
        raise FullDownloadDeclined("The gateway keeps its lamps and sensors")


async def download_device(
    xknx: XKNX,
    device: Device,
    scope: DownloadScope = DownloadScope.FULL,
    group_communication: GroupCommunication | None = None,
    master: MasterData | None = None,
    progress: Callable[[int, int], None] | None = None,
    security: DeviceSecurity | None = None,
    serial_number: bytes | None = None,
    confirm_full_download: Callable[[str], Awaitable[bool]] | None = None,
    ip_config: IpDeviceConfig | None = None,
    tool_key: bytes | None = None,
    ip_secure: IpSecureConfig | None = None,
    disable_security: bool = False,
    factory_key: bytes | None = None,
    routing_blocking: bool | None = None,
    memory_service_count: int | None = None,
    interface_max_apdu_length: int | None = None,
    factory_image: FactoryData | None = None,
    second_application: Application | None = None,
    access_key: int = 0xFFFFFFFF,
    in_programming_mode: bool = False,
    waiting: Callable[[], None] | None = None,
    route_couplers: Sequence[IndividualAddress] = (),
    memory_progress: Callable[[int, int], None] | None = None,
    rf_domain_address: bytes | None = None,
    rf_interface_domain: bool = True,
    ip_domain_address: bytes | None = None,
    ip_system_broadcast: bool = False,
    serial_number_known: bool = False,
    confirm_serial_number: Callable[[bytes, bytes], Awaitable[bool]] | None = None,
    project_serial_number: bytes | None = None,
    confirm_other_device: Callable[[bytes, bytes], Awaitable[bool]] | None = None,
    confirm_forget: Callable[[int | None], Awaitable[bool]] | None = None,
    *,
    native_required: bool = False,
    coupler_answers: route.KeptAnswers | None = None,
) -> DownloadResult:
    """Program ``device``: build its image and run the load procedure on the bus.

    ``scope`` selects a full download or a partial one (parameters only, or group
    communication only), mirroring the standard download options. ``group_communication``
    supplies the address/association tables a full or group download writes. ``master``
    supplies the mask version's default procedures (required for an ``UNLOAD`` scope and
    for default/merged procedure styles). ``progress`` (optional) is called
    ``progress(done, total)`` after each executed load control, ``memory_progress``
    ``(done, total)`` in octets while a control writes memory. ``security`` (KNX Data
    Secure tool key) secures every management APDU when set; ``None`` programs in the clear.

    A full download commissions a virgin device: if nothing answers at the device's
    address, the address is first written to the single device in programming mode, or
    with ``serial_number`` to the device with that serial number.

    ``ip_config`` holds the project's IP settings of an IP device; a full download writes them
    and returns the MAC address it read.

    ``tool_key`` is the device's Tool Key for a secured download: a device still using its FDSK
    gets it written (secure commissioning); see :func:`xknxeditor.download.download`.
    ``disable_security`` switches a device whose secure commissioning was deactivated to plain
    communication and gives it its ``factory_key`` (FDSK) back. ``interface_max_apdu_length`` (the connected interface's maximum)
    limits the frames. ``confirm_forget`` is asked before a DALI gateway would forget lamps or
    sensors the project does not know (see :func:`_ask_to_forget`).
    ``factory_image`` is the product's ``LoadedImage`` (see
    ``Device.factory_image``), ``second_application`` its second application program, loaded
    with the application (see ``Device.second_application``). ``access_key`` is the project's
    access key; ``in_programming_mode`` and ``waiting`` belong to an unload of everything, for
    which the user puts the device into programming mode (see
    :func:`xknxeditor.download.download`). ``route_couplers`` are the couplers between the
    interface and the device; the frames stay within what they pass, and ``coupler_answers``
    keeps what they told for the next operation. A device on a KNX RF line
    has the line's ``rf_domain_address``: a KNX RF USB interface gets it first, so it reaches the
    device (not without ``rf_interface_domain``: an interface on an RF line of another domain
    reaches it through the couplers), and a new device gets it with its individual address. The
    couplers on the way pass the frames (see :mod:`xknxeditor.download.communication_path`). A
    new KNX IP device addressed by serial number gets ``ip_domain_address`` (its routing
    multicast address, also with the backbone key), by system broadcast with
    ``ip_system_broadcast``. A device in programming mode gets the address before the one with
    ``serial_number``, unless ``serial_number_known`` or it is a new one that is not the
    project's secured device; ``confirm_serial_number`` is asked when the
    secured device in programming mode has another serial number, ``confirm_other_device`` when
    the device that answers at the address has another one than ``project_serial_number`` (an
    unload fails then without a question).
    """
    from xknxeditor.app.plugin_providers import prepared_for
    from xknxeditor.app.plugins.connection.usb import ensure_rf_domain_address

    prepared = prepared_for(
        device, group_communication, programming_exception=DeviceProgrammingError
    )
    if native_required and prepared is None:
        raise DeviceProgrammingError("Native configuration provider is unavailable")
    if prepared is not None:
        prepared.check_scope(scope, writing=True)
    interface_max_apdu_length = await _route_limited(
        xknx, route_couplers, interface_max_apdu_length, coupler_answers
    )
    # An RF interface on a domain of its own reaches the device through its coupler instead.
    if rf_domain_address is not None and rf_interface_domain:
        await ensure_rf_domain_address(xknx, rf_domain_address)
    with _forgetting_route_on_failure(route_couplers, coupler_answers):
        if scope in _PARAMETER_SCOPES:
            await _ask_to_forget(
                xknx, device, security, interface_max_apdu_length, confirm_forget
            )
        result = await download(
            xknx,
            _address(device),
            _application(device),
            master=master,
            image=prepared.image
            if prepared is not None
            else _image_for(device, group_communication, factory_image),
            prepared=prepared,
            scope=scope,
            commission=True,
            commission_serial_number=serial_number,
            commission_domain_address=rf_domain_address or ip_domain_address,
            commission_ip_system_broadcast=ip_system_broadcast,
            commission_serial_number_known=serial_number_known,
            confirm_serial_number=confirm_serial_number,
            project_serial_number=project_serial_number,
            confirm_other_device=confirm_other_device,
            progress=progress,
            security=security,
            tool_key=tool_key,
            ip_secure=ip_secure,
            disable_security=disable_security,
            factory_key=factory_key,
            routing_blocking=routing_blocking,
            confirm_full_download=confirm_full_download,
            ip_config=ip_config,
            memory_service_count=memory_service_count,
            interface_max_apdu_length=interface_max_apdu_length,
            application2=second_application,
            access_key=access_key,
            in_programming_mode=in_programming_mode,
            waiting=waiting,
            memory_progress=memory_progress,
            product_id=getattr(device, "hardware2program_ref", None),
            long_frame_lost=_forget_route(route_couplers, coupler_answers),
        )
    if prepared is not None and prepared.completion is not None:
        result = replace(
            result, binary_updates=prepared.completion(result.property_reads)
        )
    return result
