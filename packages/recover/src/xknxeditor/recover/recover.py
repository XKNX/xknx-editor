"""Orchestrate recovering a single device's configuration from the bus.

Ties the pieces together for one device whose application is already known
(identified via :mod:`.identify` and loaded from the catalog): read the group
communication tables, read the parameter memory, decode both, and return a
:class:`RecoveredDevice`. Adding it to a project is left to the caller (the editor's
recover plugin, ``xknxeditor.app.plugins.recover.service``). All bus access is read-only.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from xknx.exceptions import ManagementConnectionError, XKNXException
from xknx.telegram import IndividualAddress

from xknxeditor.download import (
    DEFAULT_MAX_APDU_LENGTH,
    DeviceProgrammer,
    apdu_restriction,
    negotiated_apdu_length,
)
from xknxeditor.download.errors import MemoryReadNotAnswered
from xknxeditor.download.programmer import (
    MEMORY_SERVICE_FALLBACKS,
    fallback_apdu_length,
)
from xknxeditor.download.session import connect

from .dossier import DeviceDossier, read_dossier, read_friendly_name
from .identify import AppId, is_bcu1_mask, read_application_id
from .native import NativeReadResult, ParameterReadResult
from .parameters import (
    ParameterDecoder,
    RecoveredParameters,
    RecoveryEffort,
    recover_parameters,
)
from .read_config import (
    PropertyTarget,
    SegmentReader,
    absent_properties,
    read_group_communication,
    read_object_indices,
    read_parameter_memory,
    read_property_values,
)
from .tables_decode import DecodedGroupObject, DecodedLink

if TYPE_CHECKING:
    from xknx import XKNX
    from xknx.telegram.address import IndividualAddressableType

    from xknxeditor.download.factory_image import FactoryImage
    from xknxeditor.prod import Application, MasterData
    from xknxeditor.prod.parser_v2.context import EvalMemo
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI
    from xknxeditor.prod.parser_v2.encode import TypedPropertyKey

# Recovery stages reported through the progress callback (see recover_device).
STAGE_GROUP_COMMUNICATION = "group_communication"
STAGE_PARAMETERS = "parameters"

# The length tried between the negotiated one and the shortest: what many TP couplers pass.
_LENGTH_IN_BETWEEN = fallback_apdu_length(MEMORY_SERVICE_FALLBACKS[0])

# Reads what a device keeps of a configuration of its own (a manufacturer's plug-in's,
# which its parameters do not hold) off it; what it returns, its caller decodes.
type NativeReader = Callable[[DeviceProgrammer], Awaitable[object]]
type AddinReader = Callable[[DeviceProgrammer], Awaitable[dict[str, dict[str, bytes]]]]
# Gives the values that what was read of a device's code segments (``{segment_id: bytes}``)
# tells beyond the field of each setting, e.g. a table in its memory of what is switched on.
type KnownValues = Callable[[Mapping[str, bytes]], Mapping[str, str]]


@dataclass(frozen=True, slots=True)
class RecoveredDevice:
    """A device's configuration as read back from the bus."""

    address: str
    application_id: str
    device_address: int | None
    group_addresses: list[int]
    links: list[DecodedLink]
    group_objects: dict[int, DecodedGroupObject]
    parameters: RecoveredParameters
    mask_version: int = 0
    dossier: DeviceDossier = field(default_factory=DeviceDossier)
    # Raw code-segment bytes read off the device, kept for a forensic snapshot.
    parameter_segments: dict[str, bytes] | None = None
    # com object number -> reference id, resolved from a UI seeded with the
    # recovered structural parameters (so module instances match the device).
    # ``None`` falls back to the application's default-state mapping.
    com_object_refs: dict[int, str] | None = None
    # The property values read off the device, kept with the segments to search again.
    property_values: dict[TypedPropertyKey, bytes] | None = None
    # The effort the parameters were searched with.
    effort: RecoveryEffort = RecoveryEffort.MEDIUM
    # The image the product's devices leave the factory with, kept to search again.
    factory_image: FactoryImage | None = None
    observed_app_id: AppId | None = None
    # What a ``native_read`` read off the device (see recover_device); None without one.
    native_image: object | None = None
    native_data: bytes | None = None
    addin_data: dict[str, dict[str, bytes]] = field(
        default_factory=dict[str, dict[str, bytes]]
    )
    # The index of each object of a type and occurrence the load procedure addresses by
    # type, as located on the device, kept to search again (see read_object_indices).
    object_indices: dict[tuple[int, int], int] = field(
        default_factory=dict[tuple[int, int], int]
    )
    # The parts of the configuration that could not be read (see read_config): nothing above
    # tells their values, and ``parameters.complete`` does not count them. A property the
    # device tells it does not have is none of them.
    unread: tuple[str, ...] = ()

    @property
    def read_natively(self) -> bool:
        """Whether a ``native_read`` read the whole configuration (see
        :class:`~xknxeditor.recover.native.NativeReadResult`): no segments or properties were
        read, and ``parameters`` only tells what was lost."""
        return self.native_data is not None or (
            self.native_image is not None
            and not self.parameter_segments
            and not self.property_values
            and not self.parameters.values
        )


