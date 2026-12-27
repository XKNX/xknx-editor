from __future__ import annotations

from xknxeditor.download.image import DownloadImage, MemorySegment, ObjectMemorySegment
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.scope import DownloadScope
from xknxeditor.namespaces.intermediate.ld_ctrl_write_rel_mem_t import LdCtrlWriteRelMem

from .conftest import FakeDevice
from .group_communication_support import MAPPING
from .preflight_support import _application

_BASE = 0x4000


def _runner(
    device: FakeDevice,
    data: bytes,
    *,
    extended: bool = False,
    max_apdu_length: int = 15,
    apdu_overhead: int = 0,
) -> LoadProcedureRunner:
    programmer = DeviceProgrammer(
        device, max_apdu_length=max_apdu_length, apdu_overhead=apdu_overhead
    )
    programmer.extended_memory = extended
    control = LdCtrlWriteRelMem(obj_idx=4, offset=0, size=len(data), verify=True)
    image = DownloadImage(
        segments=(),
        properties=(),
        application_segments=(
            ObjectMemorySegment(4, MemorySegment(0, data, mask=b"\xff" * len(data))),
        ),
    )
    return LoadProcedureRunner(
        _application(control),
        image,
        programmer,
        controls=[control],
        object_types=MAPPING,
        scope=DownloadScope.PARAMETERS,
    )


def _device(
    data: bytes, base: int = _BASE, cls: type[FakeDevice] = FakeDevice
) -> FakeDevice:
    device = cls(dict(MAPPING), 0x07B0)
    device.table_references[4] = base
    device.memory.update({base + i: b for i, b in enumerate(data)})
    return device
