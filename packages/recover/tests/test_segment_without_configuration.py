"""A relative segment that holds no parameter and that a download writes no data of is not
read: a System B device can hold less there than the product declares (a group object table
is only as long as the device needs), and was named as partly read with nothing missing."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from _read_device import APP, RELATIVE, Contents, Device, _application, system_b
from xknx.telegram.apci import MemoryRead, PropertyValueRead
from xsdata.formats.dataclass.parsers import XmlParser

from xknxeditor.download import DeviceProgrammer
from xknxeditor.namespaces.intermediate.hawk_configuration_data_t import (
    HawkConfigurationData,
)
from xknxeditor.prod import MasterData
from xknxeditor.recover.read_config import read_parameter_memory
from xknxeditor.recover.recover import RecoveredDevice, recover_device

_TABLE = f"{APP}_RS-03-00000"
_TABLE_SIZE = 624
_PARAMETERS = bytes.fromhex("577a456e060300ff000000000000003c")
# The steps for the segment with the parameter, as every procedure here has them.
_WRITES_PARAMETERS = (
    '<LdCtrlWriteRelMem ObjIdx="4" Offset="0" Size="16" Verify="true" />'
)
_DATA = "<Data>AAECAw==</Data>"
_MASTER = (
    Path(__file__).parents[2] / "download" / "tests" / "fixtures" / "systemb_master.xml"
)


def _master() -> MasterData:
    """Master data with the objects and the load procedure of the mask 07B0, whose object 3
    is the group object table and object 4 the application."""
    mask = SimpleNamespace(
        id="MV-07B0",
        hawk_configuration_data=[XmlParser().from_path(_MASTER, HawkConfigurationData)],
        downward_compatible_masks=None,
    )
    versions = SimpleNamespace(mask_version=[mask])
    return MasterData(cast(Any, SimpleNamespace(mask_versions=versions)))


def _write(*, target: str = 'ObjIdx="3"', offset: int = 0) -> str:
    return (
        f'<LdCtrlWriteRelMem {target} Offset="{offset}" Size="{_TABLE_SIZE}"'
        ' Verify="true" />'
    )


def _procedure(*steps: str) -> str:
    return (
        "<LoadProcedures><LoadProcedure>"
        f"{''.join(steps)}</LoadProcedure></LoadProcedures>"
    )


def _fragment(*steps: str) -> str:
    return _procedure(*steps).replace("<LoadProcedure>", '<LoadProcedure MergeId="4">')


def _module(static: str) -> str:
    return (
        f'<ModuleDefs><ModuleDef Id="{APP}_MD-1" Name="M"><Static>{static}</Static>'
        "</ModuleDef></ModuleDefs>"
    )


def _contents(
    *,
    style: str = "ProductProcedure",
    procedure: str = _procedure(_WRITES_PARAMETERS),
    data: str = "",
    memory_parameter: str = RELATIVE,
    tables: str = "",
    modules: str = "",
    declared: bool = True,
    segment: str = _TABLE,
) -> Contents:
    """The recorded System B device, whose group object table (object 3) ends before the
    segment declared for it does (none is with ``declared`` false). ``segment`` declares
    the segment for another object."""
    contents = system_b()
    table = (
        f'<RelativeSegment Id="{segment}" Offset="0" Size="{_TABLE_SIZE}"'
        f' LoadStateMachine="{int(segment.split("_RS-")[1][:2])}">{data}</RelativeSegment>'
    )
    contents.application = _application(
        "MV-07B0",
        code=(table if declared else "")
        + f'<RelativeSegment Id="{RELATIVE}" Offset="0" Size="16" LoadStateMachine="4" />',
        objects=(1, 200),
        memory_parameter=memory_parameter,
        tables=tables,
        procedure=procedure,
        style=style,
        modules=modules,
        shown=True,
    )
    return contents


def _table_block(contents: Contents) -> tuple[int, int]:
    """Where the device keeps its group object table, and how many octets."""
    base = int.from_bytes(contents.properties[3, 7][1], "big")
    size = len(contents.memory[base])
    assert size < _TABLE_SIZE
    return base, size


async def _read(
    contents: Contents, master: MasterData | None = None
) -> tuple[dict[str, bytes], list[str], bool]:
    """The segments read, the parts named as unread, and whether the group object table's
    segment was asked for."""
    device = Device(contents)
    unread: list[str] = []
    assert contents.application is not None
    segments = await read_parameter_memory(
        DeviceProgrammer(device), contents.application, unread=unread, master=master
    )
    base, size = _table_block(contents)
    asked = any(
        isinstance(request, MemoryRead) and base <= request.address <= base + size
        for request in device.requests
    )
    return segments, unread, asked


async def _recovered(
    contents: Contents, master: MasterData | None = None
) -> RecoveredDevice:
    assert contents.application is not None
    return await recover_device(
        DeviceProgrammer(Device(contents)),
        contents.application,
        address="1.1.5",
        master=master,
    )


_STYLES: dict[str, dict[str, str]] = {
    "own procedure": {},
    "own procedure, data no step writes": {"data": _DATA},
    "merged": {
        "style": "MergedProcedure",
        "procedure": _fragment(_WRITES_PARAMETERS),
    },
    "merged, no fragments": {"style": "MergedProcedure", "procedure": ""},
    "standard": {"style": "DefaultProcedure", "procedure": ""},
}


@pytest.mark.parametrize("kind", _STYLES)
async def test_a_segment_without_settings_is_neither_read_nor_missing(
    kind: str,
) -> None:
    assert await _read(_contents(**_STYLES[kind])) == (
        {RELATIVE: _PARAMETERS},
        [],
        False,
    )


@pytest.mark.parametrize("kind", _STYLES)
async def test_the_recovered_device_is_whole_and_the_same_as_without_the_segment(
    kind: str,
) -> None:
    recovered = await _recovered(_contents(**_STYLES[kind]))
    without = await _recovered(_contents(**_STYLES[kind], declared=False))
    assert recovered.unread == ()
    assert recovered.parameters == without.parameters
    assert recovered.parameters.values == {f"{APP}_P-9_R-9": str(_PARAMETERS[0])}
    assert recovered.group_addresses == without.group_addresses
    assert recovered.links == without.links
    assert recovered.group_objects == without.group_objects
    assert len(recovered.links) == 44


async def test_a_segment_with_a_parameter_that_cannot_be_read_is_named() -> None:
    contents = _contents(memory_parameter=_TABLE)
    # The other segment, which nothing is stored in then, is written and so still read.
    assert await _read(contents) == (
        {RELATIVE: _PARAMETERS},
        [f"memory segment {_TABLE}"],
        True,
    )


@pytest.mark.parametrize(
    "parameters",
    [
        f'''<Parameters><Parameter Id="{APP}_MD-1_P-1" Name="P"
          ParameterType="{APP}_PT-B" Text="P" Value="0"><Memory CodeSegment="{_TABLE}"
          Offset="0" BitOffset="0" /></Parameter></Parameters>''',
        f'''<Parameters><Union SizeInBit="8"><Memory CodeSegment="{_TABLE}" Offset="0"
          BitOffset="0" /><Parameter Id="{APP}_MD-1_UP-1" Name="U"
          ParameterType="{APP}_PT-B" Text="U" Value="0" Offset="0" BitOffset="0" />
          </Union></Parameters>''',
    ],
    ids=["parameter", "union"],
)
async def test_the_parameters_of_modules_count(parameters: str) -> None:
    _segments, unread, asked = await _read(_contents(modules=_module(parameters)))
    assert asked
    assert unread == [f"memory segment {_TABLE}"]


@pytest.mark.parametrize("style", ["ProductProcedure", "MergedProcedure"])
@pytest.mark.parametrize(
    "step",
    [
        _write(),
        _write(offset=_TABLE_SIZE - 1),
        _write(target='ObjType="9"'),
        f'<choose ParamRefId="{APP}_P-9_R-9"><when test="1">{_write()}</when></choose>',
    ],
    ids=["whole", "last octet", "object by type", "in a branch"],
)
async def test_a_segment_the_product_writes_data_to_is_read(
    style: str, step: str
) -> None:
    make = _procedure if style == "ProductProcedure" else _fragment
    contents = _contents(
        style=style, procedure=make(_WRITES_PARAMETERS, step), data=_DATA
    )
    _segments, _unread, asked = await _read(contents)
    assert asked


async def test_a_step_behind_the_segment_does_not_write_it() -> None:
    contents = _contents(
        procedure=_procedure(_WRITES_PARAMETERS, _write(offset=_TABLE_SIZE))
    )
    assert await _read(contents) == ({RELATIVE: _PARAMETERS}, [], False)


_MASK_STYLES: dict[str, dict[str, str]] = {
    "merged": _STYLES["merged"],
    "standard": _STYLES["standard"],
}


@pytest.mark.parametrize("kind", _MASK_STYLES)
async def test_the_data_of_a_table_object_of_the_mask_is_not_read(kind: str) -> None:
    # The product names no segment for its tables, only the mask tells what object 3 is.
    contents = _contents(**_MASK_STYLES[kind], data=_DATA)
    assert await _read(contents, _master()) == ({RELATIVE: _PARAMETERS}, [], False)


@pytest.mark.parametrize("kind", _MASK_STYLES)
async def test_a_device_with_data_for_its_table_is_recovered_whole(kind: str) -> None:
    style = _MASK_STYLES[kind]
    recovered = await _recovered(_contents(**style, data=_DATA), _master())
    without = await _recovered(_contents(**style, declared=False), _master())
    assert recovered.unread == ()
    assert recovered.parameters == without.parameters
    assert recovered.parameters.values == {f"{APP}_P-9_R-9": str(_PARAMETERS[0])}
    assert recovered.group_addresses == without.group_addresses
    assert recovered.links == without.links
    assert recovered.group_objects == without.group_objects
    assert len(recovered.links) == 44


@pytest.mark.parametrize("kind", _MASK_STYLES)
async def test_without_master_data_a_table_object_is_not_known(kind: str) -> None:
    _segments, unread, asked = await _read(_contents(**_MASK_STYLES[kind], data=_DATA))
    assert asked
    assert unread == [f"memory segment {_TABLE}"]


async def test_a_parameter_in_a_table_object_of_the_mask_is_read() -> None:
    contents = _contents(**_MASK_STYLES["merged"], data=_DATA, memory_parameter=_TABLE)
    _segments, unread, asked = await _read(contents, _master())
    assert asked
    assert unread == [f"memory segment {_TABLE}"]


async def test_a_step_of_the_product_for_a_table_object_of_the_mask_counts() -> None:
    contents = _contents(
        style="MergedProcedure",
        procedure=_fragment(_WRITES_PARAMETERS, _write()),
        data=_DATA,
    )
    _segments, _unread, asked = await _read(contents, _master())
    assert asked


@pytest.mark.parametrize("kind", _MASK_STYLES)
async def test_data_a_step_of_the_mask_may_write_is_read(kind: str) -> None:
    # Object 5 is the second program, which has no table.
    segment = f"{APP}_RS-05-00000"
    contents = _contents(**_MASK_STYLES[kind], data=_DATA, segment=segment)
    device = Device(contents)
    unread: list[str] = []
    assert contents.application is not None
    await read_parameter_memory(
        DeviceProgrammer(device),
        contents.application,
        unread=unread,
        master=_master(),
    )
    assert unread == [f"memory segment {segment}"]
    assert any(
        isinstance(request, PropertyValueRead) and request.object_index == 5
        for request in device.requests
    )


@pytest.mark.parametrize("style", ["MergedProcedure", "DefaultProcedure"])
async def test_the_data_of_a_table_segment_is_never_written(style: str) -> None:
    # A download writes the table there, which is read on its own.
    tables = (
        f'<AddressTable CodeSegment="{_TABLE}" Offset="0" MaxEntries="60" />'
        '<AssociationTable MaxEntries="60" />'
    )
    contents = _contents(style=style, procedure="", data=_DATA, tables=tables)
    assert await _read(contents) == ({RELATIVE: _PARAMETERS}, [], False)


async def test_an_own_procedure_without_a_memory_step_tells_nothing() -> None:
    _segments, _unread, asked = await _read(
        _contents(procedure=_procedure("<LdCtrlConnect />"))
    )
    assert asked
