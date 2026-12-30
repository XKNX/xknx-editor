"""Simulated devices of each kind the reading of a configuration tells apart, answering the
real programmer on the level of its telegrams, and disturbed at one of them.

A device answers reads only: any other telegram fails the test, so nothing is ever written.
"""

from __future__ import annotations

import asyncio
import functools
import json
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from xknx.exceptions import ManagementConnectionError, ManagementConnectionTimeout
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import (
    APCI,
    DeviceDescriptorRead,
    DeviceDescriptorResponse,
    MemoryRead,
    MemoryResponse,
    PropertyDescriptionRead,
    PropertyDescriptionResponse,
    PropertyValueRead,
    PropertyValueResponse,
    UserMemoryRead,
    UserMemoryResponse,
)

from xknxeditor.download.data_secure import SecureProgrammingError
from xknxeditor.prod.application import Application, parse_application_xml

APP = "M-00FA_A-00E1-01-0000"
TABLES = f"{APP}_AS-TABLES"
PARAMETERS = f"{APP}_AS-PARAMETERS"
USER = f"{APP}_AS-USER"
RELATIVE = f"{APP}_RS-04-00000"
PROPERTY = (4, None, 201, 0)
PROPERTY_VALUE = bytes.fromhex("21222324")

_SOURCE = IndividualAddress("1.1.1")
_RECORDING = (
    Path(__file__).parents[2] / "download" / "tests" / "fixtures" / "wire_capture.json"
)


class Fault(StrEnum):
    # The device answers none of the repetitions of one telegram.
    NO_ANSWER = "no answer"
    # The device answers one telegram with fewer octets than asked for.
    TOO_FEW_OCTETS = "too few octets"
    # The device refuses what a telegram asks for, from then on.
    ACCESS_DENIED = "access denied"
    # The device does not take the Tool Key: no secured telegram is answered.
    WRONG_KEY = "wrong key"
    # The connection is lost.
    LOST = "connection lost"


@dataclass
class Contents:
    """What a kind of device holds, and the product data it is read with."""

    application: Application | None
    descriptor: int
    memory: dict[int, bytes]
    user_memory: dict[int, bytes] = field(default_factory=dict[int, bytes])
    # (object index, property id) -> (octets per element, elements)
    properties: dict[tuple[int, int], tuple[int, bytes]] = field(
        default_factory=dict[tuple[int, int], tuple[int, bytes]]
    )