def seed_dynamic_ui(
    application: Application,
    parameter_values: Mapping[str, str],
    project_code_page: str | None = None,
    *,
    module_instances: Sequence[tuple[str, str]] | None = None,
    evaluated: bool = False,
    eval_memo: EvalMemo | None = None,
) -> DynamicUI | None:
    """Build a dynamic UI evaluated with recovered parameter reference values.

    Seeding the reference values the device is programmed with (rather than the
    application defaults) makes the UI materialise the same module instances - and
    therefore the same runtime com object numbers - as the device. Seeding goes
    through the state constructor, not ``set_parameter_ref``, so inactive/conditional
    references are stored without the active-only check that would raise.

    A module-scoped override (``…_M-100_MI-1_P-…``) only routes into its module scope
    once that scope is materialised, so a first build discovers the module instances
    and a second build is seeded with them; without this the override is ignored and
    the map emits the default ref, which no longer matches the object the project
    persists once the override applies (links then resolve to nothing). Given the
    ``module_instances`` (``(instance id, module ref id)``, as
    :meth:`~xknxeditor.prod.parser_v2.dynamic.DynamicUI.get_module_instances` lists them)
    the first build is left out. Returns ``None`` when the application has no dynamic
    section. ``project_code_page`` as for
    :func:`~xknxeditor.recover.parameters.recover_parameters`.

    With ``evaluated`` the UI may come back evaluated already: when seeding with the module
    instances the first build found gives the state the first build started from (each value
    in the scope it was in; an instance it lists that holds no value is made by the evaluation
    that reaches it, and the root's instances are found by their ids, not their order), the
    second build would evaluate it alike, and the first one is returned instead.

    ``eval_memo``: what the nodes gave in evaluations of other UIs alike (see
    :class:`~xknxeditor.prod.parser_v2.context.EvalMemo`), for a search seeding many.
    """
    from xknxeditor.namespaces.intermediate.module_instance_t import ModuleInstance
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI

    # The evaluation tree depends on the program only: build it once, not per seeding.
    program, tree_builder, program_pin = application.resolved(pin=True)
    if program.dynamic is None:
        return None
    if module_instances is None:
        probe = DynamicUI(
            program,
            parameter_values=parameter_values,
            project_code_page=project_code_page,
            tree_builder=tree_builder,
            program_pin=program_pin,
        )
        probe.eval_memo = eval_memo
        layout = probe.state_layout() if evaluated else None
        module_instances = probe.get_module_instances()
        if not (module_instances and parameter_values):
            return probe
        seeded = DynamicUI(
            program,
            parameter_values=parameter_values,
            tree_builder=tree_builder,
            program_pin=program_pin,
            module_instances=[
                ModuleInstance(id=instance_id, ref_id=ref_id)
                for instance_id, ref_id in module_instances
            ],
            project_code_page=project_code_page,
        )
        seeded.eval_memo = eval_memo
        if layout is not None and DynamicUI.layouts_alike(
            layout, seeded.state_layout()
        ):
            return probe
        return seeded
    ui = DynamicUI(
        program,
        parameter_values=parameter_values,
        tree_builder=tree_builder,
        program_pin=program_pin,
        module_instances=[
            ModuleInstance(id=instance_id, ref_id=ref_id)
            for instance_id, ref_id in module_instances
        ],
        project_code_page=project_code_page,
    )
    ui.eval_memo = eval_memo
    return ui


