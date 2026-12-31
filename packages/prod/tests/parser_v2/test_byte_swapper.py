"""A program that names ABB's byte swapper as its download plug-in is little-endian."""

from __future__ import annotations

import subprocess
import sys

import pytest

from packages.prod.tests.parser_v2.encode_unit_support import (
    _PT_ID,
    _SEG_ID,
    _app,
    _param,
)
from xknxeditor.namespaces.intermediate import ApplicationProgram
from xknxeditor.namespaces.intermediate.application_program_static_t_extension import (
    ApplicationProgramStaticExtension,
)
from xknxeditor.namespaces.intermediate.application_program_static_t_options import (
    ApplicationProgramStaticOptions,
)
from xknxeditor.namespaces.intermediate.application_program_static_t_options_parameter_byte_order import (
    ApplicationProgramStaticOptionsParameterByteOrder,
)
from xknxeditor.namespaces.intermediate.memory_parameter_t import MemoryParameter
from xknxeditor.namespaces.intermediate.parameter_type_t import ParameterType
from xknxeditor.namespaces.intermediate.parameter_type_t_type_raw_data import (
    ParameterTypeTypeRawData,
)
from xknxeditor.namespaces.intermediate.property_parameter_t import PropertyParameter
from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer
from xknxeditor.prod.parser_v2.encode import (
    decode_memory_parameters,
    decode_property_parameters,
    encode_to_memory,
    encode_to_typed_properties,
)

_BIG = ApplicationProgramStaticOptionsParameterByteOrder.BIG_ENDIAN
_LITTLE = ApplicationProgramStaticOptionsParameterByteOrder.LITTLE_ENDIAN

_SWAPPER = "{A81BCB76-1133-4316-929D-1409CEA0EC4D}"
_OTHER_SWAPPER = "{15053D1A-12DE-462A-AEE9-E967A27EFF5B}"
_OTHER_PLUGIN = "{2C37063B-67BC-4CAD-9BCA-3BF516DA7995}"


def _program(
    bits: int,
    value: str,
    *,
    raw_data: bool = False,
    in_property: bool = False,
) -> tuple[ApplicationProgram, ApplicationIndexer]:
    place = (
        PropertyParameter(object_index=1, property_id=51, offset=0, bit_offset=0)
        if in_property
        else MemoryParameter(code_segment=_SEG_ID, offset=1, bit_offset=0)
    )
    app, idx = _app([_param("P1", place, value)], pt_size=bits)
    if raw_data:
        types = app.static.parameter_types
        assert types is not None
        types.parameter_type = [
            ParameterType(
                id=_PT_ID, name="", choice=ParameterTypeTypeRawData(max_size=3)
            )
        ]
        idx = ApplicationIndexer(app)
    return app, idx


def _memory(app: ApplicationProgram, idx: ApplicationIndexer) -> bytes:
    return encode_to_memory(app, idx, {})[_SEG_ID]


@pytest.mark.parametrize(
    "options",
    [
        None,
        ApplicationProgramStaticOptions(),
        ApplicationProgramStaticOptions(parameter_byte_order=_BIG),
        ApplicationProgramStaticOptions(parameter_byte_order=_LITTLE),
    ],
    ids=["no options", "not said", "big", "little"],
)
@pytest.mark.parametrize(
    "plugin", [_SWAPPER, _OTHER_SWAPPER, _SWAPPER.lower(), _OTHER_SWAPPER.lower()]
)
def test_the_byte_swapper_makes_numbers_little_endian(
    plugin: str, options: ApplicationProgramStaticOptions | None
) -> None:
    app, idx = _program(16, "500")
    app.static.extension = ApplicationProgramStaticExtension(ets_download_plugin=plugin)
    app.static.options = options

    memory = _memory(app, idx)

    assert memory == bytes.fromhex("00f4010000000000")
    assert decode_memory_parameters(app, idx, {_SEG_ID: memory}) == {"P1": "500"}


@pytest.mark.parametrize(
    ("bits", "value", "raw_data", "expected"),
    [
        (8, "17", False, "0011000000000000"),
        (16, "500", False, "00f4010000000000"),
        (24, "66051", False, "0003020100000000"),
        (32, "16909060", False, "0004030201000000"),
        # the length prefix is swapped, the data is not
        (0, "Cgs=", True, "00020000000a0b00"),
    ],
)
def test_the_byte_swapper_gives_what_the_little_endian_option_gives(
    bits: int, value: str, raw_data: bool, expected: str
) -> None:
    named, named_idx = _program(bits, value, raw_data=raw_data)
    named.static.extension = ApplicationProgramStaticExtension(
        ets_download_plugin=_SWAPPER
    )
    said, said_idx = _program(bits, value, raw_data=raw_data)
    said.static.options = ApplicationProgramStaticOptions(parameter_byte_order=_LITTLE)

    memory = _memory(named, named_idx)

    assert memory == _memory(said, said_idx) == bytes.fromhex(expected)
    segments = {_SEG_ID: memory}
    assert decode_memory_parameters(named, named_idx, segments) == {"P1": value}


def test_the_byte_swapper_counts_for_properties_too() -> None:
    app, idx = _program(16, "500", in_property=True)
    app.static.extension = ApplicationProgramStaticExtension(
        ets_download_plugin=_SWAPPER
    )

    properties = encode_to_typed_properties(app, idx, {})

    assert list(properties.values()) == [b"\xf4\x01"]
    assert decode_property_parameters(app, idx, properties) == {"P1": "500"}


@pytest.mark.parametrize(
    "extension",
    [
        None,
        ApplicationProgramStaticExtension(),
        ApplicationProgramStaticExtension(ets_download_plugin=_OTHER_PLUGIN),
        ApplicationProgramStaticExtension(ets_download_plugin=""),
        ApplicationProgramStaticExtension(ets_download_plugin="unreadable"),
        ApplicationProgramStaticExtension(ets_ui_plugin=_SWAPPER),
    ],
    ids=["none", "no plug-in", "another", "empty", "unreadable", "only a UI plug-in"],
)
@pytest.mark.parametrize(
    ("order", "expected"),
    [
        (None, "0001f40000000000"),
        (_BIG, "0001f40000000000"),
        (_LITTLE, "00f4010000000000"),
    ],
    ids=["no options", "big", "little"],
)
def test_without_the_byte_swapper_the_options_decide(
    extension: ApplicationProgramStaticExtension | None,
    order: ApplicationProgramStaticOptionsParameterByteOrder | None,
    expected: str,
) -> None:
    app, idx = _program(16, "500")
    app.static.extension = extension
    if order is not None:
        app.static.options = ApplicationProgramStaticOptions(parameter_byte_order=order)

    memory = _memory(app, idx)

    assert memory == bytes.fromhex(expected)
    assert decode_memory_parameters(app, idx, {_SEG_ID: memory}) == {"P1": "500"}


def test_packing_values_does_not_load_the_vd_converter() -> None:
    code = (
        "import sys, xknxeditor.prod.parser_v2.encode, xknxeditor.prod.plugin_ids;"
        "sys.exit(any(m.startswith('xknxeditor.prod.vd') for m in sys.modules))"
    )
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
