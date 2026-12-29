"""Compare Devices and Project Diff name the channel of a parameter where a device has several
channels made from the same module, and a value of a channel that is switched off is compared."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client

from xknxeditor.app.plugins.project.project_diff import HIDDEN_SETTINGS
from xknxeditor.app.plugins.project.tests import (
    application_update_loads_support as products,
)

_APP = products._application_id(1, 1)  # pyright: ignore[reportPrivateUsage]
_SWITCH = f"{_APP}_P-1_R-1"
# The channels: two instances of a repeated module, two modules of their own, and one that is
# only there while the switch is on.
_ONE, _TWO, _THREE, _FOUR, _OFF = (
    f"{_APP}_MD-1_{instance}_P-1_R-1"
    for instance in ("M-1_MI-1", "M-1_MI-2", "M-2_MI-1", "M-3_MI-1", "M-4_MI-1")
)


def _application_xml(number: int, version: int, _replaces: str) -> str:
    app = products._application_id(number, version)  # pyright: ignore[reportPrivateUsage]

    def module(n: int) -> str:
        return f'<Module Id="{app}_MD-1_M-{n}" RefId="{app}_MD-1" Name="Channel" />'

    return products._manufacturer(  # pyright: ignore[reportPrivateUsage]
        f"""<ApplicationPrograms><ApplicationProgram Id="{app}" ApplicationNumber="{number}"
    ApplicationVersion="{version}" ProgramType="ApplicationProgram"
    MaskVersion="MV-07B0" Name="Values" LoadProcedureStyle="MergedProcedure"
    PeiType="0" DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false"
    MinEtsVersion="5.0">
<Static><Code /><ParameterTypes><ParameterType Id="{app}_PT-1" Name="T1">
<TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="100" />
</ParameterType></ParameterTypes>
<Parameters><Parameter Id="{app}_P-1" Name="Switch" ParameterType="{app}_PT-1"
 Text="Switch" Value="0" /></Parameters>
<ParameterRefs><ParameterRef Id="{app}_P-1_R-1" RefId="{app}_P-1" /></ParameterRefs></Static>
<ModuleDefs><ModuleDef Id="{app}_MD-1" Name="Channel"><Static>
<Parameters><Parameter Id="{app}_MD-1_P-1" Name="Level" ParameterType="{app}_PT-1"
 Text="Level" Value="10" /></Parameters>
<ParameterRefs><ParameterRef Id="{app}_MD-1_P-1_R-1" RefId="{app}_MD-1_P-1" /></ParameterRefs>
</Static><Dynamic><Channel Id="{app}_MD-1_CH-1" Name="Channel" Number="1" Text="Channel">
<ParameterBlock Id="{app}_MD-1_PB-1" Text="Channel">
<ParameterRefRef RefId="{app}_MD-1_P-1_R-1" /></ParameterBlock></Channel></Dynamic>
</ModuleDef></ModuleDefs>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{app}_PB-1" Text="General">
<ParameterRefRef RefId="{app}_P-1_R-1" /></ParameterBlock></ChannelIndependentBlock>
<Repeat Id="{app}_X-1" Name="Channels" Count="2">{module(1)}</Repeat>{module(2)}{module(3)}
<choose ParamRefId="{app}_P-1_R-1"><when test="1">{module(4)}</when></choose></Dynamic>
</ApplicationProgram></ApplicationPrograms>"""
    )


class _Bench:
    def __init__(self, tmp_path: Path) -> None:
        self.ctx = _build_ctx(tmp_path)
        self.new = tmp_path / "new.xknx"
        catalog = self.ctx.api.catalog
        catalog.import_knxprod(
            products._write_product(tmp_path / "product.knxprod")  # pyright: ignore[reportPrivateUsage]
        )
        self.project: Any = self.ctx.api.project
        self.project.new(tmp_path / "p.xknx")
        first = self.project.add_device(
            "M-00FA_H-1-1_P-1",
            products._program_id(1, 1, 1),  # pyright: ignore[reportPrivateUsage]
            "Device",
            catalog.get_application(_APP),
        )
        assert first is not None
        self.a = first
        (self.b,) = self.project.clone_device(first)

    def set(self, ref: str, value: str) -> None:
        self.project.set_param(self.project.find_device_by_node_id(self.b), ref, value)

    def go_on_in_a_copy(self) -> Path:
        """Returns the project that stays as it is now."""
        before = self.project.working_path
        assert self.project.save_as(self.new) is not None
        return before


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Bench]:
    monkeypatch.setattr(products, "_application_xml", _application_xml)
    bench = _Bench(tmp_path)
    yield bench
    bench.project.close()


async def test_each_line_names_its_channel(bench: _Bench) -> None:
    before = bench.go_on_in_a_copy()
    for ref in (_ONE, _TWO, _THREE, _FOUR):
        bench.set(ref, "20")
    async with Client(build_server(bench.ctx)) as client:
        devices = await _data(
            client, "project_compare_devices", node_id_a=bench.a, node_id_b=bench.b
        )
        projects = await _data(client, "project_compare_projects", path=str(before))
    (device,) = projects["devices"]
    for rows in (devices["parameters"], device["parameters"]):
        assert [r["label"] for r in rows] == [
            "Channel 1 (1) > Channel > Level",
            "Channel 2 > Channel > Level",
            "Channel 1 (2) > Channel > Level",
            "Channel 1 (3) > Channel > Level",
        ]


@pytest.mark.parametrize(("value", "same"), [("10", True), ("20", False)])
async def test_a_value_only_one_project_stores_for_a_channel(
    bench: _Bench, value: str, same: bool
) -> None:
    before = bench.go_on_in_a_copy()
    bench.set(_FOUR, "30")
    bench.set(_FOUR, value)
    async with Client(build_server(bench.ctx)) as client:
        told = await _data(client, "project_compare_projects", path=str(before))
    assert len(told["devices"]) == (0 if same else 1)


@pytest.mark.parametrize(("value", "same"), [("10", True), ("20", False)])
async def test_a_value_of_a_channel_that_is_switched_off(
    bench: _Bench, value: str, same: bool
) -> None:
    """Both projects have the channel's instance, and only one a value for it."""
    bench.set(_SWITCH, "1")
    before = bench.go_on_in_a_copy()
    core, pid = bench.project._svc, bench.project._pid
    for path in (before, bench.new):
        bench.project.close()
        bench.project.open(path)
        core, pid = bench.project._svc, bench.project._pid
        # As an import stores it, with the instance still listed.
        core.set_parameter(pid, bench.b, _SWITCH, "0")
    core.set_parameter(pid, bench.b, _OFF, value)
    (row,) = [r for r in core.devices(pid, with_contents=True) if r.id == bench.b]
    assert any("_M-4_" in mi.instance_id for mi in row.module_instances)
    async with Client(build_server(bench.ctx)) as client:
        told = await _data(client, "project_compare_projects", path=str(before))
    assert [d["detail"] for d in told["devices"]] == ([] if same else [HIDDEN_SETTINGS])
