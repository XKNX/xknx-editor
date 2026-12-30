"""The 10-byte frames of the B.E.G. DALI gateway."""

from __future__ import annotations

from dataclasses import replace

import pytest

from packages.dali.tests.beg_support import empty_project
from xknxeditor.dali.beg.blob import Gateway
from xknxeditor.dali.beg.editing import (
    add_virtual_devices,
    bind_device_number,
    set_group,
)
from xknxeditor.dali.beg.frames import (
    AdditionalInfo,
    AddressingFinished,
    AddressingStatus,
    BaseInfo,
    ColourTemperatureRange,
    ControlCode,
    SerialNumber,
    beg_command_frame,
    beg_value_frame,
    binding_device_frames,
    binding_frames,
    bus_index,
    cd_address,
    cd_frame,
    cg_address,
    cg_frame,
    confirm_device_type,
    control_bytes_frame,
    control_frame,
    decode_command_answer,
    decode_control_answer,
    decode_info_frame,
    decode_status,
    device_index,
    device_present,
    hardware_version,
    object_index,
    present_indexes,
    unbinding_frames,
)


def _frame(*values: int) -> bytes:
    return bytes([*values, *([0] * (10 - len(values)))])


def test_addresses() -> None:
    assert [cg_address(a) for a in (0, 5, 63, 0x83, 0x8F, 254)] == [
        0x01, 0x0B, 0x7F, 0x87, 0x9F, 0xFF,
    ]  # fmt: skip
    assert [cg_address(a, command=False) for a in (5, 0x83, 254)] == [0x0A, 0x86, 0xFE]
    assert [cd_address(a) for a in (5, 0x94, 254, 253)] == [0x0B, 0xA9, 0xFF, 0xFD]


def test_dali_command_frames() -> None:
    assert cg_frame(0, 0x0B, 0x2A) == _frame(0x01, 0x32, 0x0B, 0x2A)
    assert cg_frame(1, 0x0B, 0x2A, twice=True) == _frame(0x15, 0x22, 0x0B, 0x2A)
    assert cd_frame(0, 0xFF, 0xFE, 0x1D, twice=True) == _frame(
        0x05, 0x23, 0xFF, 0xFE, 0x1D
    )
    assert cd_frame(2, 0x0B, 0xFE, 0x00) == _frame(0x21, 0x33, 0x0B, 0xFE)


def test_beg_frames() -> None:
    assert beg_command_frame(0, 254, 0x02) == _frame(0x01, 0x3B, 0xFF, 0x02, 0xFF)
    assert beg_command_frame(0, 5, 0x5F, cd=False) == _frame(
        0x01, 0x3B, 0x0A, 0x5F, 0xFF
    )
    assert beg_value_frame(0, 5, 3, (1, 2, 3)) == _frame(
        0x05, 0x2E, 0x0A, 0x03, 1, 2, 3, 0xFF
    )
    assert beg_value_frame(1, 5, 0, (7,), cd=False) == _frame(
        0x11, 0x3E, 0x0B, 0x00, 7, 0, 0, 0xFF
    )
    assert beg_value_frame(0, 5, 46, ())[:2] == bytes([0x05, 0x2E])
    assert beg_value_frame(0, 5, 47, ())[:2] == bytes([0x01, 0x3E])


def test_control_frames() -> None:
    assert control_frame(1, ControlCode.START_ADDRESSING, 0xFFFFFFFF) == bytes(
        [0x13, 6, 1, 0x01, 0xFF, 0xFF, 0xFF, 0xFF, 0, 0]
    )
    assert control_frame(0, ControlCode.EXTEND_QUERY_TIME, 0x0102) == _frame(
        0x03, 6, 1, 0xF1, 0x02, 0x01
    )
    assert control_bytes_frame(0, 0xFC, (1, 2, 3, 4, 5, 6)) == bytes(
        [0x03, 6, 1, 0xFC, 1, 2, 3, 4, 5, 6]
    )
    with pytest.raises(ValueError, match="six"):
        control_bytes_frame(0, 0xFC, (1, 2))


def _bound_gateway(main_type: int = 2) -> Gateway:
    project = add_virtual_devices(empty_project(main_type=main_type), 0, 2)
    project = set_group(project, 1, 2, True)
    project = set_group(project, 1, 9, True)
    project = bind_device_number(project, 1, 5)
    gateway = project.gateways[0]
    lamp, spare = gateway.devices
    lamp = replace(
        lamp, virtual=False, short_address=3, min_level=7, next_type1=6, next_type2=8
    )
    return replace(gateway, devices=(lamp, spare))


def test_binding_download() -> None:
    frames = binding_frames(_bound_gateway())
    assert frames == (
        _frame(0x03, 6, 1, 0xFB),
        _frame(0x03, 6, 1, 0xFC, 4, 3, 0, 7, 6, 0),
        _frame(0x03, 6, 1, 0xFD, 4, 0x04, 0x02, 12, 0, 0),
        _frame(0x03, 6, 1, 0x64, 4, 0x8C, 0x0A, 0x87, 0x19, 0),
        _frame(0x03, 6, 1, 0xFE),
    )


def test_binding_of_one_device() -> None:
    gateway = _bound_gateway(main_type=3)
    lamp = replace(gateway.devices[0], tc_min=0, tc_max=65535, line=1)
    frames = binding_device_frames(gateway, lamp, single=True)
    assert frames[1] == _frame(0x13, 6, 1, 0xFD, 4, 0x04, 0x02, 8, 0, 0)
    assert frames[2] == _frame(0x13, 6, 1, 0x64, 4, 0x8C, 0x0A, 0x64, 0x19, 0)
    assert frames[3] == _frame(0x13, 6, 1, 0xF0, 4)
    assert binding_device_frames(gateway, gateway.devices[1]) == ()
    assert binding_device_frames(gateway, replace(lamp, virtual=True)) == ()
    assert binding_device_frames(gateway, replace(lamp, short_address=255)) == ()


