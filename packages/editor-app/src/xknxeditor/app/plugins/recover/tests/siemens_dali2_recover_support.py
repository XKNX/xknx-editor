from __future__ import annotations

import pytest

from xknxeditor.prod import parse_application_xml


def _varint(number):
    result = bytearray()
    while number > 127:
        result.append((number & 127) | 128)
        number >>= 7
    result.append(number)
    return bytes(result)


def _uint(field, number):
    return _varint(field << 3) + _varint(number)


def _bytes(field, data):
    return _varint((field << 3) | 2) + _varint(len(data)) + data


def _images():
    ecg = _uint(2, 7) + _uint(3, 0xABCDEF) + _bytes(5, b"\x06\x08") + _uint(6, 26)
    ecgs = _uint(1, 1) + _bytes(2, ecg)
    instance = _uint(1, 2) + _uint(2, 4) + _uint(3, 12)
    button = _uint(1, 3) + _uint(2, 1) + _uint(3, 1)
    sensor = (
        _uint(3, 0x123456)
        + _uint(4, 2)
        + _uint(5, 2)
        + _bytes(6, instance)
        + _bytes(6, button)
    )
    sensors = _uint(1, 17) + _bytes(2, sensor)
    return ecgs, sensors


class _Programmer:
    def __init__(self, count=1):
        self.reads = []
        self.pointers = {}
        self.memory = {}
        for line in range(count):
            for property_id, image in zip((55, 56), _images(), strict=True):
                address = 0x100 + line * 0x1000 + (property_id - 55) * 0x100
                self.pointers[16 + line, property_id] = address.to_bytes(4, "big")
                self.memory[address, 4] = len(image).to_bytes(4, "little")
                self.memory[address + 4, len(image)] = image

    async def read_property(self, object_index, property_id):
        self.reads.append(("property", object_index, property_id))
        return self.pointers[object_index, property_id]

    async def read_user_memory(self, address, size):
        self.reads.append(("user_memory", address, size))
        return self.memory[address, size]

    async def write_property(self, *args, **kwargs):
        pytest.fail("Recovery must not write to the bus")

    async def write_memory(self, *args, **kwargs):
        pytest.fail("Recovery must not write to the bus")


def _application(twin=False, *, sensor_prefix="BSens", version="30"):
    app_id = f"M-0001_A-9A1{'C' if twin else 'B'}-{version}-33CF"
    parameters = []
    refs = []
    for line in range(2 if twin else 1):
        for name, value in {
            "ShortAddress": 0,
            "Rnd": 0x123456,
            "ChannelIdx": 4,
            "InstanceNumber": 2,
        }.items():
            pid = f"{app_id}_P-{len(parameters) + 1}"
            parameters.append(
                f'<Parameter Id="{pid}" Name="DaliLine.{line}.{sensor_prefix}Mapping.0.{name}" Text="{name}" ParameterType="{app_id}_PT-1" Value="{value}" />'
            )
            refs.append(f'<ParameterRef Id="{pid}_R-1" RefId="{pid}" />')
    xml = f'''<KNX xmlns="http://knx.org/xml/project/20"><ManufacturerData>
      <Manufacturer RefId="M-0001"><ApplicationPrograms>
      <ApplicationProgram Id="{app_id}" Name="DALI-2" ApplicationNumber="39452" ApplicationVersion="{int(version, 16)}" ProgramType="ApplicationProgram" MaskVersion="MV-07B0" LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
        <Static><ParameterTypes><ParameterType Id="{app_id}_PT-1" Name="Number"><TypeNumber Type="unsignedInt" SizeInBit="32" minInclusive="0" maxInclusive="4294967295" /></ParameterType></ParameterTypes>
          <Parameters>{"".join(parameters)}</Parameters><ParameterRefs>{"".join(refs)}</ParameterRefs>
        </Static><Dynamic><ChannelIndependentBlock /></Dynamic>
      </ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>'''
    return parse_application_xml(xml.encode(), "M-0001")[0]
