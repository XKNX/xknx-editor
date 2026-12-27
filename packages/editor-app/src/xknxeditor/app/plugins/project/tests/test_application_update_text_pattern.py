"""An application update into a version whose text parameters have a .NET ``Pattern``.

The pattern is checked as a .NET regular expression (``\\z`` is the end of the text): a value
that matches is taken over, one that does not keeps the new default.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.application_update import carry_values
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.catalog.core.hardware import ProgramSummary
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI

OLD = "M-00FA_A-0D06-01-0000"
NEW = "M-00FA_A-0D06-02-0000"
OLD_PROGRAM = "M-00FA_H-1-1_HP-0D06-01-0000"
NEW_PROGRAM = "M-00FA_H-1-1_HP-0D06-02-0000"
PATTERN = r"\A[A-Za-z0-9-]*\z"


def _xml(app: str, version: int) -> bytes:
    pattern = f' Pattern="{PATTERN}"' if version == 2 else ""
    parameters = "".join(
        f'<Parameter Id="{app}_P-{n}" Name="Text{n}" ParameterType="{app}_PT-Name"'
        f' Text="Text {n}" Value="">'
        f'<Memory CodeSegment="{app}_AS-0000" Offset="{(n - 1) * 20}" BitOffset="0" />'
        "</Parameter>"
        for n in (1, 2)
    )
    parameters += (
        f'<Parameter Id="{app}_P-3" Name="Logo" ParameterType="{app}_PT-Logo"'
        ' Text="Logo" Access="Read" Value="" />'
    )
    refs = "".join(
        f'<ParameterRef Id="{app}_P-{n}_R-{n}" RefId="{app}_P-{n}" />'
        for n in (1, 2, 3)
    )
    blocks = "".join(
        f'<ParameterRefRef RefId="{app}_P-{n}_R-{n}" />' for n in (1, 2, 3)
    )
    return f"""<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
<ApplicationProgram Id="{app}" ApplicationNumber="15" ApplicationVersion="{version}"
    ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Text pattern"
    LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
    DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
<Static>
<Code><AbsoluteSegment Id="{app}_AS-0000" Address="0" Size="40"><Data>{"A" * 52}AAAA</Data></AbsoluteSegment></Code>
<ParameterTypes>
<ParameterType Id="{app}_PT-Name" Name="Name"><TypeText SizeInBit="160"{pattern} /></ParameterType>
<ParameterType Id="{app}_PT-Logo" Name="Logo"><TypePicture RefId="M-00FA_BG-logo.png" /></ParameterType>
</ParameterTypes>
<Parameters>{parameters}</Parameters>
<ParameterRefs>{refs}</ParameterRefs>
</Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{app}_PB-1" Text="General">
{blocks}
</ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>""".encode()


def _application(app: str, version: int) -> Any:
    return parse_application_xml(_xml(app, version), "M-00FA")[0]


def _ref(app: str, n: int) -> str:
    return f"{app}_P-{n}_R-{n}"


def _project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, values: list[tuple[str, str]]
) -> ProjectService:
    """A project with a device of the old application holding ``values``, whose update target
    is the new one."""
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "p.xknx")
    assert project.add_device(
        "M-00FA_H-1-1_P-1", OLD_PROGRAM, "A", _application(OLD, 1)
    )
    (device,) = project.devices
    project.edit_params(device, values, mode="raw")
    new = _application(NEW, 2)
    monkeypatch.setattr(
        project,
        "local_update_target",
        lambda device: ProgramSummary(
            id=NEW_PROGRAM,
            hardware_id="M-00FA_H-1-1",
            application_id=NEW,
            application_name="Text pattern",
            application_number=15,
            application_version=2,
            registration_status="Registered",
        ),
    )
    catalog = project._catalog  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(
        catalog, "get_application", lambda app_id: new if app_id == NEW else None
    )
    return project


def test_the_update_checks_text_values_with_the_net_pattern(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(
        tmp_path, monkeypatch, [(_ref(OLD, 1), "Living-1"), (_ref(OLD, 2), "Living 1")]
    )
    (device,) = project.devices
    result = project.update_application(device)
    assert result is not None and result.new_version == 2
    (updated,) = project.devices
    assert updated.app is not None and updated.app.id == NEW
    # Matches the pattern: taken over. A space does not: the new default instead.
    assert updated.get_param_value(_ref(NEW, 1)) == "Living-1"
    assert updated.get_param_value(_ref(NEW, 2)) == ""
    project.close()


def test_a_picture_parameter_is_left_out_without_a_word(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The old device holds an (empty) value for the picture, as an imported project can.
    project = _project(
        tmp_path, monkeypatch, [(_ref(OLD, 1), "Living-1"), (_ref(OLD, 3), "")]
    )
    (device,) = project.devices
    warnings: list[str] = []
    logger = project._log  # pyright: ignore[reportPrivateUsage]
    assert logger is not None
    original = logger.warning
    monkeypatch.setattr(
        logger,
        "warning",
        lambda message, **payload: (
            warnings.append(message),
            original(message, **payload),
        ),
    )
    result = project.update_application(device)
    assert result is not None and result.dropped == 0
    assert warnings == []
    (updated,) = project.devices
    assert updated.get_param_value(_ref(NEW, 1)) == "Living-1"
    pid = project._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    (row,) = project._svc.devices(pid)  # pyright: ignore[reportPrivateUsage]
    assert _ref(NEW, 3) not in {p.ref_id for p in row.parameters}
    project.close()


def test_carry_values_skips_a_parameter_without_a_value() -> None:
    ui = DynamicUI(_application(NEW, 2).program)
    assert ui.holds_no_value(_ref(NEW, 3))
    assert not ui.holds_no_value(_ref(NEW, 1))
    refused: list[str] = []
    carried = carry_values(
        ui,
        [(_ref(NEW, 3), ""), (_ref(NEW, 1), "Kitchen")],
        {_ref(NEW, 3), _ref(NEW, 1)},
        refused=lambda ref, _value, _message: refused.append(ref),
    )
    assert refused == []
    assert carried.not_taken == set()
    assert carried.values == [(_ref(NEW, 1), "Kitchen")]