class Device:
    """Holds ``contents``; its telegram number ``step`` (from 1) meets ``fault``, or is never
    answered with ``hold`` (``held`` tells when it came)."""

    def __init__(
        self,
        contents: Contents,
        step: int | None = None,
        fault: Fault | None = None,
        *,
        hold: bool = False,
    ) -> None:
        self.contents = contents
        self.requests: list[APCI] = []
        self.held = asyncio.Event()
        self._step, self._fault, self._hold = step, fault, hold
        self.disturbed: APCI | None = None

    async def send_data(self, payload: APCI, wait_for_ack: bool = True) -> None:
        raise AssertionError(f"not a read: {payload}")

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        self.requests.append(payload)
        response = self._answer(payload)
        if len(self.requests) == self._step:
            self.disturbed = payload
            if self._hold:
                self.held.set()
                await asyncio.Event().wait()
            if self._fault is Fault.TOO_FEW_OCTETS:
                response = _shortened(response)
        if self.disturbed is not None:
            if self._fault is Fault.LOST:
                raise ManagementConnectionError("the connection was closed")
            if self._fault is Fault.WRONG_KEY:
                raise SecureProgrammingError("the device does not take the key")
            if self._fault is Fault.NO_ANSWER and payload == self.disturbed:
                raise ManagementConnectionTimeout("no response received")
            if self._fault is Fault.ACCESS_DENIED and _same_resource(
                payload, self.disturbed
            ):
                response = _refused(response)
        return Telegram(destination_address=_SOURCE, payload=response)

    def _answer(self, payload: APCI) -> APCI:
        if isinstance(payload, DeviceDescriptorRead):
            return DeviceDescriptorResponse(
                descriptor=0, value=self.contents.descriptor
            )
        if isinstance(payload, MemoryRead):
            data = _octets(self.contents.memory, payload.address, payload.count)
            return MemoryResponse(address=payload.address, data=data)
        if isinstance(payload, UserMemoryRead):
            data = _octets(self.contents.user_memory, payload.address, payload.count)
            return UserMemoryResponse(address=payload.address, data=data)
        if isinstance(payload, PropertyDescriptionRead):
            key = (payload.object_index, payload.property_id)
            width, _ = self.contents.properties.get(key, (0, b""))
            return PropertyDescriptionResponse(
                object_index=payload.object_index,
                property_id=payload.property_id,
                type_=16 + width if width else 0,
                # Room for more elements than the property has.
                max_count=100 if width else 0,
            )
        if isinstance(payload, PropertyValueRead):
            return self._property(payload)
        raise AssertionError(f"not a read: {payload}")

    def _property(self, payload: PropertyValueRead) -> PropertyValueResponse:
        key = (payload.object_index, payload.property_id)
        width, elements = self.contents.properties.get(key, (0, b""))
        if not width:
            data = b""
        elif payload.start_index == 0:
            data = (len(elements) // width).to_bytes(2, "big")
        else:
            start = (payload.start_index - 1) * width
            data = elements[start : start + payload.count * width]
            if len(data) < payload.count * width:
                data = b""
        return PropertyValueResponse(
            object_index=payload.object_index,
            property_id=payload.property_id,
            count=payload.count if data else 0,
            start_index=payload.start_index,
            data=data,
        )


def _octets(memory: dict[int, bytes], address: int, count: int) -> bytes:
    """The octets from ``address`` on, as far as a block of ``memory`` holds them."""
    for start, data in memory.items():
        if start <= address < start + len(data):
            return data[address - start : address - start + count]
    return b""


def _shortened(response: APCI) -> APCI:
    if isinstance(response, MemoryResponse) and len(response.data) > 1:
        return MemoryResponse(address=response.address, data=response.data[:-1])
    if isinstance(response, UserMemoryResponse) and len(response.data) > 1:
        return UserMemoryResponse(address=response.address, data=response.data[:-1])
    if isinstance(response, PropertyValueResponse) and response.data:
        return PropertyValueResponse(
            object_index=response.object_index,
            property_id=response.property_id,
            count=response.count,
            start_index=response.start_index,
            data=response.data[:-1],
        )
    return response


def _refused(response: APCI) -> APCI:
    if isinstance(response, MemoryResponse):
        return MemoryResponse(address=response.address, data=b"")
    if isinstance(response, UserMemoryResponse):
        return UserMemoryResponse(address=response.address, data=b"")
    if isinstance(response, PropertyDescriptionResponse):
        return PropertyDescriptionResponse(
            object_index=response.object_index, property_id=response.property_id
        )
    if isinstance(response, PropertyValueResponse):
        return PropertyValueResponse(
            object_index=response.object_index,
            property_id=response.property_id,
            count=0,
            start_index=response.start_index,
            data=b"",
        )
    return response


def _same_resource(payload: APCI, refused: APCI) -> bool:
    if type(payload) is not type(refused):
        return False
    if isinstance(payload, MemoryRead | UserMemoryRead):
        assert isinstance(refused, MemoryRead | UserMemoryRead)
        return refused.address <= payload.address < refused.address + refused.count
    if isinstance(payload, PropertyValueRead | PropertyDescriptionRead):
        assert isinstance(refused, PropertyValueRead | PropertyDescriptionRead)
        return (payload.object_index, payload.property_id) == (
            refused.object_index,
            refused.property_id,
        )
    return True


# --- the kinds of devices ------------------------------------------------------


def _application(
    mask: str,
    *,
    code: str,
    tables: str = "",
    objects: tuple[int, ...] = (),
    memory_parameter: str | None = None,
    procedure: str = "",
    style: str | None = None,
    modules: str = "",
    shown: bool = False,
) -> Application:
    """An application with the group objects ``objects`` (1 bit each), one parameter in the
    code segment ``memory_parameter`` and one in each octet of the property ``PROPERTY``.
    Its load procedure is its own with a ``procedure``, else merged into the mask's, or of
    the ``style`` given; ``modules`` are its module definitions. With ``shown`` it has a
    dynamic section showing all of them, so their values are recovered."""
    style = style or ("ProductProcedure" if procedure else "MergedProcedure")
    com_objects = "".join(
        f"""<ComObject Id="{APP}_O-{n}" Name="O{n}" Text="O{n}" Number="{n}"
          FunctionText="" ObjectSize="1 Bit" Priority="Low" ReadFlag="Enabled"
          WriteFlag="Enabled" CommunicationFlag="Enabled" TransmitFlag="Enabled"
          UpdateFlag="Disabled" ReadOnInitFlag="Disabled" />"""
        for n in objects
    )
    com_object_table = (
        f"<ComObjectTable{' CodeSegment="' + TABLES + '" Offset="128"' if tables else ''}>"
        f"{com_objects}</ComObjectTable>"
        if objects
        else ""
    )
    parameters = "".join(
        f"""<Parameter Id="{APP}_P-{n}" Name="P{n}" ParameterType="{APP}_PT-B"
          Text="P{n}" Value="0"><Property ObjectIndex="4" PropertyId="201"
          Offset="{n}" BitOffset="0" /></Parameter>"""
        for n in range(len(PROPERTY_VALUE))
    )
    if memory_parameter is not None:
        parameters += f"""<Parameter Id="{APP}_P-9" Name="P9" ParameterType="{APP}_PT-B"
          Text="P9" Value="0"><Memory CodeSegment="{memory_parameter}" Offset="0"
          BitOffset="0" /></Parameter>"""
    parameter_refs = com_object_refs = dynamic = ""
    if shown:
        numbers = [*range(len(PROPERTY_VALUE)), *([9] if memory_parameter else [])]
        parameter_refs = "".join(
            f'<ParameterRef Id="{APP}_P-{n}_R-{n}" RefId="{APP}_P-{n}" />'
            for n in numbers
        )
        parameter_refs = f"<ParameterRefs>{parameter_refs}</ParameterRefs>"
        com_object_refs = "".join(
            f'<ComObjectRef Id="{APP}_O-{n}_R-{n}" RefId="{APP}_O-{n}" />'
            for n in objects
        )
        com_object_refs = f"<ComObjectRefs>{com_object_refs}</ComObjectRefs>"
        dynamic = (
            f'<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{APP}_PB-1"'
            ' Name="B" Text="B">'
            + "".join(f'<ParameterRefRef RefId="{APP}_P-{n}_R-{n}" />' for n in numbers)
            + "".join(f'<ComObjectRefRef RefId="{APP}_O-{n}_R-{n}" />' for n in objects)
            + "</ParameterBlock></ChannelIndependentBlock></Dynamic>"
        )
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{APP}" ApplicationNumber="225" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="{mask}" Name="Read"
        LoadProcedureStyle="{style}"
        PeiType="0" DefaultLanguage="en-US" DynamicTableManagement="false"
        Linkable="false" MinEtsVersion="5.0">
      <Static>
        <Code>{code}</Code>
        <ParameterTypes><ParameterType Id="{APP}_PT-B" Name="B"><TypeNumber
          SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255"
          /></ParameterType></ParameterTypes>
        <Parameters>{parameters}</Parameters>{parameter_refs}
        {tables}{com_object_table}{com_object_refs}{procedure}
      </Static>{modules}{dynamic}
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>"""
    return parse_application_xml(xml.encode(), "M-00FA")[0]


def _absolute(segment_id: str, address: int, size: int, *, user: bool = False) -> str:
    return (
        f'<AbsoluteSegment Id="{segment_id}" Address="{address}" Size="{size}"'
        f"{' UserMemory="true"' if user else ''} />"
    )


def _table_nodes(association_offset: int) -> str:
    return (
        f'<AddressTable CodeSegment="{TABLES}" Offset="22" MaxEntries="60" />'
        f'<AssociationTable CodeSegment="{TABLES}" Offset="{association_offset}"'
        ' MaxEntries="60" />'
    )


def _memory_mapped(
    mask: str,
    descriptor: int,
    *,
    base: int,
    address_table: bytes,
    association_table: bytes,
    group_objects: bytes,
    objects: tuple[int, ...],
    properties: dict[tuple[int, int], tuple[int, bytes]],
    pointer: dict[int, bytes] | None = None,
    head: dict[int, bytes] | None = None,
    shown: bool = False,
) -> Contents:
    """A device with its tables in one absolute segment: the addresses at octet 22, the
    associations right behind them (the application declares them elsewhere), the group
    objects at octet 128. Another segment holds the parameters."""
    size = 128 + len(group_objects)
    octets = bytearray(b"\xa5" * size)
    # What lies where the application declares the association table: an old, other one.
    octets[100:105] = bytes.fromhex("0201020101")
    octets[128:] = group_objects
    octets[22 : 22 + len(address_table)] = address_table
    start = 22 + len(address_table)
    octets[start : start + len(association_table)] = association_table
    for offset, data in (head or {}).items():
        octets[offset : offset + len(data)] = data
    parameters = base + 0x400
    return Contents(
        _application(
            mask,
            code=_absolute(TABLES, base, size) + _absolute(PARAMETERS, parameters, 20),
            tables=_table_nodes(100),
            objects=objects,
            memory_parameter=PARAMETERS,
            shown=shown,
        ),
        descriptor,
        {base: bytes(octets), parameters: bytes(range(0x30, 0x44)), **(pointer or {})},
        properties=properties,
    )


def _objects(*types: int) -> dict[tuple[int, int], tuple[int, bytes]]:
    """The interface objects by their types, and the property with parameters."""
    objects = {
        (index, 1): (2, object_type.to_bytes(2, "big"))
        for index, object_type in enumerate(types)
    }
    return {**objects, (4, 201): (1, PROPERTY_VALUE)}


# Made by hand after the rule of ``association_slots`` of the download package: entry n is the
# slot of object n. Object 0 has no link, so its slot holds a receiving one of object 1.
_BCU_ADDRESSES = bytes.fromhex("041133080108020803")
_BCU_ASSOCIATIONS = bytes.fromhex("03020101010302")
_BCU_GROUP_OBJECTS = bytes.fromhex("03d1" + "0b6300" + "0cf700" + "11eb48")


def bcu1() -> Contents:
    """Contents only from the code. The octet at 0111h points to the association table; it
    has no properties."""
    return _memory_mapped(
        "MV-0012",
        0x0012,
        base=0x0100,
        address_table=_BCU_ADDRESSES,
        association_table=_BCU_ASSOCIATIONS,
        group_objects=_BCU_GROUP_OBJECTS,
        objects=(0, 1, 2),
        properties={},
        head={0x11: bytes([22 + len(_BCU_ADDRESSES)])},
    )


def bcu2() -> Contents:
    """Contents only from the code. Object 2 has the reference of the association table."""
    pointer = (0x0100 + 22 + len(_BCU_ADDRESSES)).to_bytes(2, "big")
    return _memory_mapped(
        "MV-0020",
        0x0020,
        base=0x0100,
        address_table=_BCU_ADDRESSES,
        association_table=_BCU_ASSOCIATIONS,
        group_objects=_BCU_GROUP_OBJECTS,
        objects=(0, 1, 2),
        properties={**_objects(0, 1, 2, 3, 4), (2, 7): (2, pointer)},
    )


# Read from a Berker BE-GT2Tx.01 (1.1.74) after it was programmed, as quoted in
# tests/test_tables.py of the download package.
M112_ADDRESSES = bytes.fromhex(
    "13114a0b000b020b030b2b102c10301031103310351800180118021803181b181c181d181e2828"
)
M112_ASSOCIATIONS = bytes.fromhex(
    "120c000d0111021003050a070b090d061508170a1e0b1f0f200e21036a126b01700272047a"
)


def _m112(
    mask: str,
    descriptor: int,
    *,
    properties: dict[tuple[int, int], tuple[int, bytes]] | None = None,
    pointer: dict[int, bytes] | None = None,
    shown: bool = False,
) -> Contents:
    # The group objects are from the code: 1 bit each, with its number as the value pointer.
    group_objects = bytes([123, 0x40, 0x00]) + b"".join(
        bytes([0x41, number, 0xD7, 0x00]) for number in range(123)
    )
    return _memory_mapped(
        mask,
        descriptor,
        base=0x4000,
        address_table=M112_ADDRESSES,
        association_table=M112_ASSOCIATIONS,
        group_objects=group_objects,
        objects=(0, 122),
        properties={**_objects(0, 1, 2, 3, 4), **(properties or {})},
        pointer=pointer,
        shown=shown,
    )


_M112_POINTER = (0x4000 + 22 + len(M112_ADDRESSES)).to_bytes(2, "big")


def bim_m112(*, shown: bool = False) -> Contents:
    """Addresses and links from a real device, the rest from the code. Object 2 has the
    reference of the association table. ``shown`` as for :func:`_application`."""
    return _m112(
        "MV-0705", 0x0705, properties={(2, 7): (2, _M112_POINTER)}, shown=shown
    )


def bim_m112_0700() -> Contents:
    """As :func:`bim_m112`, with the reference of the association table in the memory."""
    return _m112("MV-0700", 0x0700, pointer={0xB6F8: _M112_POINTER})


def system_300() -> Contents:
    """Contents only from the code: tables as properties, three links."""
    return Contents(
        _application(
            "MV-0300-01000001000000000000",
            code=_absolute(PARAMETERS, 0x4000, 20),
            objects=(5, 7),
            memory_parameter=PARAMETERS,
        ),
        0x0300,
        {0x4000: bytes(range(0x30, 0x44))},
        properties={
            **_objects(0, 1, 2, 9, 3),
            (1, 23): (2, bytes.fromhex("08000801080208030804080508060807")),
            (2, 23): (2, bytes.fromhex("010502070307040505050605")),
        },
    )


def system_300_memory() -> Contents:
    """Contents only from the code: no table to read, only parameters."""
    contents = system_300()
    contents.application = _application(
        "MV-0300-01000000000000000000",
        code=_absolute(PARAMETERS, 0x4000, 20),
        objects=(5, 7),
        memory_parameter=PARAMETERS,
    )
    return contents


def coupler() -> Contents:
    """Contents only from the code: no group objects and no tables, only parameters."""
    return Contents(
        _application(
            "MV-0912",
            code=_absolute(PARAMETERS, 0x0400, 20),
            memory_parameter=PARAMETERS,
        ),
        0x0912,
        {0x0400: bytes(range(0x30, 0x44))},
        properties=_objects(0, 6, 6, 9, 3),
    )


def user_memory() -> Contents:
    """Contents only from the code: a parameter in the user memory, at the address of another
    one in the standard memory."""
    return Contents(
        _application(
            "MV-0912",
            code=_absolute(PARAMETERS, 0x0400, 20)
            + _absolute(USER, 0x0400, 20, user=True),
            memory_parameter=USER,
            procedure="<LoadProcedures><LoadProcedure>"
            '<LdCtrlWriteMem Address="1024" Size="20" Verify="true" />'
            '<LdCtrlWriteMem AddressSpace="User" Address="1024" Size="20" Verify="true" />'
            "</LoadProcedure></LoadProcedures>",
        ),
        0x0912,
        {0x0400: bytes(range(0x30, 0x44))},
        user_memory={0x0400: bytes(range(0x50, 0x64))},
        properties=_objects(0, 6, 6, 9, 3),
    )


def system_b(*, with_application: bool = True) -> Contents:
    """Tables and parameters as a recorded download left them in a device
    (tests/fixtures/wire_capture.json of the download package), the property from the code."""
    recording: dict[str, dict[str, str]] = json.loads(_RECORDING.read_text())
    application = None
    if with_application:
        application = _application(
            "MV-07B0",
            code=f'<RelativeSegment Id="{RELATIVE}" Offset="0" Size="16"'
            ' LoadStateMachine="4" />',
            objects=(1, 200),
            memory_parameter=RELATIVE,
        )
    properties = _objects(0, 1, 2, 9, 3)
    memory: dict[int, bytes] = {}
    for index, table in recording.items():
        base = int(table["base"])
        memory[base] = bytes.fromhex(table["data"])
        properties[int(index), 7] = (4, base.to_bytes(4, "big"))
        properties[int(index), 5] = (1, b"\x01")
    properties[2, 23] = (2, memory[int(recording["2"]["base"])][2:])
    return Contents(application, 0x07B0, memory, properties=properties)


@functools.cache
def kinds() -> dict[str, Contents]:
    """One device of each kind (shared: the tests only read them)."""
    return {
        "BCU 1": bcu1(),
        "BCU 2": bcu2(),
        "BIM M112": bim_m112(),
        "BIM M112 (0700h)": bim_m112_0700(),
        "System 300": system_300(),
        "System 300, memory": system_300_memory(),
        "System B": system_b(),
        "System B, no application": system_b(with_application=False),
        "coupler": coupler(),
        "user memory": user_memory(),
    }
