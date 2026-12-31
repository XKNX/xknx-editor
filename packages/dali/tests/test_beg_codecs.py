"""How parameter values map to DALI answer and write bytes."""

from __future__ import annotations

import pytest

from xknxeditor.dali.beg.blob import ParameterRow
from xknxeditor.dali.beg.catalog import ParameterDefinition
from xknxeditor.dali.beg.codecs import (
    DAPC_TO_PERCENT,
    PERCENT_TO_DAPC,
    dapc_to_percent,
    decode_parameter,
    encode_parameter,
    memory_location,
    percent_to_dapc,
)
from xknxeditor.dali.beg.data.parameters import PARAMETERS
from xknxeditor.dali.beg.parameters import default_row


def _definition(
    *codes: int,
    name: str = "LNG_PARAM_X",
    section: str = "LNG_PARAM_VALUE",
    read_type: str = "",
    instance: int | None = None,
) -> ParameterDefinition:
    return ParameterDefinition(
        id=1,
        name=name,
        minimum=0,
        maximum=255,
        default=0,
        ui_type="",
        radio_values="",
        section=section,
        category=0,
        read_type=read_type,
        write_type="",
        codes=codes,
        dca=True,
        multiple="",
        instance=instance,
    )


def _row(value: int) -> ParameterRow:
    return ParameterRow("LNG_PARAM_VALUE", "LNG_PARAM_X", value)


def test_level_tables() -> None:
    assert len(PERCENT_TO_DAPC) == 101 and len(DAPC_TO_PERCENT) == 255
    assert list(PERCENT_TO_DAPC) == sorted(PERCENT_TO_DAPC)
    assert list(DAPC_TO_PERCENT) == sorted(DAPC_TO_PERCENT)
    assert (PERCENT_TO_DAPC[1], PERCENT_TO_DAPC[50], PERCENT_TO_DAPC[100]) == (
        86,
        228,
        254,
    )
    assert (DAPC_TO_PERCENT[100], DAPC_TO_PERCENT[101], DAPC_TO_PERCENT[228]) == (
        1,
        2,
        49,
    )
    assert (dapc_to_percent(254), dapc_to_percent(255)) == (100, 101)
    assert (percent_to_dapc(100), percent_to_dapc(101), percent_to_dapc(0)) == (
        254,
        255,
        0,
    )
    assert all(dapc_to_percent(percent_to_dapc(p)) == p for p in (0, 1, 100, 101))


def test_level_parameter() -> None:
    level = _definition(253)
    assert decode_parameter(level, [254]) == 100
    assert decode_parameter(level, [255]) == 101
    assert decode_parameter(level, []) == 0
    assert encode_parameter(level, _row(50)) == (228,)
    assert encode_parameter(level, _row(101)) == (255,)


def test_fade_time_and_rate() -> None:
    time, rate = _definition(20), _definition(21)
    assert (decode_parameter(time, [0x75]), decode_parameter(rate, [0x75])) == (7, 5)
    assert encode_parameter(time, _row(7)) == (7,)
    assert encode_parameter(rate, _row(5), (7,)) == (7, 5)


def test_nibbles() -> None:
    assert decode_parameter(_definition(10), [0x21, 0x43]) == 1
    assert decode_parameter(_definition(11), [0x21, 0x43]) == 2
    assert decode_parameter(_definition(13), [0x21, 0x43]) == 4
    assert decode_parameter(_definition(13), [0x21]) is None
    assert encode_parameter(_definition(12), _row(3), (0x21,)) == (0x21, 0x03)
    assert encode_parameter(_definition(13), _row(4), (0x21, 0x03)) == (0x21, 0x43)


def test_push_button_actions_round_trip() -> None:
    for code, count in ((30, 15), (31, 17), (32, 15)):
        definition = _definition(code)
        for value in range(count):
            data = encode_parameter(definition, _row(value), (0, 0))
            assert decode_parameter(definition, data) == value, (code, value)
    assert decode_parameter(_definition(30), [13]) == 1
    assert decode_parameter(_definition(30), [15]) is None
    assert decode_parameter(_definition(32), [0, 15]) == 0
    assert decode_parameter(_definition(31), [0]) is None
    short = encode_parameter(_definition(30), _row(1))
    assert encode_parameter(_definition(31), _row(0), short) == (13, 14)


def test_time_and_sixteen_bit_values() -> None:
    follow_up = _definition(60)
    assert decode_parameter(follow_up, [9, 2, 5]) == 125
    assert encode_parameter(follow_up, _row(125)) == (0, 2, 5)
    assert encode_parameter(follow_up, _row(61), (9, 0, 0)) == (9, 1, 1)
    assert decode_parameter(_definition(256), [1, 2]) == 258
    assert encode_parameter(_definition(256), _row(258)) == (1, 2)
    assert decode_parameter(_definition(40), [1, 2]) == 258
    assert decode_parameter(_definition(2004, 2005), [1, 2]) == 258
    assert encode_parameter(_definition(2004, 2005), _row(258)) == (1, 2)


def test_colour_temperatures() -> None:
    tc = _definition(80)
    assert decode_parameter(tc, [0x01, 0x72]) == 2702
    assert decode_parameter(tc, [255, 0]) == 255
    assert decode_parameter(tc, [0, 0]) == 6535
    assert encode_parameter(tc, _row(2702)) == (0x72, 0x01)
    assert encode_parameter(_definition(128), _row(2700)) == (0x72, 0x01, 1, 0)
    assert encode_parameter(_definition(130), _row(0)) == (0xFA, 0x00, 0, 0)
    assert decode_parameter(_definition(128), [1, 2]) is None


def test_bytes_memory_and_instances() -> None:
    assert decode_parameter(_definition(2), [4, 5, 6]) == 6
    assert decode_parameter(_definition(5), [4]) is None
    assert encode_parameter(_definition(2), _row(9)) == (0, 0, 9)
    assert encode_parameter(_definition(1), _row(9), (4, 5, 6)) == (4, 9, 6)
    assert decode_parameter(_definition(2019), [7]) == 7
    assert decode_parameter(_definition(2019), []) is None
    assert encode_parameter(_definition(2019), _row(7), (1, 2)) == (7,)
    assert memory_location(2019) == (2, 19)
    active = _definition(255, name="LNG_PARAM_INSTANCE_ACTIVE1", instance=1)
    assert decode_parameter(active, []) == 1
    assert encode_parameter(active, _row(0)) == (1,)
    report = _definition(0, name="LNG_PARAM_INSTANCE_REPORT_TIME0", instance=0)
    assert encode_parameter(report, _row(30), (1, 2)) == (30,)
    scene = _definition(0, name="LNG_PARAM_SCENE_1", section="LNG_PARAM_SBA_1")
    assert decode_parameter(scene, [254]) == 100


def test_group_bits_come_from_a_binary_answer() -> None:
    group = _definition(2, read_type="CG_QUERY_GROUP_0_7")
    assert decode_parameter(group, [0b100]) == 1
    assert decode_parameter(group, [0b011]) == 0


def test_unsupported_codes() -> None:
    assert decode_parameter(_definition(1, 2, 3), [1, 2, 3]) is None
    with pytest.raises(ValueError, match="byte codes"):
        encode_parameter(_definition(1, 2, 3), _row(1))
    with pytest.raises(ValueError, match="byte code 300"):
        encode_parameter(_definition(300), _row(1))


def test_every_visible_parameter_can_be_encoded() -> None:
    for definition in PARAMETERS:
        if definition.dca:
            data = encode_parameter(definition, default_row(definition))
            assert all(0 <= byte <= 0xFFFF for byte in data), definition.key
