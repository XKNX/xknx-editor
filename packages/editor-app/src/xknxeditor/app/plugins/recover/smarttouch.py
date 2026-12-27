"""Reading a Busch-Jaeger (or ABB) touch panel back: its function table tells which pages and module
instances are switched on (settings the device keeps no copy of), so only their blocks are
read; added to a project, the device gets the configuration tool's navigation data."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from xknxeditor.app.plugins.project.smarttouch import is_panel_application
from xknxeditor.vendor.smarttouch.recover import (
    Plan,
    editable_refs,
    gate_values,
    plan,
    read_ranges,
    table_size,
)

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.download import DeviceProgrammer
    from xknxeditor.prod import Application
    from xknxeditor.recover import RecoveredDevice
    from xknxeditor.recover.read_config import SegmentReader
    from xknxeditor.recover.recover import KnownValues


def _plan(application: Application) -> Plan | None:
    if not is_panel_application(application.id):
        return None
    return plan(application.program)


def supports(application: Application) -> bool:
    return _plan(application) is not None


def editable_parameter_refs(application: Application) -> frozenset[str]:
    """The hidden settings the configuration writes, read from the memory."""
    if _plan(application) is None:
        return frozenset()
    return editable_refs(application.program)


def known_values(application: Application) -> KnownValues | None:
    """What gives the gates of the panel from the code segments read off it."""
    found = _plan(application)
    if found is None:
        return None

    def values(segments: Mapping[str, bytes]) -> Mapping[str, str]:
        data = segments.get(found.segment)
        return gate_values(found, data) if data is not None else {}

    return values


def segment_reader(application: Application) -> SegmentReader | None:
    """What reads the panel's code segments: of the one with the function table its table, what
    lies before the first block and the blocks switched on, the rest as a download of the
    defaults writes it (which is what a download writes for every block switched off); a segment
    without parameters is left out."""
    found = _plan(application)
    if found is None:
        return None
    defaults: dict[str, bytes] = {}

    async def read(
        programmer: DeviceProgrammer, segment_id: str, address: int, size: int
    ) -> bytes | None:
        if segment_id not in found.segments:
            return None
        if segment_id != found.segment:
            return await programmer.read_memory(address, size)
        if not defaults:
            ui = application.dynamic_ui()
            defaults.update(ui.encode_to_memory() if ui is not None else {})
        default = defaults.get(segment_id, b"")
        head = await programmer.read_memory(address + found.table, 2)
        count = int.from_bytes(head, "big")
        end = found.table + table_size(count)
        if not count or len(default) != size or end > size:
            return await programmer.read_memory(address, size)
        table = head + await programmer.read_memory(
            address + found.table + len(head), end - found.table - len(head)
        )
        ranges = read_ranges(found, table, default)
        if ranges is None:
            return await programmer.read_memory(address, size)
        data = bytearray(default)
        data[found.table : end] = table
        for start, stop in ranges:
            data[start:stop] = await programmer.read_memory(
                address + start, stop - start
            )
        return bytes(data)

    return read


def apply_recovered(
    project: ProjectService, device_id: int, recovered: RecoveredDevice
) -> None:
    """Give a panel added with the recovered parameters its navigation data."""
    project.sync_binary_data(device_id, recovered.parameters.values)
