"""The SmartSensor reconstruction: reading the device back and rebuilding its records.

The synthetic expectations are written out from the memory layouts, not produced by the
code under test. The original project and compiler output are optional local test data.
"""

import ast
import re
import struct
import zipfile
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path

import pytest
from lkext_bootloader_support import FakeEcon1Device, Pauses
from lkext_smartsensor_compiler_support import DEVICE, ORACLE, PROJECT
from xknx.exceptions import ManagementConnectionTimeout

from xknxeditor.vendor.lkext import Record, RecordType, read_blob
from xknxeditor.vendor.lkext.bootloader import MemoryType
from xknxeditor.vendor.lkext.records import LkExtError
from xknxeditor.vendor.lkext.smartsensor import recover
from xknxeditor.vendor.lkext.smartsensor.catalog import labels
from xknxeditor.vendor.lkext.smartsensor.charset import convert_charset
from xknxeditor.vendor.lkext.smartsensor.compiler import UNIQUE_ID_SIZE, compile_device
from xknxeditor.vendor.lkext.smartsensor.model import Text
from xknxeditor.vendor.lkext.smartsensor.recover import (
    FRAMEWORK,
    Default,
    DeviceImage,
    Expected,
    Reconstruction,
    ReconstructionError,
    RecoverError,
    read_device,
    reconstruct,
    with_framework,
)
from xknxeditor.vendor.lkext.smartsensor.recover_base import (
    Failed,
    View,
    catalog_text,
    modules,
)
from xknxeditor.vendor.lkext.x19 import read_x19

T = RecordType

# The layout of the synthetic images: object table, link table, module table and the room
# unit module in the UP controller.
OBJECTS, LINKS, MODULES, RBG = 0x6100, 0x6500, 0x6E00, 0x7000
CONTROLLER, LOGIC, PUSH_BUTTONS = 0x7800, 0x7A00, 0x7C00
# The room unit module's push-button header and keys.
HEADER, KEYS = RBG + 0x5C4, RBG + 0x5D0
OK_TEXT = 0x13000


