from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.namespaces.intermediate.application_program_t import ApplicationProgram
from xknxeditor.prod import parse_application_xml


class MadeUpCatalog(CatalogService):
    """Also has the applications the tests make up, so that a project still finds them when
    it builds its devices again."""

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.made_up: dict[str, ApplicationProgram] = {}

    def get_application(self, application_id: str) -> ApplicationProgram | None:
        return self.made_up.get(application_id) or super().get_application(
            application_id
        )


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    service = ProjectService(MadeUpCatalog(tmp_path / "catalog.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "project.xknx")
    try:
        yield service
    finally:
        service.close()


def add_device(
    project: ProjectService,
    app_id: str,
    modules: dict[int, dict[str, str]] | None = None,
    *,
    group_object: bool = False,
    address: int = 5,
    pages: int = 1,
    top_params: dict[str, str] | None = None,
) -> int:
    # DCA profiles are selected by application ID. Reuse a small application
    # for the device and keep all symbol data in the real project store.
    fixture = (
        Path(__file__).resolve().parents[8]
        / "packages/prod/tests/fixtures/calculations_application.xml"
    )
    xml = fixture.read_text(encoding="utf-8").replace("M-00FA_A-0001-01-0000", app_id)
    if top_params:
        xml = xml.replace(
            "</ParameterTypes>",
            f'<ParameterType Id="{app_id}_PT-L" Name="L">'
            '<TypeNumber SizeInBit="16" Type="unsignedInt" minInclusive="0" maxInclusive="1440" />'
            "</ParameterType></ParameterTypes>",
        )
        t_params = t_refs = t_controls = ""
        for suffix, value in top_params.items():
            ref = f"{app_id}_{suffix}"
            param = ref.split("_R-")[0]
            kind = "L" if value.isdigit() else "T"
            t_params += (
                f'<Parameter Id="{param}" Name="{suffix}" Text="{suffix}" '
                f'ParameterType="{app_id}_PT-{kind}" Value="{value}" />'
            )
            t_refs += f'<ParameterRef Id="{ref}" RefId="{param}" />'
            t_controls += f'<ParameterRefRef RefId="{ref}" />'
        xml = (
            xml.replace("</Parameters>", t_params + "</Parameters>", 1)
            .replace("</ParameterRefs>", t_refs + "</ParameterRefs>", 1)
            .replace(
                "</ChannelIndependentBlock>",
                f'<ParameterBlock Id="{app_id}_PB-TOP" Text="Top">'
                f"{t_controls}</ParameterBlock></ChannelIndependentBlock>",
                1,
            )
        )
    for module, fields in (modules or {}).items():
        mid = f"{app_id}_MD-{module}"
        params = refs = controls = ""
        for suffix, value in fields.items():
            ref = f"{mid}_{suffix}"
            param = ref.split("_R-")[0]
            kind = "N" if value.isdigit() else "T"
            params += (
                f'<Parameter Id="{param}" Name="{suffix}" Text="{suffix}" '
                f'ParameterType="{app_id}_PT-{kind}" Value="{value}" />'
            )
            refs += f'<ParameterRef Id="{ref}" RefId="{param}" />'
            controls += f'<ParameterRefRef RefId="{ref}" />'
        definition = f"""
            <ModuleDef Id="{mid}" Name="Module {module}">
              <Static><Parameters>{params}</Parameters><ParameterRefs>{refs}</ParameterRefs></Static>
              <Dynamic><ParameterBlock Id="{mid}_PB-1" Text="Page">{controls}</ParameterBlock></Dynamic>
            </ModuleDef>"""
        xml = xml.replace("</ModuleDefs>", definition + "</ModuleDefs>")
        instance = f'<Module Id="{mid}_M-{module}" RefId="{mid}" Name="M{module}" />'
        if module == 3 and pages > 1:
            instance = (
                f'<Repeat Id="{app_id}_X-1" Name="Pages" Count="{pages}">'
                f"{instance}</Repeat>"
            )
        xml = xml.replace(
            "</ChannelIndependentBlock>", instance + "</ChannelIndependentBlock>"
        )
    if group_object:
        co = f"{app_id}_O-1"
        xml = xml.replace(
            "<ParameterCalculations>",
            f'<ComObjectTable><ComObject Id="{co}" Name="Switch" Text="Switch" '
            'Number="1" FunctionText="" ObjectSize="1 Bit" ReadFlag="Disabled" '
            'WriteFlag="Enabled" CommunicationFlag="Enabled" TransmitFlag="Enabled" '
            'UpdateFlag="Disabled" ReadOnInitFlag="Disabled" /></ComObjectTable>'
            f'<ComObjectRefs><ComObjectRef Id="{co}_R-1" RefId="{co}" />'
            "</ComObjectRefs><ParameterCalculations>",
            1,
        ).replace(
            f'<Module Id="{app_id}_MD-1_M-1"',
            f'<ParameterBlock Id="{app_id}_PB-9" Text="Objects">'
            f'<ComObjectRefRef RefId="{co}_R-1" /></ParameterBlock>'
            f'<Module Id="{app_id}_MD-1_M-1"',
            1,
        )
    app = parse_application_xml(xml.replace("M-00FA", "M-0083").encode(), "M-0083")[0]
    return add_application_device(project, app, address)


def add_application_device(
    project: ProjectService, app: ApplicationProgram, address: int = 5
) -> int:
    assert isinstance(project._catalog, MadeUpCatalog)
    project._catalog.made_up[app.id] = app
    node = project.add_device("P-1", f"HP-{app.id}", "MDT", app, address=address)
    assert node is not None
    return node