def com_object_ref_by_number(
    application: Application, ui: DynamicUI | None = None
) -> dict[int, str]:
    """Map each com object number to a com object reference id in the application.

    Recovered links reference a com object by its number (as stored in the tables);
    a project links by com object reference id, so a consumer resolves the number
    through this map. The map is built from a RESOLVED dynamic UI so module
    instances contribute their runtime-offset numbers and instance-qualified
    reference ids - the same numbers the group communication tables carry. Pass a
    ``ui`` seeded with the recovered parameters (see :func:`seed_dynamic_ui`) so the
    module structure matches the device; without one the application defaults are
    used. When several references share a number the first seen wins.
    """
    if ui is None:
        ui = application.dynamic_ui()
    if ui is None:
        return {}
    from xknxeditor.prod.parser_v2.ui import UiComObject, UiParameterBlock, UiTab

    result: dict[int, str] = {}
    stack: list[object] = list(ui.ui())
    while stack:
        node = stack.pop()
        if isinstance(node, UiComObject):
            result.setdefault(node.number, node.ref_id)
        elif isinstance(node, UiTab | UiParameterBlock):
            stack.extend(node.children)
    # Fall back to the application's static com object references for numbers the
    # parameter-driven UI does not expose: a device can link objects that its
    # recoverable parameters no longer activate (optional channels on System B).
    # For the address/association tables only the number matters (group object flags
    # come from the device-read descriptors), so any reference of that number serves.
    from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer

    indexer = ApplicationIndexer(application.program)
    for ref_id, ref in indexer.com_object_refs.items():
        com_object = indexer.com_objects.get(ref.ref_id)
        if com_object is not None:
            result.setdefault(com_object.number, ref_id)
    return result