class Image:
    """A device image with an object table, an empty link table, a module table and the
    room unit module; the line of the text "Ok" points to a text. The UP controller and
    the BCU are erased (0xFF), the room unit's memories zero."""

    def __init__(self) -> None:
        self.user = bytearray(b"\xff") * (0x871E - 0x6000)
        self.flash = bytearray(0x1DE00 - 0x10000)
        self.bcu = bytearray(b"\xff") * (0x1FB - 0x116)
        self.bcu[0] = 1
        self.modules: list[tuple[int, int]] = [(RBG, 0x0043)]
        self.put(0x6000, bytes(0x34))
        for offset, address in ((8, OBJECTS), (0xC, LINKS), (0x20, MODULES)):
            self.put(0x6000 + offset, address.to_bytes(4, "little"))
        self.put(OBJECTS, bytes(0x3C2))
        self.put(LINKS, bytes(2))
        self.put_flash(0x11179 + 2, b"\x01")
        self.put_flash(0x113A9, b"\x00" + OK_TEXT.to_bytes(4, "little"))
        self.put_flash(OK_TEXT, b"Ok\0ok\0")

    def put(self, address: int, data: bytes) -> None:
        self.user[address - 0x6000 : address - 0x6000 + len(data)] = data

    def put_flash(self, address: int, data: bytes) -> None:
        self.flash[address - 0x10000 : address - 0x10000 + len(data)] = data

    def image(self) -> DeviceImage:
        table = len(self.modules).to_bytes(2, "little")
        for base, kind in self.modules:
            table += (base // 2).to_bytes(2, "little")
            self.put(base, kind.to_bytes(2, "little"))
        self.put(MODULES, table)
        return DeviceImage(
            bytes(self.bcu),
            bytes(self.user[:0x34]),
            bytes(self.user[0x34:]),
            bytes(self.flash),
            bytes(0x29A - 0x100),
        )


def of_type(result: Reconstruction, record_type: int) -> list[Record]:
    return [r for r in result.records if r.record_type == record_type]


def children(result: Reconstruction, parent: Record) -> list[Record]:
    return [r for r in result.records if r.parent == parent.handle]


def chain(result: Reconstruction, record: Record) -> list[Record]:
    """``record`` and its continuation records."""
    by_handle = {r.handle: r for r in result.records}
    found = [record]
    while found[-1].next:
        found.append(by_handle[found[-1].next])
    return found


def objects(result: Reconstruction, parent: Record) -> list[Record]:
    return [r for r in children(result, parent) if r.record_type == T.COM_OBJECT]


def lines(result: Reconstruction) -> list[str]:
    """The default lines as the plug-in's closing message has them."""
    return [default.german for default in result.defaults]


def test_view_reads_little_and_big_endian_and_stops_at_its_end() -> None:
    view = View(b"\x01\x02\x03\x04\xa5", 0x100)
    assert (view.word(0), view.dword(0), view.word_at(0x102)) == (
        0x0201,
        0x04030201,
        0x0403,
    )
    assert View(view.data, 0x100, big_endian=True).word(0) == 0x0102
    assert (view.bits(4, 5, 3), view.bits_at(0x104, 0, 4)) == (5, 5)
    part = view.sub(0x101, 4, 2)
    assert part.word(0) == 0x0302
    with pytest.raises(Failed):
        part.byte(2)
    with pytest.raises(Failed):
        view.dword(2)


def test_minimal_image() -> None:
    result = reconstruct(Image().image(), system_name="SmartSensor")
    system, folder = result.records[:2]
    (room,) = of_type(result, T.ROOM_CONTROL_UNIT)
    assert (system.record_type, system.name, system.parent, system.system) == (
        T.SYSTEM,
        "SmartSensor",
        0,
        system.handle,
    )
    assert (folder.record_type, folder.parent, folder.params[0]) == (
        T.INTERNAL_ADDRESS_FOLDER,
        0,
        0x32,
    )
    assert (room.record_type, room.parent) == (T.ROOM_CONTROL_UNIT, system.handle)
    for record_type, number in (
        (T.SOFTWARE_MODULE_FOLDER, 0x28),
        (T.HARDWARE_MODULE_FOLDER, 0x2D),
    ):
        (root,) = of_type(result, record_type)
        assert (root.name, root.parent, root.params[0]) == (
            "Raumtemperaturregler-Funktion",
            system.handle,
            number,
        )
    # The date order 0 and the line arrangement without used lines stand for nothing.
    assert "Raumbediengerät: Datum = TT.MM.JJ" in lines(result)
    assert (
        Default("Raumbediengerät", Text("Date", "Datum"), Text("DD.MM.YY", "TT.MM.JJ"))
        in result.defaults
    )
    assert "Display-Ebene 0: Darstellung der Zeilen = Zeilenanordnung 1" in lines(
        result
    )
    assert result.sections == ()


@pytest.mark.parametrize(
    ("raw", "hours_24", "am_pm"),
    [(0b010, 0, False), (0b110, 0, True), (0b011, 1, False)],
)
def test_time_format(raw: int, hours_24: int, am_pm: bool) -> None:
    image = Image()
    image.put_flash(0x10C28, bytes((raw,)))
    (room,) = of_type(reconstruct(image.image()), T.ROOM_CONTROL_UNIT)
    assert (room.params[4], room.bools[3]) == (hours_24, am_pm)


def test_catalog_text_is_the_catalog_text_of_a_german_text() -> None:
    assert catalog_text("Datum") == Text("Date", "Datum")
    # Of the patterns that match, the one with the most fixed text.
    assert catalog_text("Wippe 2") == Text("Rocker {n}", "Wippe {n}")(n="2")
    rocker = catalog_text("Wippe 3 gesperrt?")
    assert isinstance(rocker, Text)
    assert (rocker.en, rocker.de) == ("Rocker 3 blocked?", "Wippe 3 gesperrt?")
    # A German text with two English ones, a number and an unknown text stay as they are.
    for text in ("Schrittweite", "14", "Kein Katalogtext"):
        assert catalog_text(text) == text
    known = Text("Step width", "Schrittweite")
    assert catalog_text(known) is known


_NUMBER = re.compile(r"-?\d+")
# The calls that write a default line and where their parameter and value arguments start
# (from the end for the default lines themselves and pick).
_DEFAULT_ARGUMENTS = {
    "default": -2,
    "pick": -2,
    "bounded": 4,
    "x": 1,
    "x_position": 4,
    "_in_range": 6,
    "_minutes": 4,
}


def _default_texts() -> list[tuple[str, int, ast.expr]]:
    """The parameter and value arguments of the calls that write a default line: file, line
    and the argument."""
    found: list[tuple[str, int, ast.expr]] = []
    for path in sorted(Path(recover.__file__).parent.glob("recover*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            start = _DEFAULT_ARGUMENTS.get(name)
            if start is not None:
                found += [(path.name, node.lineno, arg) for arg in node.args[start:]]
    return found


def test_every_literal_default_text_is_a_catalog_text() -> None:
    german = labels()
    unknown: list[str] = []
    for file, line, arg in _default_texts():
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            # x_position puts the column limit in.
            text = arg.value.replace("%d", "20")
            if not _NUMBER.fullmatch(text) and catalog_text(text) == text:
                unknown.append(f"{file}:{line} {text!r}")
        elif (
            isinstance(arg, ast.Call)
            and getattr(arg.func, "id", "") == "Text"
            and all(isinstance(a, ast.Constant) for a in arg.args)
        ):
            english, text = (a.value for a in arg.args if isinstance(a, ast.Constant))
            if german.get(english) != text:
                unknown.append(f"{file}:{line} Text({english!r}, {text!r})")
    assert not unknown


def test_background_image_is_the_section_the_plugin_saves() -> None:
    image = Image()
    image.put_flash(0x108FD, b"\x01\x01\x01")
    (section,) = reconstruct(image.image()).sections
    assert section.tag == "Image"
    (inner,) = section.sections()
    (name, (key, bitmap)) = inner.pairs()
    assert (name, key) == (("Name", "RecoBckGndImage"), "Value")
    assert bitmap.startswith("424D")


def _no_room_unit_module(image: Image) -> None:
    image.modules = [(CONTROLLER, 0x0010)]


def _object_table_outside(image: Image) -> None:
    image.put(0x6008, (0x8600).to_bytes(4, "little"))


def _ok_line_without_data_point(image: Image) -> None:
    image.put_flash(0x11179 + 2, b"\x00")


@pytest.mark.parametrize(
    ("change", "vendor_text"),
    [
        (
            _no_room_unit_module,
            "Der Daten-Manager für die Raumbediengerät-Modulparameter im UP-Controller "
            "konnte nicht erstellt werden.",
        ),
        (
            _object_table_outside,
            "Der Daten-Manager für die Objekte konnte nicht erstellt werden.",
        ),
        (
            _ok_line_without_data_point,
            "Bei der Rekonstruktion der Raumbediengerät-Parameter ist ein Fehler "
            "aufgetreten.",
        ),
    ],
)
def test_reconstruction_errors(
    change: Callable[[Image], None], vendor_text: str
) -> None:
    image = Image()
    change(image)
    with pytest.raises(ReconstructionError) as caught:
        reconstruct(image.image())
    assert caught.value.vendor_text == vendor_text


@pytest.mark.parametrize(("raw", "polarity"), [(0b10, 0), (0b00, 1)])
def test_polarity_of_the_common_output(raw: int, polarity: int) -> None:
    image = Image()
    image.modules.append((CONTROLLER, 0x0010))
    parameters = bytearray(0xDC)
    # Heating and cooling with a common output, its polarity in bit 1.
    parameters[0x50 - 2] = 3
    parameters[0x56 - 2] = 1 << 7
    parameters[0x62 - 2] = raw
    image.put(CONTROLLER + 2, parameters)
    (outputs,) = of_type(reconstruct(image.image()), T.CONTROLLER_OUTPUT_STATUS)
    # The outputs for heating and for cooling hold the same polarity.
    assert outputs.params[5:7] == (polarity, polarity)


def test_an_image_needs_every_memory_in_full() -> None:
    image = Image().image()
    with pytest.raises(LkExtError, match="eeprom"):
        replace(image, eeprom=image.eeprom[:-1])


@pytest.mark.parametrize(
    ("raw", "mode", "reference", "flags", "default"),
    [
        # Bits 5-6 the mode, bit 4 the inverted polarity, bits 0-3 the rockers.
        (0x00, 2, 0, (1, 0, 0, 0, 0), None),
        (0x55, 0, 0, (0, 0, 1, 0, 1), None),
        (0x60, 1, 0, (1, 0, 0, 0, 0), None),
        (0x24, 3, 2, (1, 0, 0, 0, 0), None),
        (0x23, 3, 1, (1, 0, 0, 0, 0), "Sperren: Verhalten wie Wippe = Wippe 2"),
    ],
)
def test_lock_behaviour(
    raw: int,
    mode: int,
    reference: int,
    flags: tuple[int, ...],
    default: str | None,
) -> None:
    image = Image()
    image.put(HEADER + 2, bytes((raw,)))
    image.put(HEADER + 6, (7).to_bytes(2, "little"))
    result = reconstruct(image.image())
    (lock,) = of_type(result, T.PUSH_BUTTON_DISABLE)
    assert (lock.name, lock.params[0], lock.params[2], lock.params[3]) == (
        "Sperren",
        1,
        mode,
        reference,
    )
    assert tuple(int(flag) for flag in lock.bools[2:7]) == flags
    assert (
        (default in lines(result))
        if default
        else not any(line.startswith("Sperren:") for line in lines(result))
    )
    found = objects(result, lock)
    if mode == 2:
        assert not found
    else:
        (obj,) = found
        assert (obj.name, obj.strings[1], obj.params[3], obj.params[0]) == (
            "Tastsensor",
            "Sperren, EIS 1",
            7,
            -7900,
        )
        assert (obj.params[8], obj.bools[7]) == (0x19, True)


def _key(code: int, flags: int, first: int = 0xFFFF, status: int = 0xFFFF) -> bytes:
    """A 14-byte key block: function code, flag byte, objects at 6 and 0xC."""
    return (
        bytes((code, flags, 0, 0, 0, 0))
        + first.to_bytes(2, "little")
        + bytes(4)
        + status.to_bytes(2, "little")
    )


def test_keys_and_rockers() -> None:
    image = Image()
    image.put(HEADER, b"\x19")  # 4 keys
    image.put(
        KEYS,
        # Key 1 switches: press 3, release 1, LED 3.
        _key(0x01, 0b11_01_0_011, first=9)
        # Key 2 has no function, LED 1.
        + _key(0xFF, 0b00_00_0_001, status=11)
        # Keys 3 and 4 are rocker 2, switching left 3 / right 1, LEDs left 2 / right 0.
        + _key(0x01, 0b11_00_1_010, first=13, status=14)
        + _key(0x00, 0b01_00_0_000),
    )
    result = reconstruct(image.image())
    (actuation,) = of_type(result, T.PUSH_BUTTON_ACTUATION)
    assert actuation.params[:4] == (2, 0, 1, 2)
    first, second = of_type(result, T.BUTTON)
    by_handle = {r.handle: r for r in result.records}

    function = by_handle[first.params[2]]
    assert (first.name, first.params[0], first.params[3], first.params[4]) == (
        "Taste 1",
        1,
        1,
        1,
    )
    assert (function.record_type, function.name, function.parent) == (
        T.BUTTON_SWITCH,
        "Schalten/Tasten",
        first.handle,
    )
    assert (function.params[2], function.params[3], function.params[4]) == (3, 1, 3)
    (obj,) = objects(result, first)
    assert (obj.name, obj.strings[1], obj.params[3], obj.params[0], obj.params[8]) == (
        "Taste 1",
        "Schalten, EIS 1",
        9,
        -1100,
        3,
    )

    function = by_handle[second.params[2]]
    assert (function.record_type, function.params[2]) == (T.BUTTON_NONE, 1)
    (obj,) = objects(result, second)
    assert (obj.strings[1], obj.params[3], obj.params[0], obj.params[8]) == (
        "Status",
        11,
        -100,
        0x20,
    )

    (rocker,) = of_type(result, T.ROCKER)
    assert (rocker.name, rocker.params[0], rocker.params[3], rocker.params[4]) == (
        "Wippe 2",
        3,
        1,
        2,
    )
    function = by_handle[rocker.params[2]]
    assert (function.record_type, function.params[2]) == (T.ROCKER_SWITCH, 1)
    (obj,) = objects(result, rocker)
    assert (obj.params[3], obj.params[0], obj.params[8]) == (13, -1100, 3)
    (status,) = [
        r for r in children(result, rocker) if r.record_type == T.ROCKER_STATUS
    ]
    assert (status.name, status.params[2]) == ("Status Wippe", 1)
    (obj,) = objects(result, status)
    assert (obj.strings[1], obj.params[3], obj.params[0]) == ("Status", 14, -100)


def test_an_unused_first_key_leaves_the_second_key_of_its_pair() -> None:
    image = Image()
    image.put(HEADER, b"\x19")
    # Key 1 is unused; keys 2 to 4 switch.
    image.put(KEYS, _key(0xFF, 0) + _key(0x01, 0, first=9) + _key(0x01, 0) * 2)
    result = reconstruct(image.image())
    keys = of_type(result, T.BUTTON)
    assert [r.name for r in keys] == ["Taste 2", "Taste 3", "Taste 4"]
    assert [obj.params[3] for obj in objects(result, keys[0])] == [9]
    (actuation,) = of_type(result, T.PUSH_BUTTON_ACTUATION)
    assert actuation.params[2:4] == (1, 1)


def test_half_a_rocker_beside_an_unused_first_key_is_no_key() -> None:
    image = Image()
    image.put(HEADER, b"\x19")
    # The second slot says that it belongs to a rocker, and the first one is unused.
    image.put(KEYS, _key(0xFF, 0) + _key(0x01, 0b1_000) + _key(0x01, 0) * 2)
    result = reconstruct(image.image())
    assert of_type(result, T.ROCKER) == []
    assert [r.name for r in of_type(result, T.BUTTON)] == ["Taste 3", "Taste 4"]
    (actuation,) = of_type(result, T.PUSH_BUTTON_ACTUATION)
    assert actuation.params[2:4] == (0, 1)


def test_an_unused_rocker_is_told_apart_by_its_own_status_object() -> None:
    image = Image()
    image.put(HEADER, b"\x1a")  # 6 keys
    image.put(
        KEYS,
        # Rocker 1 with a status object, rocker 2 unused.
        _key(0x01, 0b11_00_1_010, first=9, status=10)
        + _key(0x01, 0b01_00_1_010, first=9, status=10)
        + _key(0xFF, 0) * 2
        # Key 5 without function, its LED always off; key 6 switches.
        + _key(0xFF, 0, status=11)
        + _key(0x01, 0, first=12),
    )
    result = reconstruct(image.image())
    (actuation,) = of_type(result, T.PUSH_BUTTON_ACTUATION)
    # The modes of the rockers: one rocker, unused, two keys.
    assert actuation.params[2:5] == (2, 0, 1)
    assert [r.name for r in of_type(result, T.BUTTON)] == ["Taste 5", "Taste 6"]
    numbers = [
        obj.params[3]
        for key in of_type(result, T.BUTTON)
        for obj in objects(result, key)
    ]
    assert numbers == [11, 12]


def test_push_button_module_with_alarm() -> None:
    image = Image()
    image.modules.append((PUSH_BUTTONS, 0x800F))
    # Byte 7: alarm (bit 5) without reset; byte 8: switching value; byte 9: value 1;
    # word 0xA: alarm object; byte 6: 2 keys.
    image.put(PUSH_BUTTONS + 6, b"\x18\x20\x00\x01" + (5).to_bytes(2, "little"))
    result = reconstruct(image.image())
    (root,) = of_type(result, T.HARDWARE_MODULE_FOLDER)
    (module,) = of_type(result, T.MODULE_ROCKERS)
    assert (module.name, module.parent, module.params[0], module.params[5]) == (
        "Modul Bedienwippen",
        root.handle,
        1,
        2,
    )
    assert (module.bools[2], module.bools[3], module.bools[4]) == (True, True, False)
    (obj,) = objects(result, module)
    assert (obj.name, obj.strings[1], obj.params[3], obj.params[0], obj.params[8]) == (
        "Alarmmeldung",
        "Schalten, EIS 1",
        5,
        5 - 1000,
        0x1E,
    )


def test_light_scenes() -> None:
    image = Image()
    image.put_flash(0x11132, b"\x20")  # scene 1 is used
    result = reconstruct(image.image())
    (function,) = of_type(result, T.SCENE_FUNCTION)
    assert (function.name, function.params[0]) == ("Lichtszenen-Funktion", 4)
    nodes = chain(result, function)[1:]
    assert len(nodes) == 24
    assert {node.name for node in nodes} == {
        f"Next from Lichtszenen-Funktion {function.handle}"
    }
    (scene,) = of_type(result, T.SCENE)
    assert (scene.name, scene.parent, scene.params[0]) == (
        "Lichtszene 1",
        function.handle,
        1,
    )
    names = [node.name for node in chain(result, scene)[1:]]
    assert names == [f"Next from Lichtszene 1 {scene.handle}"] * 12


@pytest.mark.parametrize(
    ("height", "text", "date"),
    [
        # Characters of single, double and four times the height: the columns 3 and 5 are
        # stored minus one, times the size of a character.
        (0, 2, 4),
        (1, 4, 8),
        (2, 8, 16),
    ],
)
def test_columns_of_large_level_0_lines(height: int, text: int, date: int) -> None:
    image = Image()
    # Line 1 shows the date (function code 3).
    image.put_flash(0x10C29, bytes((3 << 2 | height, 1 << 5, 0, text, date)))
    result = reconstruct(image.image())
    line = of_type(result, T.DISPLAY_LEVEL_0_LINE)[0]
    assert (line.params[7], line.params[4]) == (height, 2)
    assert (line.params[3], line.params[10]) == (3, 5)
    assert not any("X-Position" in message for message in lines(result))


LEVEL_1_LINES, LEVEL_2_LINES, DESCRIPTORS, DATA_POINTS = (
    0x10C49,
    0x10CA9,
    0x7B46,
    0x113A9,
)


def _line(function: int, flags: int, *rest: int) -> bytes:
    """A line parameter record: function code, flag byte (bits 5-6 the line type), data
    point number, X positions minus one."""
    return bytes((function << 2, flags, *rest)).ljust(8, b"\0")


def test_switch_line() -> None:
    image = Image()
    # A normal line (type 1) with password protection and the knob function, data point 2,
    # text at column 5, value at column 10.
    image.put_flash(LEVEL_1_LINES, _line(1, 0b0_01_1_0000, 2, 4, 9))
    image.put_flash(0x12858, b"Licht\0")
    image.put_flash(0x14258, b"Light\0")
    # The descriptor of line index 4 (level 1, line 1): a switch with object 0x30.
    image.put(DESCRIPTORS, bytes((13, 4, 0xFF, 0xFF, 0x30, 0, 0xFF, 0xFF)))
    image.put_flash(DATA_POINTS + 0x1A, b"\0" + (0x13100).to_bytes(4, "little"))
    image.put_flash(0x13100, b"Aus\0Off\0Ein\0On\0")
    result = reconstruct(image.image())
    (level,) = of_type(result, T.DISPLAY_LEVEL_1)
    (line,) = of_type(result, T.LINE)
    more = chain(result, line)[1]
    assert (line.name, line.parent, line.params[0], line.params[8]) == (
        "Zeile 1",
        level.handle,
        1,
        1,
    )
    assert (line.params[3], line.params[5], line.params[11]) == (5, 5, 0)
    assert (line.bools[3], line.bools[4], line.bools[5]) == (True, False, True)
    assert (line.strings[3], more.strings[3]) == ("Licht", "Light")
    assert more.name == f"Next from Zeile {line.handle}"
    by_handle = {r.handle: r for r in result.records}
    function = by_handle[line.params[4]]
    texts = chain(result, function)[1]
    assert (function.record_type, function.name, function.parent) == (
        T.FUNCTION_SWITCH,
        "Schalten",
        line.handle,
    )
    # Value 0 then 1, each in both languages; column 10; the knob selects.
    assert (function.strings[3], texts.strings[3]) == ("Aus", "Off")
    assert (function.strings[2], texts.strings[2]) == ("Ein", "On")
    assert (function.params[6], function.params[3], function.params[9]) == (10, 2, 0)
    (obj,) = objects(result, line)
    assert (obj.name, obj.strings[1], obj.params[3], obj.params[0], obj.params[8]) == (
        "Zeile 1",
        "Schalten, EIS 1",
        0x30,
        0x30 - 10,
        3,
    )
    (register,) = [r for r in children(result, line) if r.record_type == T.REGISTER]
    assert (register.name, register.params[7]) == ("Zeilenregister:Schalten, EIS 1", 1)


@pytest.mark.parametrize(
    ("condition", "value", "activation"),
    [
        # Stored as a comparison with 1: at least 1 is a 1 telegram, less than 1 a 0
        # telegram.
        (5, 1, 1),
        (4, 1, 0),
    ],
)
def test_switch_line_alarm(condition: int, value: int, activation: int) -> None:
    image = Image()
    image.put_flash(LEVEL_1_LINES, _line(1, 0b0_01_1_0000, 2))
    image.put(DESCRIPTORS, bytes((13, 4, 0xFF, 0xFF, 0x30, 0, 0xFF, 0xFF)))
    image.put_flash(DATA_POINTS + 0x1A, b"\0" + (0x13100).to_bytes(4, "little"))
    image.put_flash(0x13100, b"Aus\0Off\0Ein\0On\0")
    # Alarm 1 of data point 2: priority, value, condition, signal 2 with flashing light,
    # its own data point 7 (plus one).
    alarm = bytearray(0x16)
    alarm[0:2] = 3, 2
    alarm[6] = value
    alarm[0x0A] = 0x02 | condition << 2
    alarm[0x11] = 2 << 5 | 2
    alarm[0x15] = 8
    image.put_flash(0x125F2, alarm)
    image.put_flash(0x13CA0, b"Fenster\0")
    image.put_flash(0x156A0, b"Window\0")
    # The UP controller's alarm 1: acknowledge object 0x31, data point 7.
    image.put(0x8078, (0x31).to_bytes(2, "little") + bytes(0x16) + b"\x07" + bytes(13))
    result = reconstruct(image.image())
    (message,) = of_type(result, T.ALARM_MESSAGE)
    assert (message.name, message.strings[2:4]) == (
        "AlarmMeldung-Schalten",
        ("Fenster", "Window"),
    )
    assert message.params[14] == activation
    # Priority, light and signal.
    assert message.params[9:12] == (9, 2, 2)
    (line,) = of_type(result, T.LINE)
    assert [obj.params[3] for obj in objects(result, line)] == [0x30, 0x31]


@pytest.mark.parametrize(
    ("factor", "display_format"), [(100 / 255, 1), (360 / 255, 2), (1.0, 0)]
)
def test_scaled_value_line_keeps_its_factor(factor: float, display_format: int) -> None:
    image = Image()
    # A line showing a 1-byte value (data point type 5) without a bit number.
    image.put_flash(LEVEL_1_LINES, _line(1, 0b0_01_0_0010, 2))
    image.put(DESCRIPTORS, bytes((5, 4, 0xFF, 0xFF, 0x30, 0, 0xFF, 0xFF)))
    image.put_flash(DATA_POINTS + 0x1A + 0xD, struct.pack("<f", factor))
    result = reconstruct(image.image())
    (function,) = of_type(result, T.FUNCTION_VALUE)
    # EIS 6 and how it is shown: 0..100 %, 0..360 degrees or 0..255.
    assert (function.params[12], function.params[11]) == (3, display_format)
    (stored,) = struct.unpack("<d", struct.pack("<ii", *function.params[9:11]))
    assert stored == pytest.approx(factor)


def test_menu_item_with_submenu() -> None:
    image = Image()
    # Line 1 opens submenu 1 and is its heading at column 7; the submenu's line 2 has no
    # function.
    image.put_flash(LEVEL_1_LINES, _line(0, 0b0_01_0_0001, 0, 0, 6))
    image.put_flash(LEVEL_2_LINES + 8, _line(0x3F, 0b0_01_0_0000))
    result = reconstruct(image.image())
    first, second = of_type(result, T.LINE)
    (function,) = of_type(result, T.FUNCTION_MENU_ITEM)
    assert (function.parent, function.params[3], function.params[6]) == (
        first.handle,
        3,
        7,
    )
    assert function.bools[3]
    (submenu,) = of_type(result, T.DISPLAY_LEVEL_2)
    assert (submenu.name, submenu.parent, submenu.params[0]) == (
        "Display-Ebene 2-1",
        first.handle,
        1,
    )
    assert (second.parent, second.params[0], second.params[3], second.params[11]) == (
        submenu.handle,
        2,
        0,
        1,
    )


@pytest.mark.parametrize(
    ("lines", "points"),
    [
        # A submenu line that opens its own submenu again.
        ({LEVEL_1_LINES: _line(0, 0x20), LEVEL_2_LINES: _line(0, 0x20)}, {}),
        # A data point line without data point.
        ({LEVEL_1_LINES: _line(1, 0x20, 0)}, {}),
        # A data point line whose line index no descriptor has.
        ({LEVEL_1_LINES: _line(1, 0x20, 1)}, {}),
        # A data point of an unknown type.
        ({LEVEL_1_LINES: _line(1, 0x20, 1)}, {DESCRIPTORS: bytes((21, 4))}),
    ],
)
def test_a_line_that_cannot_be_read_fails_the_room_unit(
    lines: dict[int, bytes], points: dict[int, bytes]
) -> None:
    image = Image()
    for address, data in lines.items():
        image.put_flash(address, data)
    for address, data in points.items():
        image.put(address, data)
    with pytest.raises(ReconstructionError) as caught:
        reconstruct(image.image())
    assert caught.value.vendor_text == (
        "Bei der Rekonstruktion der Raumbediengerät-Parameter ist ein Fehler aufgetreten."
    )


def _gate(kind: int, inputs: int, lock: int = 0xFFFF) -> bytes:
    """A gate of the logic controller: 2 inputs at objects 0x20 and 0x21, output 0x22."""
    return (
        bytes((inputs << 4 | kind, 0x01, 0x05, 0x10))
        + (0x20).to_bytes(2, "little")
        + (0x21).to_bytes(2, "little")
        + bytes(12)
        + (0x22).to_bytes(2, "little")
        + lock.to_bytes(2, "little")
    )


def test_logic_gate() -> None:
    image = Image()
    image.modules += [(CONTROLLER, 0x0010), (LOGIC, 0x0011)]
    image.put(CONTROLLER + 2, bytes(0xDC))
    image.put(LOGIC + 4, _gate(1, 2))
    result = reconstruct(image.image())
    (controller,) = of_type(result, T.LOGIC_FOLDER)
    assert (controller.name, controller.params[0]) == ("Verknüpfungs-Kontroller", 5)
    # Gate 2 is not set (0xFF): the logic controller stops after gate 1.
    (gate,) = of_type(result, T.LOGIC_GATE)
    # OR, no lock object, lock and send behaviour 2, filter 3.
    assert (gate.name, gate.params[0], gate.params[3]) == ("Logikgatter", 1, 1)
    assert (gate.params[4], gate.params[5], gate.params[6], gate.params[8]) == (
        2,
        0,
        2,
        2,
    )
    assert gate.params[9] == 3
    inputs = of_type(result, T.LOGIC_GATE_INPUT)
    assert [(i.name, i.params[0], i.params[4]) for i in inputs] == [
        ("Eingang", 1, 2),
        ("Eingang", 2, 1),
    ]
    (output,) = of_type(result, T.LOGIC_GATE_OUTPUT)
    assert (output.name, output.params[0], output.params[3], output.params[4]) == (
        "Ausgang",
        9,
        1,
        1,
    )
    positions = [
        (obj.params[3], obj.params[0], obj.params[8])
        for parent in (*inputs, output)
        for obj in objects(result, parent)
    ]
    assert positions == [(0x20, 0x16, 0x1A), (0x21, 0x17, 0x1A), (0x22, 0x18, 0x1B)]
    # The push-button modules are reconstructed after the software modules.
    assert of_type(result, T.HARDWARE_MODULE_FOLDER)


def test_two_point_cooling_has_the_cooling_object() -> None:
    image = Image()
    image.modules.append((CONTROLLER, 0x0010))
    parameters = bytearray(0xDC)
    # The object words from 0xA0 on: only the cooling output, object 0x30.
    parameters[0xA0 - 2 :] = b"\xff" * (0xDE - 0xA0)
    parameters[0xC6 - 2 : 0xC8 - 2] = (0x30).to_bytes(2, "little")
    # Cooling with a 2-point controller, its hysteresis -0.6 K and 0.7 K.
    parameters[0x50 - 2] = 2
    parameters[0x56 - 2] = 2 << 2
    parameters[0x5D - 2 : 0x5F - 2] = b"\xfa\x07"
    image.put(CONTROLLER + 2, parameters)
    result = reconstruct(image.image())
    (controller,) = of_type(result, T.CONTROLLER_FUNCTION)
    more = chain(result, controller)[1]
    # Operating mode cooling, kind of regulation 2-point.
    assert (controller.params[3], controller.params[17]) == (1, 2)
    assert (more.params[8], more.params[6]) == (-6, 7)
    (obj,) = [
        obj for obj in objects(result, controller) if obj.name.startswith("Kühlen")
    ]
    assert (obj.strings[1], obj.params[3]) == ("Schaltende Stellgroesse, EIS 1", 0x30)


def test_unknown_gate_kind_and_lock_object() -> None:
    image = Image()
    image.modules += [(CONTROLLER, 0x0010), (LOGIC, 0x0011)]
    image.put(CONTROLLER + 2, bytes(0xDC))
    image.put(LOGIC + 4, _gate(0, 2, lock=0x23))
    result = reconstruct(image.image())
    (gate,) = of_type(result, T.LOGIC_GATE)
    assert (gate.params[4], gate.params[5]) == (2, 1)
    assert "Verknüpfungs-Kontroller: Art der Verknüpfung = ODER" in lines(result)
    (lock,) = objects(result, gate)
    assert (lock.strings[1], lock.params[3], lock.params[8]) == (
        "Sperrobjekt",
        0x23,
        0x19,
    )


# What the reconstruction of an original device's memories differs in from its records, by
# record type and position in the record's chain (None: every position). "Not read":
# fields read only under a condition the device does not meet, or never; they keep 0.
_DIFFERENT: dict[tuple[int, int | None], set[str]] = {
    # The project's name, compiler file number and version.
    (T.SYSTEM, 0): {"name", "P1", "P4", "P5", "P7", "B5", "S2"},
    # Param11: tone 2's volume 0 and 1 are written alike; Bool6 is not read.
    (T.ROOM_CONTROL_UNIT, 0): {"P1", "P11", "B6"},
    # Param1: the position (below); Param3/5/10/14: links into the project; Param6: not
    # read; Param18 and Bool8: constants of the reconstruction; Param19: a handle.
    (T.COM_OBJECT, 0): {"P1", "P3", "P5", "P6", "P10", "P14", "P18", "P19", "B8"},
    (T.COM_OBJECT, None): {"P14", "P19"},
    # Not read: standby and knob polarity, the brightness value, the password mask texts.
    (T.DISPLAY, 0): {"P5", "P14"},
    (T.DISPLAY, 1): {"P6"},
    (T.DISPLAY, 2): {"S3", "S4"},
    # Language 2 of four texts is read from the address of language 1.
    (T.DISPLAY, 4): {"S2", "S4"},
    (T.DISPLAY, 5): {"S2", "S4"},
    # Not read: the master value without its object, the value format of a line that shows
    # no value, the reference rocker outside its lock mode, a scene output's Param5.
    (T.DISPLAY_LEVEL_0, 0): {"P9"},
    (T.DISPLAY_LEVEL_0_LINE, 0): {"name", "P7", "P12", "P13"},
    (T.PUSH_BUTTON_DISABLE, 0): {"P4"},
    (T.SCENE, None): {"P5"},
    # Names the editor gave; Param3 of a key is a handle (below).
    (T.LINE, 0): {"name"},
    (T.BUTTON, 0): {"name", "P3"},
    (T.SCENE, 0): {"name"},
    (T.SOFTWARE_MODULE_FOLDER, 0): {"name"},
    (T.INTERNAL_ADDRESS_FOLDER, 0): {"name"},
    # The kinds of heating and cooling are constants, set for the stages in use only.
    (T.CONTROLLER_FUNCTION, 0): {"P17"},
    (T.CONTROLLER_FUNCTION, 1): {"P12", "P13"},
    # The logic controllers are counted from 1, the editor counts from 0.
    (T.LOGIC_FOLDER, 0): {"P1"},
} | {
    # The constant 2 of the scene outputs.
    (T.SCENE_FUNCTION, index): {"P5"}
    for index in range(1, 24, 2)
}

type _Path = tuple[tuple[int, int, int], ...]


def _tree(records: Iterable[Record]) -> dict[_Path, list[Record]]:
    """The records by their path from the root (record type, object number, occurrence
    among the siblings), each with its continuation records; without internal groups and
    the records the reconstruction does not make."""
    by_handle = {r.handle: r for r in records}
    below: defaultdict[int, list[Record]] = defaultdict(list)
    for r in by_handle.values():
        if r.record_type not in {T.CONTINUATION, T.INTERNAL_ADDRESS, *FRAMEWORK}:
            below[r.parent].append(r)
    tree: dict[_Path, list[Record]] = {}

    def walk(parent: int, path: _Path) -> None:
        seen: defaultdict[tuple[int, int], int] = defaultdict(int)
        for r in below[parent]:
            key = (r.record_type, r.params[3] if r.record_type == T.COM_OBJECT else 0)
            seen[key] += 1
            here = (*path, (*key, seen[key]))
            found = [r]
            while found[-1].next:
                found.append(by_handle[found[-1].next])
            tree[here] = found
            walk(r.handle, here)

    walk(0, ())
    return tree


def _fields(original: Record, rebuilt: Record) -> set[str]:
    """The fields two records differ in; continuation names hold handles and are left out."""
    columns = (
        ("P", original.params, rebuilt.params),
        ("B", original.bools, rebuilt.bools),
        ("S", original.strings, rebuilt.strings),
    )
    found = {
        f"{label}{i + 1}"
        for label, before, after in columns
        for i, (a, b) in enumerate(zip(before, after, strict=True))
        if a != b
    }
    if original.record_type != T.CONTINUATION and original.name != rebuilt.name:
        found.add("name")
    return found


FRESH = "P-044D/BinaryData/P-044D-0_DI-10_244.5FInfo.dat"


def _device(name: str) -> tuple[list[Record], bytes]:
    """The records of the original device ``name`` and its character set."""
    if not (PROJECT.is_file() and ORACLE.is_file()):
        pytest.skip("Optional original compiler output is not installed")
    with zipfile.ZipFile(PROJECT) as project:
        stream = read_blob(project.read(name)).stream
    assert stream is not None
    charset = stream.section("CharSet")
    assert charset is not None
    return list(stream.records), convert_charset(charset.content)


def _compiled(records: list[Record], charset: bytes) -> DeviceImage:
    output = compile_device(
        records, physical_address=0, unique_ids=bytes(UNIQUE_ID_SIZE), charset=charset
    )
    return DeviceImage.from_output(output)


def _memories(name: str) -> tuple[list[Record], bytes, DeviceImage]:
    """The original device's records, its character set and its memories: of the
    configured device as the original compiler wrote them, of the fresh one as compiled."""
    records, charset = _device(name)
    if name == DEVICE:
        return records, charset, DeviceImage.from_output(read_x19(ORACLE.read_bytes()))
    return records, charset, _compiled(records, charset)


@pytest.mark.parametrize("name", [DEVICE, FRESH])
def test_original_device_records(name: str) -> None:
    records, _, image = _memories(name)
    result = reconstruct(image)
    assert not result.defaults and not result.sections
    original, rebuilt = _tree(records), _tree(result.records)
    assert {p for p in original if p not in rebuilt} == set()
    assert [p[-1][0] for p in rebuilt if p not in original] == [
        T.HARDWARE_MODULE_FOLDER
    ]
    paths = {r[0].handle: p for p, r in rebuilt.items()}
    paths |= {r[0].handle: p for p, r in original.items()}
    for path, found in original.items():
        again = rebuilt[path]
        assert len(found) == len(again), path
        record_type = found[0].record_type
        for index, (a, b) in enumerate(zip(found, again, strict=True)):
            allowed = _DIFFERENT.get(
                (record_type, index), _DIFFERENT.get((record_type, None), set())
            )
            assert _fields(a, b) <= allowed, (path, index)
            # Both link an internal group, or none.
            assert bool(a.params[18]) == bool(b.params[18]), (path, index)
        if record_type == T.BUTTON:
            assert paths[found[0].params[2]] == paths[again[0].params[2]], path
        if record_type == T.COM_OBJECT and found[0].name != "Symbol Kühlen":
            # The editor adds the object number to every position, the reconstruction
            # only to those of the display units; "Symbol Kühlen" it places at -4990.
            a, b = found[0], again[0]
            assert a.params[0] in (b.params[0], b.params[0] + b.params[3]), path
    assert not {r.record_type for r in result.records} & FRAMEWORK
    groups = of_type(result, T.INTERNAL_ADDRESS)
    assert len(groups) == sum(r.record_type == T.INTERNAL_ADDRESS for r in records)
    assert {r.name for r in groups} == {"Neue interne Gruppe"}


def _upc(image: DeviceImage) -> tuple[View, View]:
    return View(image.upc, 0x6034), View(image.konfig, 0x6000)


def _links(image: DeviceImage) -> list[bytes]:
    """The entries (group, object number) of the link table, sorted."""
    upc, konfig = _upc(image)
    start = konfig.dword(0xC)
    return sorted(upc.block(start + 2 + 4 * i, 4) for i in range(upc.word_at(start)))


def _kept_apart(image: DeviceImage) -> dict[str, dict[int, int]]:
    """The bits, by memory and address, a compile of the reconstructed records may write
    differently: what the reconstruction does not read, language 2 of four texts and the
    order of the link table."""
    upc, konfig = _upc(image)
    rbg = next(modules(upc, konfig, 0x0043))
    links = konfig.dword(0xC)
    # Standby and knob polarities, the alarm value and byte 3 of the push-button header.
    kept = {rbg + 6: 0x80, rbg + 7: 0x40, rbg + 0xF: 0xFF, rbg + 0x5C7: 0xFF}
    kept |= dict.fromkeys(range(links + 2, links + 2 + 4 * upc.word_at(links)), 0xFF)
    # The password mask texts; language 2 of Zurück, Speichern, Alarmliste and
    # Alarmliste ist leer.
    flash: dict[int, int] = {}
    for base, slots in (
        (0x12800, (0xEF,)),
        (0x14200, (0xA0, 0xA9, 0xAA, 0xEB, 0xEC, 0xED, 0xEF)),
    ):
        for slot in slots:
            flash |= dict.fromkeys(
                range(base + 0x16 * slot, base + 0x16 * (slot + 1)), 0xFF
            )
    return {"upc": kept, "flash": flash}


@pytest.mark.parametrize("name", [DEVICE, FRESH])
def test_recompiled_reconstruction(name: str) -> None:
    """Compiling the reconstructed records writes the memories they came from."""
    records, charset = _device(name)
    image = _compiled(records, charset)
    again = _compiled(with_framework(reconstruct(image), records), charset)
    assert _links(again) == _links(image)
    kept = _kept_apart(image)
    for memory, start in (
        ("bcu", 0x116),
        ("konfig", 0x6000),
        ("upc", 0x6034),
        ("flash", 0x10000),
        ("eeprom", 0x100),
    ):
        masks = kept.get(memory, {})
        before, after = getattr(image, memory), getattr(again, memory)
        changed = [
            hex(start + i)
            for i, (a, b) in enumerate(zip(before, after, strict=True))
            if (a ^ b) & ~masks.get(start + i, 0)
        ]
        assert changed == [], memory


# Reading the device.
SYNC_RATE, CONFIG_DES = 0x10A, 0x110


SYSTEM = (0x0104, 0x0042, 0x020A)


def _bus_device(
    image: DeviceImage, *, mask: int = 0x0012, system: tuple[int, int, int] = SYSTEM
) -> "Device":
    device = Device(mask=mask, system=system)
    device.bcu[SYNC_RATE] = 0xC0
    device.bcu[CONFIG_DES] = 0xEE
    device.bcu[0x116:0x1FB] = image.bcu
    device.store(0, MemoryType.FLASH, 0x6000, image.konfig + image.upc)
    device.store(1, MemoryType.FLASH, 0x10000, image.flash)
    device.store(1, MemoryType.EEPROM, 0x100, image.eeprom)
    return device


class Device(FakeEcon1Device):
    """The fake device whose user memory reads fail ``failures`` times from the first read
    at ``fail_at`` on, and whose reads of the BCU or the mask fail at ``broken``."""

    def __init__(self, *, mask: int, system: tuple[int, int, int]) -> None:
        super().__init__(mask=mask, system=system)
        self.fail_at: int | None = None
        self.failures = 0
        self.broken: int | None = None

    async def read_device_descriptor(self) -> int:
        if self.broken == 0:
            raise ManagementConnectionTimeout("no response")
        return await super().read_device_descriptor()

    async def read_memory(self, address: int, size: int) -> bytes:
        if address == self.broken:
            raise ManagementConnectionTimeout("no response")
        return await super().read_memory(address, size)

    async def read_user_memory(self, address: int, size: int) -> bytes:
        if address == self.fail_at:
            self.fail_at = None
            self.fail_reads = self.failures
        return await super().read_user_memory(address, size)


async def test_read_device() -> None:
    image = Image().image()
    device = _bus_device(image)
    pauses = Pauses()
    progress: list[tuple[int, int]] = []
    found = await read_device(
        device,
        sleep=pauses,
        progress=lambda done, total: progress.append((done, total)),
    )
    assert found == image
    assert not pauses and device.running
    total = 0xE5 + 0x34 + 0x26EA + 0xDE00 + 0x19A
    assert progress[-1] == (total, total)
    assert [done for done, _ in progress] == sorted({done for done, _ in progress})
    # Identification, then each read of a controller's memory stops its application and
    # selects the memory; at the end the application runs again.
    codes = [frame[1] for frame in device.commands]
    assert codes[:2] == [0x43, 0x40]
    assert codes[2:6] == [0x41, 0x49, 0x4A, 0x43]
    assert device.commands[3:5] == [b"\xaa\x49\x00\x00", b"\xaa\x4a\x03"]
    assert codes[-2:] == [0x43, 0x42]
    assert ("memory read", 0x116, 0xE5) in device.log
    # The UP controller's user software in reads of 0xFF bytes, the room unit's flash in
    # reads of 0x100 bytes.
    assert codes.count(0x41) == 1 + 40 + 222 + 2


@pytest.mark.parametrize(
    ("mask", "system", "bcu", "vendor_text"),
    [
        (0x0705, SYSTEM, {}, "Die BCU hat die falsche Maskenversion."),
        (0x0012, SYSTEM, {SYNC_RATE: 0x00}, "Das Gerät hat die falsche SyncRate."),
        (0x0012, SYSTEM, {CONFIG_DES: 0x00}, "Das Gerät hat die falsche ConfigDes."),
        (
            0x0012,
            (0x0103, 0x0042, 0x020A),
            {},
            "Die Rekonstruktion wird vom Gerät nicht unterstützt.\r\n"
            "Der Vorhgang wird abgebrochen.",
        ),
        (
            0x0012,
            (0x0105, 0x0042, 0x020A),
            {},
            "Die installierte Plugin Software unterstützt das vorhandene Gerät nicht.\r\n"
            "Installieren Sie die neueste Plugin Software.",
        ),
        (0x0012, (0x0104, 0x0043, 0x020A), {}, "Falsche Geräte-Version"),
        (
            0x0012,
            (0x0104, 0x0042, 0x0209),
            {},
            "Die Firmware des zu rekonstruierenden Gerätes wird von der Plugin-Software "
            "nicht unterstützt.\nBitte installieren Sie eine aktuelle Plugin-Software.",
        ),
    ],
)
async def test_identification(
    mask: int, system: tuple[int, int, int], bcu: dict[int, int], vendor_text: str
) -> None:
    device = _bus_device(Image().image(), mask=mask, system=system)
    for address, value in bcu.items():
        device.bcu[address] = value
    with pytest.raises(RecoverError) as caught:
        await read_device(device, sleep=Pauses())
    assert caught.value.vendor_text == vendor_text
    # Nothing is read and the application keeps running.
    assert 0x41 not in [frame[1] for frame in device.commands]


async def test_expected_device_can_be_given() -> None:
    image = Image().image()
    device = _bus_device(image, mask=0x0705)
    found = await read_device(device, expected=Expected(mask=0x0705), sleep=Pauses())
    assert found == image


@pytest.mark.parametrize(
    ("broken", "vendor_text"),
    [
        (0, "Error reading mask version: reached max repeat."),
        (SYNC_RATE, "Error reading Syncrate: reached max repeat."),
        (
            CONFIG_DES,
            "Error reading ConfigDes / configuration byte: reached max repeat.",
        ),
    ],
)
async def test_identification_read_failures(broken: int, vendor_text: str) -> None:
    device = _bus_device(Image().image())
    device.broken = broken
    pauses = Pauses()
    with pytest.raises(RecoverError) as caught:
        await read_device(device, reconnect=device.reconnect, sleep=pauses)
    assert caught.value.vendor_text == vendor_text
    assert pauses == [5.0, 5.0] and device.reconnects == 2


async def test_a_failed_data_read_is_tried_again_at_once() -> None:
    image = Image().image()
    device = _bus_device(image)
    device.fail_at, device.failures = 0x10000, 2
    pauses = Pauses()
    assert await read_device(device, reconnect=device.reconnect, sleep=pauses) == image
    assert not pauses and device.reconnects == 2


async def test_a_failed_command_is_tried_again_after_a_pause() -> None:
    image = Image().image()
    device = _bus_device(image)
    device.fail_writes = 1
    pauses = Pauses()
    assert await read_device(device, sleep=pauses) == image
    assert pauses == [5.0]


async def test_a_memory_that_cannot_be_read_ends_the_read() -> None:
    device = _bus_device(Image().image())
    device.fail_at, device.failures = 0x100, 3
    pauses = Pauses()
    with pytest.raises(RecoverError) as caught:
        await read_device(device, reconnect=device.reconnect, sleep=pauses)
    assert caught.value.vendor_text == (
        "Fehler beim Auslesen der Raumbediengerät-Parameter (EEPROM) aus dem Gerät."
    )
    assert not pauses
    # The application is started again.
    assert device.commands[-1] == b"\xaa\x42" and device.running


def test_image_bytes_round_trip() -> None:
    records, charset = _device(FRESH)
    image = _compiled(records, charset)
    assert DeviceImage.from_bytes(image.to_bytes()) == image
    with pytest.raises(LkExtError):
        DeviceImage.from_bytes(image.to_bytes() + b"\0")


def test_framework_gives_the_system_record_its_identity() -> None:
    records, charset = _device(DEVICE)
    result = reconstruct(_compiled(records, charset))
    (system,) = [r for r in records if r.record_type == T.SYSTEM]
    (rebuilt,) = [r for r in result.records if r.record_type == T.SYSTEM]
    (completed,) = [
        r for r in with_framework(result, records) if r.record_type == T.SYSTEM
    ]
    assert _fields(system, rebuilt) <= _DIFFERENT[(T.SYSTEM, 0)]
    assert _fields(system, completed) == set()


def test_a_group_address_from_16_0_0_up_stays_a_bus_address() -> None:
    from datetime import datetime

    from xknxeditor.vendor.lkext.smartsensor.model import Device as Model
    from xknxeditor.vendor.lkext.smartsensor.model import new_device

    model = new_device(0x60001, datetime(2026, 1, 1), b"")
    number = model.objects()[0].number
    group = model.create_internal_group("Kitchen")
    model.set_links(number, [0x8A03])
    model.link_internal_group(number, group)
    records = list(model.stream().records)
    output = compile_device(
        records,
        physical_address=0,
        unique_ids=bytes(UNIQUE_ID_SIZE),
        charset=bytes(range(256)) * 8,
    )
    reconstruction = reconstruct(DeviceImage.from_output(output))
    again = Model.read(
        replace(model.stream(), records=tuple(with_framework(reconstruction, records)))
    )
    obj = next(o for o in again.objects() if o.number == number)
    assert obj.links == ((0x8A03, True),)
    assert len(obj.internal_links) == 1 and not obj.internal_first


def test_an_image_without_a_module_the_device_keeps_records_for_fails() -> None:
    from datetime import datetime

    from xknxeditor.vendor.lkext.smartsensor.model import new_device

    records = list(new_device(0x60001, datetime(2026, 1, 1), b"").stream().records)
    output = compile_device(
        records,
        physical_address=0,
        unique_ids=bytes(UNIQUE_ID_SIZE),
        charset=bytes(range(256)) * 8,
    )
    reconstruction = reconstruct(DeviceImage.from_output(output))
    without = replace(
        reconstruction,
        records=tuple(
            r for r in reconstruction.records if r.record_type != T.CONTROLLER_FUNCTION
        ),
    )
    with pytest.raises(LkExtError, match="has no controller function"):
        with_framework(without, records)
