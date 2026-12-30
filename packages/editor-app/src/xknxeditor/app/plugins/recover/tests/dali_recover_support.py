from __future__ import annotations

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.dali.properties import PropertyType as P
from xknxeditor.dali.properties import element_size_for, property_id_for
from xknxeditor.dali.structs import EcgProp, EcgStatic, TemplateProp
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
    # Parameters of the time control templates; pairs where two have the same name.
    extras += modes.items() if isinstance(modes, dict) else modes or ()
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


def _running(prefix: str) -> str | None:
    """What a gateway tells that runs the application ``prefix`` names, when it names a version:
    "M-0048_A-DA22-21" is told as 0048DA2221."""
    manufacturer, application = prefix.split("_A-")
    number, _, version = application.partition("-")
    return f"{manufacturer[2:]}{number}{version}" if version else None


class _Programmer:
    def __init__(
        self,
        profile,
        count=1,
        *,
        no_map=False,
        application: str | None = None,
    ):
        self.profile = profile
        self.reads = []
        self.tables = {}
        self.no_map = no_map
        # What the gateway runs.
        default_app = {
            "theben": "0048DA1121",
            "ipas": "00EFDA1122",
            "schneider": "0064731340",
            "schneider-1ch": "0064731240",
            "schneider-1ch-11": "0064731211",
            "theben-s": "0048DA2321" if count == 2 else "0048DA2221",
        }.get(profile.key, "0083015321")
        self.application = bytes.fromhex(
            default_app if application is None else application
        )
        for channel in range(count):
            base = profile.object_index_base + channel
            default = EcgProp(0, 0, 255, 255)
            props = {3: EcgProp(8, 8, 16, 12), 7: EcgProp(8, 2, 0, 2)}
            values = {
                P.EVG_PROP: b"".join(props.get(i, default).encode() for i in range(64)),
                P.EVG_STATUS: bytes(5 * 64),
                P.EVG_STATIC: EcgStatic(0xABCDEF, 10, 2700, 6500).encode() * 64,
                P.GROUP_DYN: bytes(6 * 16),
                P.GROUP_STATUS: bytes(element_size_for(P.GROUP_STATUS, profile) * 16),
                P.GROUP_FAILURE: bytes(6 * 16),
                P.SCENE_ASSIGN: bytes([7] * 16),
                P.SCENE_KNX_MAP: bytes(range(20, 36)),
                P.SCENE_GROUP_VALUE: bytes((0, 0, 255, 0x34, 0x12, 0, 0, 0))
                + bytes((1, 28, 51 + channel * 51, 1, 2, 3, 4, 0))
                + b"\xff" * 8,
                P.COLOUR_C_ASSIGN: b"\x01\x00" + bytes(8) + bytes(10 * 15),
                P.COLOUR_C_EVENT: TemplateProp(
                    0, 4, b"\xb8\x0b\x00\x00", 7, 31, 6, 30, 1, True
                ).encode()
                + b"\xff" * 10,
            }
            if profile.supports_extended_templates:
                values |= {
                    P.EFFECT_MODE: bytes([1] + [0] * 15),
                    P.EFFECT_STEP: bytes((0, 0, 255, 0x10, 0x0E, 0, 0, 0, 2, 7))
                    + b"\xff" * 10,
                    P.INPUT_TABLE: bytes(6 * 3)
                    + bytes.fromhex("123456036400")
                    + bytes(6 * 60),
                    P.INSTANCE_TABLE: bytes(8 * 100)
                    + bytes(
                        (
                            3,
                            4,
                            7,
                            10,
                            0,
                            1,
                            0x76,
                            0,
                            3,
                            1,
                            8,
                            1,
                            1,
                            0x11,
                            0x22,
                            0,
                            3,
                            2,
                            9,
                            8,
                            2,
                            0,
                            1,
                            0,
                        )
                    ),
                    P.INPUT_STATUS: bytes(5 * 103),
                    P.GTIN: (1234567890123).to_bytes(6, "big") * 128,
                    P.CONSTANT_LIGHT: bytes.fromhex("3300640055CC03E80320") * 8,
                    P.ECG_NAME: b"Gear".ljust(20, b"\0") * 64,
                    P.GROUP_NAME: b"Living".ljust(20, b"\0") * 16,
                    P.INPUT_NAME: b"Sensor".ljust(20, b"\0") * 8,
                }
            for prop, data in values.items():
                self.tables[base, property_id_for(prop, profile)] = (
                    element_size_for(prop, profile),
                    data,
                )

    def property_chunk_size(self, size):
        return min(15, 30 // size)

    async def locate_object(self, object_type):
        assert object_type == 3
        return 4

    async def read_property(self, object_index, property_id, *, count=1, start_index=1):
        self.reads.append((object_index, property_id, start_index, count))
        if object_index == 0 and property_id == 25:
            return bytes((4, 0, 1))
        if (object_index, property_id) == (4, 13):
            return self.application
        if property_id == P.SCENE_KNX_MAP and self.no_map:
            return b""
        size, data = self.tables[object_index, property_id]
        if start_index == 0:
            return (len(data) // size).to_bytes(2, "big")
        return data[(start_index - 1) * size : (start_index - 1 + count) * size]

    async def write_property(self, *args, **kwargs):
        pytest.fail("Recovery must not write to the bus")