async def recover_device(
    programmer: DeviceProgrammer,
    application: Application,
    *,
    address: str,
    progress: Callable[[str], None] | None = None,
    project_code_page: str | None = None,
    reads_done: Callable[[], Awaitable[None]] | None = None,
    effort: RecoveryEffort = RecoveryEffort.MEDIUM,
    cancel: Callable[[], bool] | None = None,
    master: MasterData | None = None,
    factory_image: FactoryImage | None = None,
    native_read: NativeReader | None = None,
    addin_read: AddinReader | None = None,
    editable_parameter_refs: Collection[str] = (),
    parameter_candidates: Sequence[Mapping[str, str]] = (),
    segment_read: SegmentReader | None = None,
    known_values: KnownValues | None = None,
    parameter_decoder: ParameterDecoder | None = None,
    ip_device: bool = False,
) -> RecoveredDevice:
    """Read and decode one device's configuration over an open connection.

    ``application`` is the product application installed on the device (resolved
    from the catalog after identifying it). Reads the group communication tables
    and the parameter memory and decodes them. ``progress`` is called with the
    current stage (``STAGE_GROUP_COMMUNICATION``/``STAGE_PARAMETERS``) so a UI can
    show what the device read is doing. ``project_code_page`` as for
    :func:`~xknxeditor.recover.parameters.recover_parameters`. ``reads_done`` is awaited
    once everything is read, before the decoding (which takes seconds for a large
    application): the connection can be closed there, before the device closes it for
    being idle. ``effort``, ``cancel``, ``master`` and ``factory_image`` (the product's
    factory image) as for :func:`~xknxeditor.recover.parameters.recover_parameters`.
    ``native_read`` reads what a device of a manufacturer's plug-in keeps of that
    plug-in's configuration (its result is the device's ``native_image``). Read-only.
    ``parameter_decoder`` reconstructs parameters from those captures, as for
    :func:`~xknxeditor.recover.parameters.recover_parameters`.
    ``addin_read`` reads supplemental project attachments, kept in ``addin_data``
    and in recovery snapshots. Both callbacks finish before the connection closes.
    ``segment_read`` reads the code segments in a way of the application's own (see
    :func:`~xknxeditor.recover.read_config.read_parameter_memory`); ``known_values`` gives the
    values they tell beyond the field of each setting, which the search starts from and keeps
    (see :func:`~xknxeditor.recover.parameters.recover_parameters`). The friendly name of an
    ``ip_device`` (hardware with KNXnet/IP) is read into the dossier, last: a device that fails
    it keeps everything read before.
    """
    mask_version = await programmer.read_device_descriptor()
    # A BCU 1 has no Device Object: waiting for its missing answers outlasts the
    # connection, which the device then closes.
    dossier = (
        DeviceDossier()
        if is_bcu1_mask(mask_version)
        else await read_dossier(programmer)
    )
    if progress is not None:
        progress(STAGE_GROUP_COMMUNICATION)
    native_image = await native_read(programmer) if native_read is not None else None
    native_data: bytes | None = None
    unread: list[str] = []
    if isinstance(native_image, NativeReadResult):
        group_communication = native_image.communication
        parameters = RecoveredParameters(
            {}, list(native_image.losses), lossy=list(native_image.losses)
        )
        parameter_segments: dict[str, bytes] = {}
        property_values: dict[TypedPropertyKey, bytes] = {}
        object_indices: dict[tuple[int, int], int] = {}
        com_object_refs: dict[int, str] = {}
        native_data = native_image.snapshot
        native_image = native_image.image
        addin_data = await addin_read(programmer) if addin_read is not None else {}
        if ip_device:
            dossier = replace(
                dossier, friendly_name=await read_friendly_name(programmer)
            )
        if reads_done is not None:
            await reads_done()
    else:
        group_communication = await read_group_communication(programmer, application)
        if progress is not None:
            progress(STAGE_PARAMETERS)
        parameter_segments = await read_parameter_memory(
            programmer,
            application,
            read_segment=segment_read,
            unread=unread,
            master=master,
        )
        refused: dict[str, PropertyTarget] = {}
        property_values = await read_property_values(
            programmer, application, unread=unread, refused=refused
        )
        if isinstance(native_image, ParameterReadResult):
            property_values.update(native_image.properties)
            native_image = None
        # Only properties read can be told apart by the objects they are in.
        object_indices = (
            await read_object_indices(programmer, application, master)
            if property_values
            else {}
        )
        addin_data = await addin_read(programmer) if addin_read is not None else {}
        absent = await absent_properties(programmer, refused)
        unread = [name for name in unread if name not in absent]
        if ip_device:
            dossier = replace(
                dossier, friendly_name=await read_friendly_name(programmer)
            )
        if reads_done is not None:
            await reads_done()
        # Decoding takes seconds for a large application: off the event loop, which keeps the
        # connection to the interface answered meanwhile.
        parameters, com_object_refs = await asyncio.to_thread(
            _decode_configuration,
            application,
            group_communication.links,
            group_communication.group_objects,
            parameter_segments,
            property_values,
            project_code_page,
            effort,
            cancel,
            master,
            factory_image,
            editable_parameter_refs,
            parameter_candidates,
            known_values,
            object_indices,
            parameter_decoder=parameter_decoder,
        )
    return RecoveredDevice(
        address=address,
        application_id=application.id,
        device_address=group_communication.device_address,
        group_addresses=group_communication.group_addresses,
        links=group_communication.links,
        group_objects=group_communication.group_objects,
        parameters=parameters,
        mask_version=mask_version,
        dossier=dossier,
        parameter_segments=parameter_segments,
        com_object_refs=com_object_refs,
        property_values=dict(property_values),
        effort=effort,
        factory_image=factory_image,
        object_indices=object_indices,
        native_image=native_image,
        native_data=native_data,
        addin_data=addin_data,
        unread=(*group_communication.unread, *unread),
    )


def search_again(
    device: RecoveredDevice,
    application: Application,
    effort: RecoveryEffort,
    project_code_page: str | None = None,
    cancel: Callable[[], bool] | None = None,
    master: MasterData | None = None,
    editable_parameter_refs: Collection[str] = (),
    parameter_candidates: Sequence[Mapping[str, str]] = (),
    known_values: KnownValues | None = None,
    parameter_decoder: ParameterDecoder | None = None,
) -> RecoveredDevice:
    """``device`` with its parameters searched again in what was read off it, with
    ``effort`` (e.g. more for a device whose result still differs from it, see
    :attr:`~xknxeditor.recover.parameters.RecoveredParameters.complete`). Needs no bus;
    takes as long as the effort allows. ``project_code_page``, ``cancel`` and ``master``
    as for :func:`~xknxeditor.recover.parameters.recover_parameters`; the factory image is
    the one ``device`` was read with; ``known_values`` as for :func:`recover_device`. A
    device read natively holds no parameters to search in: it keeps its result."""
    if device.read_natively:
        return replace(device, effort=effort)
    parameters, com_object_refs = _decode_configuration(
        application,
        device.links,
        device.group_objects,
        device.parameter_segments or {},
        device.property_values or {},
        project_code_page,
        effort,
        cancel,
        master,
        device.factory_image,
        editable_parameter_refs,
        parameter_candidates,
        known_values,
        device.object_indices,
        parameter_decoder=parameter_decoder,
    )
    return replace(
        device, parameters=parameters, com_object_refs=com_object_refs, effort=effort
    )


