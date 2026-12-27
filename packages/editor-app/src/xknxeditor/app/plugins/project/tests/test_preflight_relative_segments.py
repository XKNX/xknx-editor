"""A preview classes the octets of a relative segment (System B) by the parameters there: the
device decides where the segment lies, the product only names its object and the offset in it."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from packages.download.tests.conftest import FakeDevice
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.programming import (
    PreflightClassification,
    classify_preflight,
    parameter_driven_bits,
    runtime_managed_addresses,
)
from xknxeditor.download.image import build_image
from xknxeditor.download.preflight import PreflightReport
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.namespaces.intermediate.ld_ctrl_write_rel_mem_t import (
    LdCtrlWriteRelMem,
)
from xknxeditor.prod.application import parse_application_xml

_APP = "M-00FA_A-0001-01-0000"
_FIXTURE = Path("packages/prod/tests/fixtures/calculations_application.xml")
# Where the device placed the relative memory of the objects 4 and 5, and the offset the
# segment of each starts at there.
_BASES = {4: 0x4000, 5: 0x5000}
_OFFSETS = {4: 0, 5: 4}
_SIZE = 22


def _application(
    *,
    access: str = "",
    ref_access: str = "",
    shared: bool = False,
    data: bool = True,
) -> Any:
    """An application with a relative segment for each of the objects 4 and 5: a number
    (default 5, two octets) at offset 0 of object 4's, a text (default "n=1") at offset 2 of
    object 5's. ``access`` is an attribute of the number, ``ref_access`` of its reference. With
    ``shared`` the number starts in the middle of octet 12, whose first half ends another
    number (default 4). The segments have Data (a zero), so that a download writes them whole,
    or none (``data``)."""
    root = next(p for p in Path(__file__).resolve().parents if (p / _FIXTURE).exists())
    xml = (root / _FIXTURE).read_text(encoding="utf-8")
    segments = "".join(
        f'<RelativeSegment Id="{_APP}_RS-0{index}-00000" Offset="{offset}" Size="{_SIZE}" '
        f'LoadStateMachine="{index}">{"<Data>AA==</Data>" if data else ""}'
        "</RelativeSegment>"
        for index, offset in _OFFSETS.items()
    )
    xml = xml.replace("<Static>", f"<Static><Code>{segments}</Code>", 1)
    places = [(5, 4, 12 if shared else 0, access), (6, 5, 2, "")]
    if shared:
        places.append((4, 4, 10, ""))
    for number, index, offset, extra in places:
        start = xml.index(f'<Parameter Id="{_APP}_P-{number}"')
        end = xml.index("/>", start)
        memory = (
            f'<Memory CodeSegment="{_APP}_RS-0{index}-00000" Offset="{offset}" '
            f'BitOffset="{4 if shared and index == 4 else 0}" />'
        )
        xml = f"{xml[:end]} {extra}>{memory}</Parameter>{xml[end + 2 :]}"
    reference = f'<ParameterRef Id="{_APP}_P-5_R-5"'
    assert xml.count(reference) == 1
    xml = xml.replace(reference, f"{reference} {ref_access}")
    return parse_application_xml(xml.encode(), "M-00FA")[0]


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx")
    yield proj
    proj.close()


async def _preview(
    project: ProjectService, app: Any, changed: dict[int, int]
) -> tuple[Device, PreflightReport]:
    """Preview the application on a device that already holds it, but for the octets
    ``changed`` (by the address in the device)."""
    node_id = project.add_device("P-1", "HP-1", "A", app, address=5)
    assert node_id is not None
    device = project.find_device_by_node_id(node_id)
    assert device is not None and device.app is not None
    image = build_image(device.app, ui=device.dynamic_ui)
    types = {0: 0, 1: 1, 2: 2, 3: 9, 4: 3, 5: 4}
    bus = FakeDevice(dict(types), 0x07B0)
    for segment in image.application_segments:
        base = _BASES[segment.object_index]
        bus.table_references[segment.object_index] = base
        start = base + segment.memory.address
        bus.memory.update({start + i: b for i, b in enumerate(segment.memory.data)})
    bus.memory.update(changed)
    controls: list[object] = [
        LdCtrlWriteRelMem(obj_idx=index, offset=offset, size=_SIZE, verify=True)
        for index, offset in _OFFSETS.items()
    ]
    runner = LoadProcedureRunner(
        device.app,
        image,
        DeviceProgrammer(bus),
        controls=controls,
        object_types=types,
    )
    return device, await runner.preflight()


def _classes(device: Device, report: PreflightReport) -> PreflightClassification:
    return classify_preflight(
        report, runtime_managed_addresses(device), parameter_driven_bits(device)
    )


async def test_a_changed_parameter_is_configuration(project: ProjectService) -> None:
    # The number's low octet: 5 in the project, 7 in the device.
    device, report = await _preview(project, _application(), {0x4001: 7})

    classes = _classes(device, report)

    assert (classes.config_bytes, classes.default_bytes) == (1, 0)
    assert classes.actionable


async def test_an_octet_without_a_parameter_is_a_default(
    project: ProjectService,
) -> None:
    device, report = await _preview(project, _application(), {0x400A: 0xFF})

    classes = _classes(device, report)

    assert (classes.config_bytes, classes.default_bytes) == (0, 1)


async def test_an_octet_without_a_parameter_is_left_out_in_a_segment_without_data(
    project: ProjectService,
) -> None:
    # A download writes only the parameters there, so another value is no difference.
    app = _application(data=False)
    device, report = await _preview(project, app, {0x400A: 0xFF, 0x4001: 7})

    classes = _classes(device, report)

    assert (classes.config_bytes, classes.default_bytes) == (1, 0)


async def test_the_parameters_of_another_object_do_not_count(
    project: ProjectService,
) -> None:
    # At offset 6 of object 5's memory (2 of its segment) is the text, at that of object 4's
    # nothing.
    device, report = await _preview(
        project, _application(), {0x4006: 0xFF, 0x5006: 0x21}
    )

    classes = _classes(device, report)

    assert (classes.config_bytes, classes.default_bytes) == (1, 1)


async def test_a_parameter_nobody_can_set_is_the_devices(
    project: ProjectService,
) -> None:
    # As the download detection octet of the Schneider MTN6730-0002, which the device clears.
    app = _application(access='Access="None"')
    device, report = await _preview(project, app, {0x4001: 0})

    classes = _classes(device, report)

    assert (classes.config_bytes, classes.runtime_bytes) == (0, 1)


async def test_a_reference_can_make_a_parameter_settable(
    project: ProjectService,
) -> None:
    # As the reset time of the Schneider MTN6730-0002: no access of its own, but its
    # reference shows it for editing.
    app = _application(access='Access="None"', ref_access='Access="ReadWrite"')
    device, report = await _preview(project, app, {0x4001: 7})

    classes = _classes(device, report)

    assert (classes.config_bytes, classes.runtime_bytes) == (1, 0)


async def test_an_octet_shared_with_a_setting_is_no_octet_of_the_device(
    project: ProjectService,
) -> None:
    app = _application(access='Access="None"', shared=True)
    # The first half of octet 12 is the setting's: 4 in the project, 5 in the device.
    device, report = await _preview(project, app, {0x400C: 0x50})

    classes = _classes(device, report)

    assert (classes.config_bytes, classes.runtime_bytes) == (1, 0)
