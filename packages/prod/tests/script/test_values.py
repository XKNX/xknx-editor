from __future__ import annotations

import pytest

from xknxeditor.namespaces.intermediate.parameter_type_t_type_color import (
    ParameterTypeTypeColor,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_color_space import (
    ParameterTypeTypeColorSpace,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_date import (
    ParameterTypeTypeDate,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_date_encoding import (
    ParameterTypeTypeDateEncoding,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_float import (
    ParameterTypeTypeFloat,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_float_encoding import (
    ParameterTypeTypeFloatEncoding,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_ipaddress import (
    ParameterTypeTypeIpaddress,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_ipaddress_address_type import (
    ParameterTypeTypeIpaddressAddressType,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_ipaddress_version import (
    ParameterTypeTypeIpaddressVersion,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_number import (
    ParameterTypeTypeNumber,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_number_type import (
    ParameterTypeTypeNumberType,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_raw_data import (
    ParameterTypeTypeRawData,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_restriction import (
    ParameterTypeTypeRestriction,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_restriction_base import (
    ParameterTypeTypeRestrictionBase,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_restriction_enumeration import (
    ParameterTypeTypeRestrictionEnumeration,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_text import (
    ParameterTypeTypeText,
)
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.prod.script.values import (
    ScriptValueError,
    check_value,
    coerce_script_value,
    dotnet_number_to_string,
    from_js,
    to_js,
)

NUMBER = ParameterTypeTypeNumber(
    size_in_bit=8,
    type_value=ParameterTypeTypeNumberType.UNSIGNED_INT,
    min_inclusive=0,
    max_inclusive=200,
)
ENUM = ParameterTypeTypeRestriction(
    base=ParameterTypeTypeRestrictionBase.VALUE,
    size_in_bit=8,
    enumeration=[
        ParameterTypeTypeRestrictionEnumeration(value=0, id="E0", text="Off"),
        ParameterTypeTypeRestrictionEnumeration(value=3, id="E3", text="On"),
    ],
)
FLOAT = ParameterTypeTypeFloat(
    encoding=ParameterTypeTypeFloatEncoding.IEEE_754_SINGLE,
    min_inclusive=-10.0,
    max_inclusive=10.0,
)
TEXT = ParameterTypeTypeText(size_in_bit=40, pattern="^[a-z]*$")
RAW = ParameterTypeTypeRawData(max_size=8)
COLOR = ParameterTypeTypeColor(space=ParameterTypeTypeColorSpace.RGB)
IP = ParameterTypeTypeIpaddress(
    address_type=ParameterTypeTypeIpaddressAddressType.HOST_ADDRESS,
    version=ParameterTypeTypeIpaddressVersion.IPV4,
)
DATE = ParameterTypeTypeDate(
    encoding=ParameterTypeTypeDateEncoding.DPT_11,
    display_the_year=True,
)

_DATE_APP = "M-00FA_A-0004-01-0000"
_DATE_REF = f"{_DATE_APP}_P-1_R-1"
_DATE_SEGMENT = f"{_DATE_APP}_AS-0000"
_DATE_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-00FA">
      <ApplicationPrograms>
        <ApplicationProgram Id="{_DATE_APP}" ApplicationNumber="4" ApplicationVersion="1"
            ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Date"
            LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
            DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
          <Static>
            <Code>
              <AbsoluteSegment Id="{_DATE_SEGMENT}" Address="0" Size="3"><Data>AAAA</Data></AbsoluteSegment>
            </Code>
            <ParameterTypes>
              <ParameterType Id="{_DATE_APP}_PT-D" Name="D"><TypeDate Encoding="DPT 11" DisplayTheYear="true" /></ParameterType>
            </ParameterTypes>
            <Parameters>
              <Parameter Id="{_DATE_APP}_P-1" Name="Date" ParameterType="{_DATE_APP}_PT-D" Text="Date" Value="2000-01-01">
                <Memory CodeSegment="{_DATE_SEGMENT}" Offset="0" BitOffset="0" />
              </Parameter>
            </Parameters>
            <ParameterRefs>
              <ParameterRef Id="{_DATE_REF}" RefId="{_DATE_APP}_P-1" />
            </ParameterRefs>
          </Static>
          <Dynamic>
            <ChannelIndependentBlock>
              <ParameterBlock Id="{_DATE_APP}_PB-1" Text="Date"><ParameterRefRef RefId="{_DATE_REF}" /></ParameterBlock>
            </ChannelIndependentBlock>
          </Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms>
    </Manufacturer>
  </ManufacturerData>
</KNX>
"""


def test_to_js() -> None:
    assert to_js("12", NUMBER) == 12
    assert to_js("0x10", NUMBER) == 16
    assert to_js("3", ENUM) == 3
    assert to_js("1.5", FLOAT) == 1.5
    assert to_js("2.0", FLOAT) == 2
    assert to_js("abc", TEXT) == "abc"
    assert to_js(None, NUMBER) is None
    assert to_js("1", object()) is None


def test_to_js_colour_and_data() -> None:
    # A colour is its ARGB number with an opaque alpha, as a signed 32-bit integer.
    assert to_js("#D6D2D6", COLOR) == 0xD6D2D6 - 0x1000000
    assert to_js("d6d2d6", COLOR) == -2698538
    assert to_js("#000000", COLOR) == -0x1000000
    assert to_js("#FFFFFF", COLOR) == -1
    assert to_js("red", COLOR) == "red"
    # Data is an array of its octets.
    assert to_js("AQL/", RAW) == [1, 2, 255]
    assert to_js("", RAW) == []
    assert to_js("not data", RAW) == "not data"


@pytest.mark.parametrize(
    ("js", "expected"),
    [
        (0x949294, "#949294"),
        (-2698538, "#D6D2D6"),
        (0x7FFFFFFF, "#FFFFFF"),
        (-0x80000000, "#000000"),
        (2.5, "#000002"),
        (-0.5, "#000000"),
        (2147483647.4, "#FFFFFF"),
        (True, "#000001"),
        ("	-1 ", "#FFFFFF"),
        ("D6D2D6", "D6D2D6"),
        ("#D6D2D6", "#D6D2D6"),
    ],
)
def test_coerce_colour(js: object, expected: str) -> None:
    assert coerce_script_value(js, COLOR) == expected


@pytest.mark.parametrize(
    ("js", "message"),
    [
        (0x80000000, "The given type is not supported."),
        (2147483647.5, "The given type is not supported."),
        (float("nan"), "The given type is not supported."),
        ([1], "The given type is not supported."),
        ("#d6d2d6", "The given string is not a valid input RGB string."),
        ("0x10", "The given string is not a valid input RGB string."),
        ("99999999999", "The given string is not a valid input RGB string."),
        ("", "The given string is not a valid input RGB string."),
    ],
)
def test_coerce_colour_rejects(js: object, message: str) -> None:
    with pytest.raises(ScriptValueError) as err:
        coerce_script_value(js, COLOR)
    assert err.value.message == message


@pytest.mark.parametrize(
    ("js", "tc", "expected"),
    [
        (True, NUMBER, "1"),
        (False, ENUM, "0"),
        (7, NUMBER, "7"),
        (2.5, NUMBER, "2"),
        (3.5, NUMBER, "4"),
        ("12", NUMBER, "12"),
        (1.25, FLOAT, "1.25"),
        (4, FLOAT, "4"),
        ("x", TEXT, "x"),
        (1.5, TEXT, "1.5"),
        (0.1 + 0.2, TEXT, "0.3"),
        (1e21, TEXT, "1E+21"),
        (True, TEXT, "True"),
        (None, TEXT, ""),
        # Data a script read from a device: an array of octets.
        ([1, 2, 255], RAW, "AQL/"),
        ([], RAW, ""),
    ],
)
def test_from_js(js: object, tc: object, expected: str) -> None:
    assert from_js(js, tc) == expected


@pytest.mark.parametrize(
    ("js", "tc"),
    [
        ("1.5", NUMBER),
        ("abc", NUMBER),
        ("x", FLOAT),
        (float("nan"), NUMBER),
        ([256], RAW),
        (["a"], RAW),
    ],
)
def test_from_js_rejects(js: object, tc: object) -> None:
    with pytest.raises(ValueError):
        from_js(js, tc)


def test_check_value() -> None:
    assert check_value("200", NUMBER) == "200"
    assert check_value("3", ENUM) == "3"
    assert check_value("abcde", TEXT) == "abcde"
    assert check_value("192.168.1.1", IP) == "192.168.1.1"
    # A single number is the whole address.
    assert check_value("0", IP) == "0"
    for value, tc in [
        ("1.2.3.256", IP),
        ("201", NUMBER),
        ("2", ENUM),
        ("11", FLOAT),
        ("abcdef", TEXT),
        ("ABC", TEXT),
        ("::1", IP),
    ]:
        with pytest.raises(ValueError):
            check_value(value, tc)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-12-24", "2026-12-24"),
        ("20261224", "2026-12-24"),
        ("2026-W52-4", "2026-12-24"),
    ],
)
def test_check_value_normalizes_dates(value: str, expected: str) -> None:
    assert check_value(value, DATE) == expected


@pytest.mark.parametrize("value", ["2026-13-01", "2026-02-30", "24.12.2026", ""])
def test_check_value_rejects_dates(value: str) -> None:
    with pytest.raises(ValueError) as err:
        check_value(value, DATE)
    assert str(err.value) == f"value {value!r} is not a date"


@pytest.mark.parametrize(
    ("js", "expected"),
    [
        ("2026-12-24", "2026-12-24"),
        ("20261224", "2026-12-24"),
        ("2026-W52-4", "2026-12-24"),
    ],
)
def test_coerce_date(js: str, expected: str) -> None:
    assert coerce_script_value(js, DATE) == expected


@pytest.mark.parametrize("value", ["1990-01-01", "1999-12-31", "2089-12-31"])
def test_a_date_the_type_can_store(value: str) -> None:
    assert check_value(value, DATE) == value


@pytest.mark.parametrize("value", ["1989-12-31", "2090-01-01", "2090-01-15"])
def test_a_date_whose_year_cannot_be_stored_is_refused(value: str) -> None:
    for check in (check_value, coerce_script_value):
        with pytest.raises(ValueError) as err:
            check(value, DATE)
        assert str(err.value) == f"value {value!r} outside 1990-01-01..2089-12-31"
    # The year is not stored when the type does not show it.
    day = ParameterTypeTypeDate(
        encoding=ParameterTypeTypeDateEncoding.DPT_11, display_the_year=False
    )
    assert check_value(value, day) == value


def test_edit_parameter_refuses_a_date_that_cannot_be_stored() -> None:
    ui = DynamicUI(parse_application_xml(_DATE_XML.encode(), "M-00FA")[0].program)
    with pytest.raises(ValueError, match=r"outside 1990-01-01\.\.2089-12-31"):
        ui.edit_parameter(_DATE_REF, "2090-01-15")
    assert ui.get_value(_DATE_REF) == "2000-01-01"


def test_edit_parameter_normalizes_a_date_for_the_memory_image() -> None:
    program = parse_application_xml(_DATE_XML.encode(), "M-00FA")[0].program
    ui = DynamicUI(program)
    ui.ui()
    ui.edit_parameter(_DATE_REF, "20261224")
    assert ui.encode_to_memory()[_DATE_SEGMENT] == b"\x18\x0c\x1a"


@pytest.mark.parametrize(
    ("x", "expected"),
    [
        (1.0, "1"),
        (-0.0, "0"),
        (1.5, "1.5"),
        (0.1 + 0.2, "0.3"),
        (123456789012345.6, "123456789012346"),
        (1e-5, "1E-05"),
        (0.0001, "0.0001"),
        (float("nan"), "NaN"),
        (float("-inf"), "-Infinity"),
    ],
)
def test_dotnet_number_to_string(x: float, expected: str) -> None:
    assert dotnet_number_to_string(x) == expected