def _decode_configuration(
    application: Application,
    links: Sequence[DecodedLink],
    group_objects: Mapping[int, DecodedGroupObject],
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes],
    project_code_page: str | None,
    effort: RecoveryEffort,
    cancel: Callable[[], bool] | None = None,
    master: MasterData | None = None,
    factory_image: FactoryImage | None = None,
    editable_parameter_refs: Collection[str] = (),
    parameter_candidates: Sequence[Mapping[str, str]] = (),
    known_values: KnownValues | None = None,
    object_indices: Mapping[tuple[int, int], int] | None = None,
    parameter_decoder: ParameterDecoder | None = None,
) -> tuple[RecoveredParameters, dict[int, str]]:
    """The parameters read off a device, and the reference of each group object number."""
    linked = {link.group_object_number for link in links}
    parameters = recover_parameters(
        application,
        parameter_segments,
        property_values,
        project_code_page,
        linked_objects=linked,
        object_sizes={
            number: group_object.object_size
            for number, group_object in group_objects.items()
            if group_object.object_size is not None
        },
        effort=effort,
        cancel=cancel,
        master=master,
        factory_image=factory_image,
        editable_parameter_refs=editable_parameter_refs,
        parameter_candidates=parameter_candidates,
        known_values=known_values(parameter_segments) if known_values else None,
        object_indices=object_indices,
        parameter_decoder=parameter_decoder,
    )
    # Resolve com object numbers against a UI seeded with the recovered parameters,
    # so module instances (and their runtime numbers) match the device rather than
    # the application defaults.
    seeded_ui = seed_dynamic_ui(application, parameters.values, project_code_page)
    return parameters, com_object_ref_by_number(application, seeded_ui)


def _application_for_bcu1(application: Application) -> bool:
    """Whether ``application`` is one for a BCU 1 (mask 001xh)."""
    program = getattr(application, "program", None)
    mask_version = getattr(program, "mask_version", None)
    if not isinstance(mask_version, str):
        return False
    try:
        return is_bcu1_mask(int(mask_version.removeprefix("MV-")[:4], 16))
    except ValueError:
        return False


async def identify_device_at(
    xknx: XKNX, address: IndividualAddressableType
) -> AppId | None:
    """Open a connection to ``address``, read its application id, and close it.

    Returns ``None`` for an unprogrammed device (no application id). ``xknx`` has
    to be started. Read-only.
    """
    target = IndividualAddress(address)
    connection = await connect(xknx, target)
    try:
        programmer = DeviceProgrammer(connection)
        # The mask version picks the way the id is read: a BCU 1 has no properties.
        mask_version = await programmer.read_device_descriptor()
        return await read_application_id(programmer, mask_version=mask_version)
    finally:
        with contextlib.suppress(ManagementConnectionError, XKNXException):
            await xknx.management.disconnect(target)


