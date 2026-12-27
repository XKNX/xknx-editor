"""A partial download writes its part only: the parameters or the group communication.

The tables are formatted only for a download that loads the group communication: one of
the parameters alone leaves them as the device holds them, the object count of the group
object table too, which a full download writes from the product data and a download of
the group communication as the number of objects (issue #283: Eelectron BCU2 devices
whose product data counts more records than the application has objects). The
parameters are applied only for a download that loads them: one of the group
communication alone writes no parameter octet.
"""

from __future__ import annotations

import pytest

from packages.download.tests.parameters_download_tables_support import (
    _APP,
    _OBJECTS,
    _TABLE,
    _XML,
    _image,
)
from xknxeditor.download.image import DownloadImage
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod import Application
from xknxeditor.prod.application import parse_application_xml

from .conftest import FakeDevice

# The group object table's segment: the count (5 in the product data, 3 objects), the RAM
# flags pointer, five 3-octet records and, at offset 18, a parameter.
_PRODUCT_COUNT = 5
_PARAMETER = _TABLE + 18


def _application() -> Application:
    return parse_application_xml(_XML.encode(), "M-00FA")[0]


def _written(scope: DownloadScope) -> dict[int, int]:
    application = _application()
    runner = LoadProcedureRunner(
        application,
        _image(application),
        DeviceProgrammer(FakeDevice()),
        controls=[],
        scope=scope,
    )
    runs = runner._memory_runs(_TABLE, 20) or []
    return {
        address + offset: value
        for address, data in runs
        for offset, value in enumerate(data)
    }


def test_the_group_object_table_is_a_group_table() -> None:
    # The code segment with the parameter, and the table built over it.
    image = _image(_application())
    code, table = (segment for segment in image.segments if segment.address == _TABLE)
    assert not code.group_table
    assert table.group_table
    assert table.partial_octets == ((0, _OBJECTS),)


@pytest.mark.parametrize(
    ("scope", "count", "parameter"),
    [
        (DownloadScope.FULL, _PRODUCT_COUNT, True),
        (DownloadScope.APPLICATION, _PRODUCT_COUNT, True),
        (DownloadScope.GROUP_COMMUNICATION, _OBJECTS, False),
        (DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION, _OBJECTS, True),
    ],
)
def test_a_download_with_the_group_communication_writes_the_table(
    scope: DownloadScope, count: int, parameter: bool
) -> None:
    # A download of the group communication alone writes no parameter.
    written = _written(scope)
    assert written[_TABLE] == count
    # Object 1 is linked: its flag byte has the communication bit.
    assert written[_TABLE + 2 + 3 + 1] & 0x04
    assert (_PARAMETER in written) is parameter


def test_a_parameters_download_writes_the_parameters_only() -> None:
    written = _written(DownloadScope.PARAMETERS)
    assert written == {_PARAMETER: 42}


def test_a_group_table_is_laid_over_a_later_code_segment() -> None:
    """A group object table at an offset of a RAM segment that reaches into an EEPROM
    segment starting later (MV-0700 applications of M-00FA): the table is laid over that
    segment's seed, in a full download as in a partial one."""
    from xknxeditor.download.image import MemorySegment

    image = DownloadImage(
        segments=(
            # The EEPROM segment at 0x4FA8: its seed, no parameter.
            MemorySegment(
                address=0x4FA8,
                data=bytes(4),
                mask=bytes(4),
                initialized_mask=b"\xff" * 4,
            ),
            # The group object table, built on the RAM segment at 0x0700 (offset 18600).
            MemorySegment(
                address=0x0700,
                data=bytes(0x4FA8 - 0x0700) + b"\x3c\x00\x03\x01",
                mask=bytes(0x4FA8 - 0x0700) + b"\xff" * 4,
                group_table=True,
            ),
        ),
        properties=(),
    )
    for include_initialized in (True, False):
        runs = image.masked_writes(0x4FA8, 4, include_initialized=include_initialized)
        assert runs == [(0x4FA8, b"\x3c\x00\x03\x01")]


# A parameter of the product at the count (M-000C E001 converted from older data: a hidden
# "Object_Tab" of value 1 at the start of the table).
_COUNT_PARAMETER = 1
_XML_COUNT_PARAMETER = (
    _XML.replace(
        "            </Parameters>",
        f'              <Parameter Id="{_APP}_P-2" Name="Object_Tab" ParameterType="{_APP}_PT-Byte"'
        f' Text="" Access="None" Value="{_COUNT_PARAMETER}">\n'
        f'                <Memory CodeSegment="{_APP}_AS-0156" Offset="0" BitOffset="0" />\n'
        "              </Parameter>\n"
        "            </Parameters>",
    )
    .replace(
        "            </ParameterRefs>",
        f'              <ParameterRef Id="{_APP}_P-2_R-1" RefId="{_APP}_P-2" />\n'
        "            </ParameterRefs>",
    )
    .replace(
        f'<ParameterRefRef RefId="{_APP}_P-1_R-1" />',
        f'<ParameterRefRef RefId="{_APP}_P-1_R-1" /><ParameterRefRef RefId="{_APP}_P-2_R-1" />',
    )
)


@pytest.mark.parametrize(
    ("scope", "count"),
    [
        (DownloadScope.FULL, _COUNT_PARAMETER),
        (DownloadScope.PARAMETERS, _COUNT_PARAMETER),
        # The group communication alone writes the number of objects.
        (DownloadScope.GROUP_COMMUNICATION, _OBJECTS),
        # With the parameters, the octet the parameter wrote is kept, as in a full download.
        (DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION, _COUNT_PARAMETER),
    ],
)
def test_a_parameter_at_the_object_count_is_kept_with_the_parameters(
    scope: DownloadScope, count: int
) -> None:
    application = parse_application_xml(_XML_COUNT_PARAMETER.encode(), "M-00FA")[0]
    runner = LoadProcedureRunner(
        application,
        _image(application),
        DeviceProgrammer(FakeDevice()),
        controls=[],
        scope=scope,
    )
    runs = runner._memory_runs(_TABLE, 20) or []
    written = {
        address + offset: value
        for address, data in runs
        for offset, value in enumerate(data)
    }
    assert written[_TABLE] == count
