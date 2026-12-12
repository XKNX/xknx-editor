"""Plan one read for several catalog layouts, then compare them without a connection."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from xknx.exceptions import ManagementConnectionError, XKNXException

from xknxeditor.download.errors import (
    LoadStateError,
    MemoryReadNotAnswered,
    VerificationError,
)

from .capture import (
    DiscoveryStopped,
    ImageReader,
    MissingRead,
    ReadImage,
    Region,
    merge_ranges,
)
from .dossier import DeviceDossier, read_dossier
from .errors import RecoverError
from .identify import is_bcu1_mask, read_application_id
from .parameters import RecoveredParameters, RecoveryEffort
from .read_config import (
    WHOLE_PROPERTY,
    PropertyPlan,
    RawGroupCommunication,
    parameter_properties,
    parameter_ranges,
    read_group_communication,
    read_properties,
)
from .recover import (
    STAGE_GROUP_COMMUNICATION,
    STAGE_PARAMETERS,
    RecoveredDevice,
    read_device_at,
    search_again,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence

    from xknx import XKNX

    from xknxeditor.download import DeviceProgrammer
    from xknxeditor.download.factory_image import FactoryImage
    from xknxeditor.prod import Application, MasterData
    from xknxeditor.prod.parser_v2.encode import TypedPropertyKey

    from .identify import AppId


@dataclass(frozen=True, slots=True)
class Layout:
    """The application and product-specific inputs to the parameter search."""

    application: Application
    factory_image: FactoryImage | None = None
    editable_parameter_refs: Collection[str] = ()
    parameter_candidates: Sequence[Mapping[str, str]] = ()


@dataclass(frozen=True, slots=True)
class CandidateResult:
    device: RecoveredDevice | None = None
    missing_bytes: int = 0
    missing_properties: int = 0
    error: str | None = None

    @property
    def comparable(self) -> bool:
        device = self.device
        return bool(
            device is not None
            and device.parameters.compared
            and (
                device.parameter_segments
                or device.property_values
                or device.links
                or any(obj.object_size for obj in device.group_objects.values())
            )
            and not self.missing_bytes
            and not self.missing_properties
        )

    @property
    def fit(self) -> tuple[int, int, int]:
        """Only compare differences for layouts with evidence. Equal fits stay tied."""
        if self.device is None:
            return (3, 0, 0)
        if not self.comparable:
            return (2, self.missing_properties, self.missing_bytes)
        params = self.device.parameters
        return (
            int(not params.complete),
            params.differing_objects,
            params.differing_bytes,
        )


@dataclass(slots=True)
class _Plan:
    group: RawGroupCommunication
    properties: PropertyPlan
    segments: dict[str, Region] = field(default_factory=dict[str, Region])
    missing_bytes: int = 0


def _table_reservations(application: Application) -> set[str]:
    """Table-only segments reserve capacity, not parameter data.

    The table reader already follows the actual counts. A System B table can
    reserve 64 KiB with only a few records allocated. Keep the segment when
    any parameter or union, even in a module, shares its storage.
    """
    from xknxeditor.namespaces.intermediate.memory_parameter_t import MemoryParameter
    from xknxeditor.namespaces.intermediate.memory_union_t import MemoryUnion
    from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer

    static = application.program.static
    tables = {
        table.code_segment
        for table in (
            static.address_table,
            static.association_table,
            static.com_object_table,
        )
        if table is not None and table.code_segment is not None
    }
    if not tables:
        return tables
    index = ApplicationIndexer(application.program)
    for section in (static, *(module.static for module in index.module_defs.values())):
        if section.parameters is None:
            continue
        for item in section.parameters.choice:
            if isinstance(item.choice, MemoryParameter | MemoryUnion):
                tables.discard(item.choice.code_segment)
    return tables


async def _plan(reader: ImageReader, application: Application) -> _Plan:
    # Counts, table pointers and object occurrences are only known after the first reads.
    # Run the existing table decoders against the shared image, including their mask rules.
    group = await read_group_communication(reader, application)
    plan = _Plan(group, await parameter_properties(reader, application))
    reserved = _table_reservations(application)
    for segment_id, segment in parameter_ranges(application).items():
        if segment_id in reserved:
            continue
        try:
            start = await segment.resolve(reader)
        except ManagementConnectionError:
            raise
        except (LoadStateError, VerificationError, XKNXException, MissingRead):
            plan.missing_bytes += segment.size
            continue
        plan.segments[segment_id] = Region(segment.user, start, start + segment.size)
    return plan


async def _capture(reader: ImageReader, plans: Sequence[_Plan]) -> None:
    regions = [region for plan in plans for region in plan.segments.values()]
    for region in merge_ranges(regions):
        try:
            await reader.read_memory(
                region.start, region.end - region.start, user=region.user
            )
        except ManagementConnectionError:
            raise
        except (LoadStateError, VerificationError, XKNXException):
            # A device may refuse a merged read crossing the end of one allocation.
            # Recover the smaller, requested ranges independently where possible.
            for part in sorted(set(regions)):
                if (
                    part.user != region.user
                    or not (region.start <= part.start < region.end)
                    or part == region
                ):
                    continue
                try:
                    await reader.read_memory(
                        part.start, part.end - part.start, user=part.user
                    )
                except ManagementConnectionError:
                    raise
                except (LoadStateError, VerificationError, XKNXException):
                    continue
    # Request the longest prefix for each property. Array elements are cached separately
    # so the shorter layouts see only their own slice, even with a different frame size.
    combined: PropertyPlan = {}
    for plan in plans:
        for key, (target, size) in plan.properties.items():
            if key not in combined or size > combined[key][1]:
                combined[key] = (target, size)
    await read_properties(reader, combined)


async def _materialize(
    reader: ImageReader,
    plan: _Plan,
    layout: Layout,
    *,
    address: str,
    app_id: AppId,
    mask_version: int,
    dossier: DeviceDossier,
) -> CandidateResult:
    segments: dict[str, bytes] = {}
    missing = plan.missing_bytes
    for segment_id, region in plan.segments.items():
        gaps = sum(
            end - start
            for start, end, chunk in reader.image.parts(region)
            if chunk is None
        )
        if gaps:
            missing += gaps
        else:
            segments[segment_id] = await reader.read_memory(
                region.start, region.end - region.start, user=region.user
            )
    # A new layout can require one more property than the snapshot holds. Keep
    # the other properties and report the gap, including missing array elements.
    properties: dict[TypedPropertyKey, bytes] = {}
    unread = 0
    for key, (target, size) in plan.properties.items():
        try:
            values = await read_properties(reader, {key: (target, size)})
        except MissingRead:
            unread += 1
            continue
        properties.update(values)
        if key not in values or (size != WHOLE_PROPERTY and len(values[key]) < size):
            unread += 1
    group = plan.group
    return CandidateResult(
        RecoveredDevice(
            address=address,
            application_id=layout.application.id,
            observed_app_id=app_id,
            mask_version=mask_version,
            dossier=dossier,
            device_address=group.device_address,
            group_addresses=group.group_addresses,
            links=group.links,
            group_objects=group.group_objects,
            parameters=RecoveredParameters({}, []),
            parameter_segments=segments,
            property_values=properties,
            factory_image=layout.factory_image,
            read_image=reader.image,
        ),
        missing,
        unread,
    )


async def discover(
    layouts: Sequence[Layout],
    *,
    address: str,
    app_id: AppId,
    mask_version: int,
    xknx: XKNX | None = None,
    image: ReadImage | None = None,
    dossier: DeviceDossier | None = None,
    interface_max_apdu_length: int | None = None,
    effort: RecoveryEffort = RecoveryEffort.MEDIUM,
    project_code_page: str | None = None,
    master: MasterData | None = None,
    cancel: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
) -> list[CandidateResult]:
    """Results in input order. Without a bus, replay only the supplied image."""

    def check_stop() -> None:
        if cancel and cancel():
            raise DiscoveryStopped

    async def plans_for(reader: ImageReader) -> list[_Plan | CandidateResult]:
        plans: list[_Plan | CandidateResult] = []
        if progress:
            progress(STAGE_GROUP_COMMUNICATION)
        for layout in layouts:
            check_stop()
            try:
                plans.append(await _plan(reader, layout.application))
            except (ManagementConnectionError, MemoryReadNotAnswered, DiscoveryStopped):
                raise
            except Exception as exc:
                plans.append(CandidateResult(error=str(exc) or type(exc).__name__))
        return plans

    async def read(
        programmer: DeviceProgrammer, disconnect: Callable[[], Awaitable[None]]
    ) -> tuple[ReadImage, DeviceDossier, list[_Plan | CandidateResult]]:
        check_stop()
        if await programmer.read_device_descriptor() != mask_version:
            raise RecoverError("device mask changed since the scan")
        if await read_application_id(programmer, mask_version=mask_version) != app_id:
            raise RecoverError(
                "application identity changed or unavailable since the scan"
            )
        identity = (
            DeviceDossier()
            if is_bcu1_mask(mask_version)
            else await read_dossier(programmer)
        )
        reader = ImageReader(ReadImage(), programmer, cancel)
        plans = await plans_for(reader)
        if progress:
            progress(STAGE_PARAMETERS)
        await _capture(reader, [plan for plan in plans if isinstance(plan, _Plan)])
        await disconnect()
        return reader.image, identity, plans

    if not layouts:
        return []
    if xknx is not None:
        image, dossier, plans = await read_device_at(
            xknx,
            address,
            read,
            negotiate_apdu=not is_bcu1_mask(mask_version),
            interface_max_apdu_length=interface_max_apdu_length,
        )
    elif image is not None:
        plans = await plans_for(ImageReader(image))
    else:
        raise ValueError("discovery needs a connection or a read image")

    # Decoding is deliberately separate from capture. No candidate can make a bus
    # request while another is being evaluated, or keep the connection open.
    offline = ImageReader(image)
    results: list[CandidateResult] = []
    for layout, plan in zip(layouts, plans, strict=True):
        check_stop()
        if isinstance(plan, CandidateResult):
            results.append(plan)
            continue
        try:
            result = await _materialize(
                offline,
                plan,
                layout,
                address=address,
                app_id=app_id,
                mask_version=mask_version,
                dossier=dossier or DeviceDossier(),
            )
            device = result.device
            assert device is not None
            for level in dict.fromkeys((RecoveryEffort.FAST, effort)):
                check_stop()
                device = await asyncio.to_thread(
                    search_again,
                    device,
                    layout.application,
                    level,
                    project_code_page,
                    cancel,
                    master,
                    layout.editable_parameter_refs,
                    layout.parameter_candidates,
                )
                if (
                    device.parameters.complete
                    or result.missing_bytes
                    or result.missing_properties
                ):
                    break
            results.append(replace(result, device=device))
        except DiscoveryStopped:
            raise
        except Exception as exc:
            results.append(CandidateResult(error=str(exc) or type(exc).__name__))
    check_stop()
    return results
