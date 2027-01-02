"""A decimal setting read back from a device is the same as the planned one in Compare Devices, and
Paste Configuration takes it over."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.device_diff import (
    DiffRow,
    diff_devices,
    snapshot_device,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.namespaces.intermediate.parameter_instance_ref_t import (
    ParameterInstanceRef,
)
from xknxeditor.prod.application import Application, parse_application_xml
from xknxeditor.recover.parameters import recover_parameters
from xknxeditor.recover.recover import seed_dynamic_ui

_APP = "M-00FA_A-0007-01-0000"
_REF = f"{_APP}_P-1_R-1"


def _application(encoding: str, low: str = "0", high: str = "100") -> Application:
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
<ApplicationProgram Id="{_APP}" ApplicationNumber="7" ApplicationVersion="1"
    ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Controller"
    LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
    DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
<Static>
<Code><AbsoluteSegment Id="{_APP}_AS-0000" Address="0" Size="4"><Data>AAAAAA==</Data></AbsoluteSegment></Code>
<ParameterTypes><ParameterType Id="{_APP}_PT-1" Name="Temperature">
<TypeFloat Encoding="{encoding}" minInclusive="{low}" maxInclusive="{high}" />
</ParameterType></ParameterTypes>
<Parameters><Parameter Id="{_APP}_P-1" Name="Setpoint" ParameterType="{_APP}_PT-1" Text="Setpoint" Value="1.0">
<Memory CodeSegment="{_APP}_AS-0000" Offset="0" BitOffset="0" /></Parameter></Parameters>
<ParameterRefs><ParameterRef Id="{_REF}" RefId="{_APP}_P-1" /></ParameterRefs>
</Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{_APP}_PB-1" Text="General">
<ParameterRefRef RefId="{_REF}" /></ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""
    return parse_application_xml(xml.encode(), "M-00FA")[0]


def _recovered(app: Application, planned: str) -> str:
    """The setting as it is read back from a device that was programmed with ``planned``."""
    ui = seed_dynamic_ui(app, {_REF: planned})
    assert ui is not None
    memory = {key: bytes(data) for key, data in ui.encode_to_memory().items()}
    recovered = recover_parameters(app, memory)
    assert recovered.complete
    return recovered.values[_REF]


def _compared(app: Application, planned: str, other: str) -> DiffRow:
    a, b = (
        snapshot_device(
            Device(
                node_id=1,
                name="Controller",
                app=app,
                individual_address="1.1.1",
                parameter_instance_refs=[
                    ParameterInstanceRef(ref_id=_REF, value=value)
                ],
            ),
            lambda _co: (),
            lambda _ga: "",
        )
        for value in (planned, other)
    )
    (row,) = diff_devices(a, b).parameters
    return row


@pytest.mark.parametrize(
    ("encoding", "planned"), [("DPT 9", "5.6"), ("IEEE-754 Single", "0.22")]
)
def test_the_planned_and_the_recovered_setting_are_the_same(
    encoding: str, planned: str
) -> None:
    app = _application(encoding)
    row = _compared(app, planned, _recovered(app, planned))
    assert row.kind == "same"
    assert row.a == row.b
    # Another number is still a change.
    assert _compared(app, planned, "5.7").kind == "changed"


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    yield service
    service.close()


@pytest.mark.parametrize(
    ("low", "high", "limit"),
    [("0", "1500", 1500), ("0", "100000", 100000), ("-99", "99", -99)],
)
def test_a_recovered_limit_is_pasted_onto_another_device(
    proj: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
    low: str,
    high: str,
    limit: float,
) -> None:
    app = _application("DPT 9", low, high)
    monkeypatch.setattr(proj, "_resolve_app", lambda *_args: app)
    monkeypatch.setattr(proj, "_application_source", lambda *_args: None)

    def add(value: str) -> int:
        node_id = proj.add_device("P-1", "HP-1", "Controller", app)
        assert node_id is not None
        device = proj.find_device_by_node_id(node_id)
        assert device is not None
        proj.edit_params(device, [(_REF, value)], mode="raw")
        return node_id

    source, target = add(_recovered(app, str(limit))), add("50")
    clip = proj.copy_device_config(source)
    assert clip is not None
    done, changed, _links = proj.paste_device_config(target, clip)
    assert (done, changed) == (True, 1)
    pasted = proj.find_device_by_node_id(target)
    assert pasted is not None
    value = pasted.get_param_value(_REF)
    assert value is not None
    assert float(value) == limit