def test_unbinding() -> None:
    assert unbinding_frames(0, 5) == (
        _frame(0x03, 6, 1, 0xEF, 4),
        _frame(0x03, 6, 1, 0xF0, 4),
    )


def test_command_answers() -> None:
    answer = decode_command_answer(_frame(0x02, 0x75, 2, 0xAB, 0x0B, 0xA0, 0))
    assert answer is not None and answer.received
    assert (answer.bus, answer.beg, answer.data) == (0, False, b"\xab")
    assert (answer.address, answer.command, answer.command2) == (0x0B, 0xA0, 0)
    beg = decode_command_answer(_frame(0x12, 0x86, 2, 1, 2, 0x0B, 0x5F, 0xFF))
    assert beg is not None and beg.beg and beg.bus == 1 and beg.data == b"\x01\x02"
    missing = decode_command_answer(_frame(0x02, 0x74, 1, 0x0B, 0xA0, 0))
    assert missing is not None and not missing.received and missing.data == b""
    assert decode_command_answer(_frame(0x04, 0x75)) is None
    assert decode_command_answer(_frame(0x02, 0x72)) is None
    assert decode_command_answer(b"\x02\x75") is None


def test_control_answers() -> None:
    answer = decode_control_answer(_frame(0x14, 0x05, 0x01, 0x04, 0x11, 0x22, 0x33))
    assert answer is not None
    assert (answer.bus, answer.address, answer.code) == (1, 1, 4)
    assert answer.data == b"\x11\x22\x33"
    assert decode_control_answer(_frame(0x04, 0x85, 1, 4)) is None
    assert decode_control_answer(_frame(0x04, 0x02, 1, 4)) is None


def test_device_types_from_next_types() -> None:
    assert confirm_device_type(3, 5) == 5
    assert confirm_device_type(20, 6) == 6
    assert confirm_device_type(6, 20) == 6
    assert confirm_device_type(101, 102) == 102
    assert confirm_device_type(115, 101) == 101
    assert confirm_device_type(115, 130) == 255


def test_information_frames() -> None:
    base = decode_info_frame(_frame(0x02, 0x20, 70, 0xFF, 23, 1, 20, 6))
    assert base == BaseInfo(6, True, 6, 0xFF, 1, 20, 6, 2, 3)
    base = decode_info_frame(_frame(0x02, 0x20, 4, 8, 0, 0, 0, 0, 1, 5))
    assert base == BaseInfo(4, False, 8, 8, 0, 0, 0, 1, 5)
    finished = decode_info_frame(_frame(0x02, 0x20, 0xFF, 7))
    assert finished == AddressingFinished(7) and finished.failed
    assert not AddressingFinished(4).failed
    info = decode_info_frame(_frame(0x02, 0xB0, 3, 0x01, 0x6B, 0x8C, 9, 8, 7, 2))
    assert info == AdditionalInfo(3, False, 93068, 9, 8, 7, 2)
    info = decode_info_frame(_frame(0x02, 0xB0, 65, 0x65, 0xEC, 0x88))
    assert isinstance(info, AdditionalInfo) and info.part_number == 93396 and info.cd
    # The conversion truncates toward zero like an integer division in the app.
    info = decode_info_frame(_frame(0x02, 0xB0, 0, 0x01, 0x86, 0xA0))
    assert isinstance(info, AdditionalInfo) and info.part_number == -564572
    tc = decode_info_frame(_frame(0x02, 0xF0, 1, 0x01, 0x72, 0x00, 0x99))
    assert tc == ColourTemperatureRange(1, False, 2702, 6535)
    assert decode_info_frame(_frame(0x02, 0xF0, 1)) == ColourTemperatureRange(
        1, False, 0, 0
    )
    serial = decode_info_frame(_frame(0x04, 0x80 | 66, 1, 0, 0, 0, 0, 1, 0, 0))
    assert serial == SerialNumber(2, True, 1, 256)
    assert decode_info_frame(_frame(0x02, 0x70)) is None
    assert decode_info_frame(_frame(0x04, 0x05)) is None
    assert decode_info_frame(b"") is None


def test_presence_status_and_hardware() -> None:
    assert device_present(_frame(1, 0x20, 0, 0, 23))
    assert not device_present(_frame(0, 0x20, 0, 0, 23))
    assert not device_present(_frame(1, 0x20, 5, 0, 0, 9))
    cg = bytes([0b101, 0, 0, 0, 0, 0, 0, 0x80])
    assert present_indexes(cg, bytes([1, 0, 0, 0, 0, 0, 0, 0])) == (0, 2, 63, 64)
    assert present_indexes(b"") == ()
    assert decode_status(_frame(1, 0, 0, 3)) == AddressingStatus(True, 3)
    assert decode_status(_frame()) == AddressingStatus(False, 0)
    assert decode_status(b"") == AddressingStatus(False, 0)
    assert hardware_version(bytes([0, 0, 0x74, 22, 0, 0])) == "2.2"
    assert hardware_version(bytes([0, 0, 0x74, 5, 0, 0])) == "1.2"
    assert hardware_version(bytes([0, 0, 0x75, 22, 0, 0])) is None
    assert hardware_version(bytes([0, 0, 0x74, 99, 0, 0])) is None
    assert (object_index("1.2"), object_index("2.0")) == (101, 7)
    assert (device_index(0, 0), device_index(1, 64), bus_index(1)) == (1, 129, 2)
