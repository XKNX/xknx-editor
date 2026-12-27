from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.catalog.core.hardware import ProgramSummary
from xknxeditor.prod.application import parse_application_xml

OLD = "M-00FA_A-0D05-01-0000"
NEW = "M-00FA_A-0D05-02-0000"
OLD_PROGRAM = "M-00FA_H-1-1_HP-0D05-01-0000"
NEW_PROGRAM = "M-00FA_H-1-1_HP-0D05-02-0000"

_DEFAULTS = {
    1: ("0", "1"),  # Unchanged: a new default.
    2: ("3", "4"),  # No access: a new default.
    3: ("2", "2"),  # The same default.
    4: ("0", "1"),  # Stored: a new default.
    5: ("0", "0"),  # First (calculation input).
    6: ("0", "0"),  # Second (calculation input).
    7: ("1", "0"),  # Switch (calculation output): switched on by default before.
    8: ("1.5", "2.5"),  # A float.
}
_LISTED = (1, 2, 3, 4, 5, 6, 7, 8)
STORED = {4: "2", 5: "1"}


def _xml(app: str, version: int, order: tuple[int, ...]) -> bytes:
    new = version == 2

    def ref(n: int) -> str:
        access = ' Access="None"' if n == 2 else ""
        return (
            f'<ParameterRef Id="{app}_P-{n}_R-{n}" RefId="{app}_P-{n}"{access}'
            f' Value="{_DEFAULTS[n][new]}" />'
        )

    def parameter(n: int, kind: str) -> str:
        memory = (
            f'<Memory CodeSegment="{app}_AS-0000" Offset="{n - 1}" BitOffset="0" />'
            if kind == "Mode"
            else ""
        )
        return (
            f'<Parameter Id="{app}_P-{n}" Name="Parameter{n}" ParameterType="{app}_PT-{kind}"'
            f' Text="Parameter {n}" Value="0">{memory}</Parameter>'
        )

    kinds = {8: "Float"}
    blocks = "".join(
        f'<ParameterRefRef RefId="{app}_P-{n}_R-{n}" />' for n in _LISTED if n != 2
    )
    return f"""<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
<ApplicationProgram Id="{app}" ApplicationNumber="14" ApplicationVersion="{version}"
    ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Update defaults"
    LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
    DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
<Static>
<Code><AbsoluteSegment Id="{app}_AS-0000" Address="0" Size="7"><Data>AAAAAAAAAA==</Data></AbsoluteSegment></Code>
<ParameterTypes>
<ParameterType Id="{app}_PT-Mode" Name="Mode"><TypeRestriction Base="Value" SizeInBit="8">
<Enumeration Text="Off" Value="0" Id="{app}_PT-Mode_EN-0" />
<Enumeration Text="Memory" Value="1" Id="{app}_PT-Mode_EN-1" />
<Enumeration Text="Timed" Value="2" Id="{app}_PT-Mode_EN-2" />
<Enumeration Text="Three" Value="3" Id="{app}_PT-Mode_EN-3" />
<Enumeration Text="Four" Value="4" Id="{app}_PT-Mode_EN-4" />
</TypeRestriction></ParameterType>
<ParameterType Id="{app}_PT-Switch" Name="Switch"><TypeRestriction Base="Value" SizeInBit="8">
<Enumeration Text="Inactive" Value="0" Id="{app}_PT-Switch_EN-0" />
<Enumeration Text="Active" Value="1" Id="{app}_PT-Switch_EN-1" />
</TypeRestriction></ParameterType>
<ParameterType Id="{app}_PT-Float" Name="Float">
<TypeFloat Encoding="IEEE-754 Single" minInclusive="0" maxInclusive="10" /></ParameterType>
</ParameterTypes>
<Parameters>
{"".join(parameter(n, kinds.get(n, "Switch" if n == 7 else "Mode")) for n in _LISTED)}
</Parameters>
<ParameterRefs>
{"".join(ref(n) for n in order)}
</ParameterRefs>
<ParameterCalculations>
<ParameterCalculation Id="{app}_PC-1" Name="Timed" Language="JavaScript">
<LRTransformation>if (first == 2 || second == 2) {{ on = 1; }}</LRTransformation>
<RLTransformation>if (on == 1) {{ first = 2; second = 2; }}</RLTransformation>
<LParameters>
<ParameterRefRef RefId="{app}_P-5_R-5" AliasName="first" />
<ParameterRefRef RefId="{app}_P-6_R-6" AliasName="second" />
</LParameters>
<RParameters><ParameterRefRef RefId="{app}_P-7_R-7" AliasName="on" /></RParameters>
</ParameterCalculation>
</ParameterCalculations>
</Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{app}_PB-1" Text="General">
{blocks}
</ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>""".encode()


def ref(app: str, n: int) -> str:
    return f"{app}_P-{n}_R-{n}"


def application(app: str, version: int, order: tuple[int, ...] = _LISTED) -> Any:
    return parse_application_xml(_xml(app, version, order), "M-00FA")[0]


def target() -> ProgramSummary:
    return ProgramSummary(
        id=NEW_PROGRAM,
        hardware_id="M-00FA_H-1-1",
        application_id=NEW,
        application_name="Update defaults",
        application_number=14,
        application_version=2,
        registration_status="Registered",
    )


def project_with_device(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    project: ProjectService | None = None,
) -> ProjectService:
    """A project with a device of the old application holding ``STORED``, whose update target
    is the new one."""
    new = application(NEW, 2)
    if project is None:
        catalog = CatalogService(tmp_path / "c.xknxcatalog")
        project = ProjectService(catalog)
        project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "p.xknx")
    assert project.add_device("M-00FA_H-1-1_P-1", OLD_PROGRAM, "A", application(OLD, 1))
    (device,) = project.devices
    project.edit_params(
        device, [(ref(OLD, n), v) for n, v in STORED.items()], mode="raw"
    )
    monkeypatch.setattr(project, "local_update_target", lambda device: target())
    catalog = project._catalog  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(
        catalog, "get_application", lambda app_id: new if app_id == NEW else None
    )
    return project