async def recover_device_at(
    xknx: XKNX,
    address: IndividualAddressableType,
    application: Application,
    *,
    negotiate_apdu: bool = True,
    interface_max_apdu_length: int | None = None,
    over_couplers: bool = False,
    got_through: Callable[[int], None] | None = None,
    progress: Callable[[str], None] | None = None,
    attempts: int = 3,
    retry_delay: float = 1.5,
    project_code_page: str | None = None,
    effort: RecoveryEffort = RecoveryEffort.MEDIUM,
    cancel: Callable[[], bool] | None = None,
    master: MasterData | None = None,
    factory_image: FactoryImage | None = None,
    native_read: NativeReader | None = None,
    addin_read: AddinReader | None = None,
    editable_parameter_refs: Collection[str] = (),
    parameter_candidates: Sequence[Mapping[str, str]] = (),
    segment_read: SegmentReader | None = None,
    known_values: KnownValues | None = None,
    parameter_decoder: ParameterDecoder | None = None,
    ip_device: bool = False,
) -> RecoveredDevice:
    """Open a connection to ``address``, recover the device, and close it again.

    ``xknx`` has to be started. When ``negotiate_apdu`` is set the device's maximum
    APDU length is read first so reads use larger, fewer telegrams, capped at
    ``interface_max_apdu_length`` (the connecting interface's maximum): a device behind
    a tunnelling-v1 interface may advertise longer frames than the interface can carry,
    and those frames are dropped. ``progress`` reports the current read stage.
    ``project_code_page``, ``effort``, ``cancel``, ``master`` and ``factory_image`` as for
    :func:`~xknxeditor.recover.parameters.recover_parameters`, ``native_read``,
    ``segment_read``, ``known_values`` and ``ip_device`` as for :func:`recover_device`.
    Read-only.

    A transient transport failure (the KNXnet/IP tunnel dropping the point-to-point
    connection under sustained load - a ``DisconnectRequest``, a missing ACK, or a
    timeout that a table read did not tolerate) reconnects and retries the whole
    device up to ``attempts`` times, so one bus hiccup does not fail a device on a
    large scan. A retry falls back to the mandatory 15-octet APDU, which every
    device and interface can carry: a device whose longer frames the interface drops
    then still recovers, just more slowly. With ``over_couplers`` (there are couplers on
    the way, and one may pass less than it told) the first retry after longer frames than
    55 octets takes 55, and there is one attempt more, so that as many as without it take
    15. ``got_through`` gets the APDU length of a retry that succeeded: 55 after longer
    frames had failed, 15 only when 55 had failed after these too, as one failure may be a
    mere disturbance. The last error is raised if every attempt fails.
    """
    target = IndividualAddress(address)
    last_exc: Exception | None = None
    connected = False
    negotiated: int | None = None
    tried_in_between = False

    async def disconnect() -> None:
        nonlocal connected
        if connected:
            connected = False
            with contextlib.suppress(ManagementConnectionError, XKNXException):
                await xknx.management.disconnect(target)

    attempts = max(attempts, 1)
    attempt = 0
    while attempt < attempts:
        try:
            connection = await connect(xknx, target)
            connected = True
            programmer = DeviceProgrammer(connection)
            # A BCU 1 has no property to negotiate with and the classic 15 octets only:
            # waiting for its missing answer outlasts the connection.
            if negotiate_apdu and not _application_for_bcu1(application):
                if attempt == 0:
                    with contextlib.suppress(XKNXException):
                        device_max = await programmer.read_max_apdu_length()
                        programmer.max_apdu_length = negotiated_apdu_length(
                            device_max, interface_max_apdu_length
                        )
                        programmer.apdu_restricted_by = apdu_restriction(
                            device_max, interface_max_apdu_length
                        )
                        negotiated = programmer.max_apdu_length
                elif (
                    over_couplers
                    and attempt == 1
                    and negotiated is not None
                    and negotiated > _LENGTH_IN_BETWEEN
                ):
                    programmer.max_apdu_length = _LENGTH_IN_BETWEEN
                    tried_in_between = True
                    attempts += 1
                else:
                    # An earlier attempt failed: drop to the mandatory 15 octets in case a
                    # longer frame the interface could not deliver was the cause.
                    programmer.max_apdu_length = DEFAULT_MAX_APDU_LENGTH
            recovered = await recover_device(
                programmer,
                application,
                address=str(target),
                progress=progress,
                project_code_page=project_code_page,
                # Closed before the decoding: idle meanwhile, the device would close it
                # itself, and closing it afterwards fails.
                reads_done=disconnect,
                effort=effort,
                cancel=cancel,
                master=master,
                factory_image=factory_image,
                native_read=native_read,
                addin_read=addin_read,
                editable_parameter_refs=editable_parameter_refs,
                parameter_candidates=parameter_candidates,
                segment_read=segment_read,
                known_values=known_values,
                parameter_decoder=parameter_decoder,
                ip_device=ip_device,
            )
            if tried_in_between and got_through:
                got_through(programmer.max_apdu_length)
            return recovered
        except (ManagementConnectionError, XKNXException, MemoryReadNotAnswered) as exc:
            # Transport hiccup, or a long read the interface dropped (raised as
            # MemoryReadNotAnswered, which is not an XKNXException): reconnect and retry,
            # the next attempt at the 15-octet fallback.
            last_exc = exc
        finally:
            await disconnect()
        attempt += 1
        if attempt < attempts:
            await asyncio.sleep(retry_delay)
    assert last_exc is not None
    raise last_exc
