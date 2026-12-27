from __future__ import annotations

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import parse_application_xml
from xknxeditor.recover import RecoveredDevice, RecoveredParameters


def _application(app_id, count=1, *, sensors=None, modes=None):
    modules, uses = [], []
    layouts = [
        (
            "GRP",
            "DCA",
            1,
            [
                ("CC-ColourControlType", "1"),
                ("CC-RGBInputTypeU", "0"),
                ("CC-IsSlave", "1"),
                ("AssignMasterGroup", "5"),
                ("Description", "Recovered Parameter"),
            ],
        ),
        ("ECG", "DCE", 13, [("ColourControlType", "6")]),
    ]
    if sensors is not None:
        layouts += [
            (
                "MD",
                "DCM",
                2,
                [
                    ("WithBrightness", str(sensors)),
                    ("NumberofInstancesM1", "2"),
                    ("NumberofInstancesB1", "3"),
                    ("WithConstantLightControl", "2"),
                    ("CLBrightnessCorrectionType", "1"),
                    ("CurrentConsumption", "10"),
                ],
            ),
            ("GI", "DCG", 3, [("TypeOfInputSignal", "4")]),
        ]
    for channel in range(count):
        for kind, prefix, number, params in layouts:
            mid = f"{app_id}_MD-{len(modules) + 1}"
            module_name = f"Module{kind}" + (f"_CH{channel + 1}" if count == 2 else "")
            parameters = "".join(
                f'<Parameter Id="{mid}_P-{i}" Name="{prefix}1-{name}" Text="{name}" ParameterType="{app_id}_PT-{2 if name == "Description" else 1}" Value="{value}" />'
                for i, (name, value) in enumerate(params, 1)
            )
            refs = "".join(
                f'<ParameterRef Id="{mid}_P-{i}_R-{i}" RefId="{mid}_P-{i}" />'
                for i in range(1, len(params) + 1)
            )
            dynamic = "".join(
                f'<ParameterRefRef RefId="{mid}_P-{i}_R-{i}" />'
                for i in range(1, len(params) + 1)
            )
            modules.append(f'''<ModuleDef Id="{mid}" Name="{module_name}">
              <Arguments><Argument Id="{mid}_A-1" Name="NUMBER" Type="Numeric" /></Arguments>
              <Static><Parameters>{parameters}</Parameters><ParameterRefs>{refs}</ParameterRefs></Static>
              <Dynamic><ParameterBlock Id="{mid}_PB-1" Text="Settings">{dynamic}</ParameterBlock></Dynamic>
            </ModuleDef>''')
            uses.append(
                f'<Module Id="{mid}_M-1" RefId="{mid}"><NumericArg RefId="{mid}_A-1" Value="{number}" /></Module>'
            )
    extras = (
        [("DPB1-NumberOfButton", "2"), ("DPB1-NumberOfInstances", "3")]
        if sensors is not None
        else []
    )
    extras += (modes or {}).items()  # parameters of the time control templates
    extra_parameters = "".join(
        f'<Parameter Id="{app_id}_P-{i}" Name="{name}" Text="{name}" ParameterType="{app_id}_PT-1" Value="{value}" />'
        for i, (name, value) in enumerate(extras, 2)
    )
    extra_refs = "".join(
        f'<ParameterRef Id="{app_id}_P-{i}_R-{i}" RefId="{app_id}_P-{i}" />'
        for i in range(2, 2 + len(extras))
    )
    extra_dynamic = "".join(
        f'<ParameterRefRef RefId="{app_id}_P-{i}_R-{i}" />'
        for i in range(2, 2 + len(extras))
    )
    xml = f'''<KNX xmlns="http://knx.org/xml/project/20"><ManufacturerData>
      <Manufacturer RefId="{app_id.split("_")[0]}"><ApplicationPrograms>
      <ApplicationProgram Id="{app_id}" Name="DALI" ApplicationNumber="1" ApplicationVersion="1" ProgramType="ApplicationProgram" MaskVersion="MV-07B0" LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
        <Static><ParameterTypes><ParameterType Id="{app_id}_PT-1" Name="Byte"><TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0" maxInclusive="255" /></ParameterType><ParameterType Id="{app_id}_PT-2" Name="Description"><TypeText SizeInBit="480" /></ParameterType></ParameterTypes>
          <Parameters><Parameter Id="{app_id}_P-1" Name="DEV-Number_of_DaliChannels" Text="Channels" ParameterType="{app_id}_PT-1" Value="{count}" />{extra_parameters}</Parameters>
          <ParameterRefs><ParameterRef Id="{app_id}_P-1_R-1" RefId="{app_id}_P-1" />{extra_refs}</ParameterRefs>
        </Static><ModuleDefs>{"".join(modules)}</ModuleDefs>
        <Dynamic><ChannelIndependentBlock><ParameterBlock Id="{app_id}_PB-1" Text="Buttons">{extra_dynamic}</ParameterBlock>{"".join(uses)}</ChannelIndependentBlock></Dynamic>
      </ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>'''
    return parse_application_xml(xml.encode(), app_id.split("_")[0])[0]


def _recovered(app, capture):
    return RecoveredDevice(
        "1.1.50",
        app.id,
        0x1132,
        [],
        [],
        {},
        RecoveredParameters({}, []),
        addin_data=capture,
    )


def _project(tmp_path, monkeypatch, app):
    project = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "project.xknx")
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    return project
