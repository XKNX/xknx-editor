"""Part 13, the display lines: the line records of block UserParameterRBGeZeilen (eight bytes
per display slot) with their datapoints and value texts."""

from __future__ import annotations

import math
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction

from xknxeditor.vendor.lkext.asm import Block
from xknxeditor.vendor.lkext.records import Record, RecordType
from xknxeditor.vendor.lkext.smartsensor.compiler.display_tables import (
    LINE_SLOTS,
    ONE,
    PERCENT,
    Datapoint,
    Texts,
    add_datapoint,
    ansi,
    enum_error,
    float_bits,
    float_value,
    ftol,
    invalid_value,
    longest,
    scan_unsigned,
    str_to_float,
    str_to_int,
)
from xknxeditor.vendor.lkext.smartsensor.compiler.framework import (
    CompilerError,
    Module,
    Source,
)

__all__ = [
    "Line",
    "LineWriter",
    "Lines",
    "has_datapoint",
    "read_lines",
]

T = RecordType
LEVEL_0 = T.DISPLAY_LEVEL_0_LINE
LEVEL_1 = T.LINE
SYSTEM_LINE = 0x18F5

_SYSTEM_SLOTS = (*range(0xA0, 0xB7), *range(0xEB, 0xF0))
_FILLER = bytes((0, 0, 0, 0, 0, 0xFF, 0, 0))
_PAGE = 12
_LEVEL_1_START = 3
_TEXT_WIDTH = 22
_NO_DATAPOINT = 0xFFFF
_NO_SELECTOR = 0x0F
_HALF = Fraction(1, 2)

# The function record of each display level 1 line function, in the order they are read.
_FUNCTION_RECORDS = (
    T.FUNCTION_ASCII,
    T.FUNCTION_DATE_TIME,
    T.FUNCTION_BRIGHTNESS,
    T.FUNCTION_BLIND,
    T.FUNCTION_SCENE,
    T.FUNCTION_MENU_ITEM,
    T.FUNCTION_SWITCH,
    T.FUNCTION_VALUE,
    T.FUNCTION_ACCESS_CONTROL,
    T.FUNCTION_FORCED_CONTROL,
)
_LEVEL_1_FUNCTIONS = {
    1: T.FUNCTION_DATE_TIME,
    2: T.FUNCTION_DATE_TIME,
    3: T.FUNCTION_DATE_TIME,
    4: T.FUNCTION_VALUE,
    5: T.FUNCTION_SWITCH,
    6: T.FUNCTION_BRIGHTNESS,
    7: T.FUNCTION_BLIND,
    8: T.FUNCTION_ASCII,
    9: T.FUNCTION_ASCII,
    10: T.FUNCTION_SCENE,
    11: T.FUNCTION_FORCED_CONTROL,
    12: T.FUNCTION_MENU_ITEM,
    13: T.FUNCTION_ACCESS_CONTROL,
}
# Number of value texts and auxiliary byte of the functions showing value texts; the light
# scene takes the auxiliary byte from its function record.
_TEXT_COUNTS = {5: 4, 7: 6, 10: 4, 11: 12, 13: 4}
_TEXT_AUX = {5: 1, 7: 2, 11: 5, 13: 1}
_LEVEL_1_DATAPOINTS = frozenset((4, 5, 6, 7, 8, 9, 10, 11, 13))
_LEVEL_0_CODES = {0: 0x3F, 1: 1, 2: 3, 3: 2, 4: 4}
_LEVEL_1_CODES = {0: 0x3F, 1: 3, 2: 2, 3: 4, 13: 1} | dict.fromkeys(range(4, 12), 1)
_MENU_CODES = {0: 0x3F, 3: 0, 4: 7, 5: 5, 6: 8}
_KNOB_BITS = {0: 1, 1: 0, 2: 0, 3: 1, 4: 1, 5: 1, 6: 1}
# Datapoint type of the value function by its selector, for the selectors read as integers.
_VALUE_TYPES = {5: 4, 6: 4, 7: 3, 8: 6, 9: 6, 12: 2, 13: 2, 14: 1}
_FLOAT_SELECTORS = (2, 4)
_UNSIGNED_SELECTOR = 10
_FORMAT_SELECTOR = 3

# System texts of the display record chain (records 2 to 5) and their defaults.
_DEFAULT_TEXTS = (
    ("Passwort Eingabe", "enter Password  ", "  * * * *  ", "  * * * *  "),
    ("OK", "ok", "", ""),
    ("zurück", "back  ", "Speichern", "Save     "),
    ("Alarmliste", "Alarmlist ", "Alarmliste ist leer", "Alarmlist is empty "),
)
_TEXT_RECORDS = 6


@dataclass(frozen=True)
class SystemTexts:
    """The texts of the system lines, each in both languages."""

    password: tuple[str, str]
    stars: tuple[str, str]
    ok: tuple[str, str]
    back: tuple[str, str]
    save: tuple[str, str]
    alarm_list: tuple[str, str]
    alarm_list_empty: tuple[str, str]


@dataclass(eq=False)
class Line:
    """A display line: a level 0 or level 1 line (``chain`` is its record and the records
    continuing it) or a system line (no records). ``datapoint`` (0xFFFF for none),
    ``data_type`` and ``value_format`` are set while compiling."""

    kind: int
    slot: int
    chain: tuple[Record, ...] = ()
    datapoint: int = _NO_DATAPOINT
    data_type: int = 0
    value_format: int = 0

    def param(self, number: int) -> int:
        return self.chain[0].params[number - 1]


@dataclass(frozen=True)
class Lines:
    """The lines sorted by slot, the function records of the lines with the records
    continuing them (by record type) and the system texts."""

    lines: list[Line]
    functions: dict[RecordType, list[tuple[Record, ...]]]
    system: SystemTexts


def read_lines(
    source: Source, module: Module, display: Sequence[Record], texts: Texts
) -> Lines:
    """Reads the lines of the display unit and gives ``texts`` their line texts.
    ``display`` is the display record and the records continuing it."""
    system = _system_texts(display)
    functions = {
        record_type: [
            tuple(source.chain(record))
            for record in source.of_type(record_type)
            if record.handle in module.members
        ]
        for record_type in _FUNCTION_RECORDS
    }
    lines: list[Line] = []
    for record_type in (LEVEL_0, LEVEL_1):
        for record in source.of_type(record_type):
            if record.handle not in module.members:
                continue
            chain = tuple(source.chain(record))
            slot = _slot(source, record)
            texts.set_line(slot, record.strings[3], _continuation(chain, 1).strings[3])
            lines.append(Line(record_type, slot, chain))
    lines += (Line(SYSTEM_LINE, slot) for slot in _SYSTEM_SLOTS)
    for slot, pair in (
        (0xA0, system.back),
        (0xA9, system.back),
        (0xAA, system.save),
        (0xEB, system.alarm_list),
        (0xEC, system.alarm_list_empty),
        (0xED, system.back),
        (0xEE, system.password),
        (0xEF, system.stars),
    ):
        texts.set_line(slot, *pair)
    lines.sort(key=lambda line: line.slot)
    return Lines(lines, functions, system)


def has_datapoint(line: Line) -> bool:
    """Whether the line function has a datapoint numbered from the shared counter."""
    if line.kind == LEVEL_0:
        return line.param(5) & 0xFF == 1
    if line.kind == LEVEL_1:
        return line.param(4) & 0xFF in _LEVEL_1_DATAPOINTS
    return False


def _system_texts(display: Sequence[Record]) -> SystemTexts:
    if len(display) < _TEXT_RECORDS:
        password, ok, back, alarms = _DEFAULT_TEXTS
    else:
        password, ok, back, alarms = (record.strings[:4] for record in display[2:6])
    return SystemTexts(
        password=_aligned(password[0], password[1]),
        stars=(password[2], password[3]),
        ok=(ok[0], ok[1]),
        back=(back[0], back[1]),
        save=(back[2], back[3]),
        alarm_list=_aligned(alarms[0], alarms[1]),
        alarm_list_empty=(alarms[2], alarms[3]),
    )


def _aligned(first: str, second: str) -> tuple[str, str]:
    """The shorter text gets half the difference in length (rounded up) as leading spaces."""
    difference = len(ansi(first)) - len(ansi(second))
    spaces = " " * ((abs(difference) + 1) // 2)
    if difference > 0:
        return first, spaces + second
    if difference < 0:
        return spaces + first, second
    return first, second


def _slot(source: Source, record: Record) -> int:
    """Level 0 lines take slots 0 to 3, the lines of a level 1 menu a page of 12 after them."""
    if record.record_type == LEVEL_0:
        return record.params[0] - 1
    vendor_text = "Suchfehler: Src->Find<int>(Handle, nParent)"
    parent = source.find(record.parent, vendor_text)
    menu = source.find(parent.parent, vendor_text)
    page = menu.params[0] if menu.record_type == LEVEL_1 else 0
    return _PAGE * page + record.params[0] + _LEVEL_1_START


def _continuation(chain: Sequence[Record], index: int) -> Record:
    if index >= len(chain):
        raise CompilerError(
            f"Record {chain[0].handle} needs {index} records continuing it"
        )
    return chain[index]


def _text(record: Record, number: int) -> str:
    """String ``number`` of a function record, a blank for an empty one."""
    return record.strings[number - 1] or " "


def _double(low: int, high: int) -> float:
    return struct.unpack("<d", struct.pack("<II", low & 0xFFFFFFFF, high & 0xFFFFFFFF))[
        0
    ]


def _divided(value: float, divisor: float) -> int:
    """``value / divisor + 0.5`` truncated, 0 where that is not a finite number."""
    if divisor == 0 or not (math.isfinite(value) and math.isfinite(divisor)):
        return 0
    return ftol(Fraction(value) / Fraction(divisor) + _HALF)


def _position(record: Record, values: _Values) -> None:
    """The knob press function and the position every level 1 function record has."""
    values.knob = record.params[3] & 0xFF
    values.byte4 = record.params[6] - 1


def _value_texts(chain: Sequence[Record], function: int) -> list[str]:
    """The value texts of a function record, in the order they are stored."""
    first, second = chain[0], _continuation(chain, 1)
    if function == 5:
        return [_text(first, 4), _text(second, 4), _text(first, 3), _text(second, 3)]
    if function == 7:
        return [_text(record, n) for n in (3, 4, 5) for record in (first, second)]
    if function == 11:
        third = _continuation(chain, 2)
        texts = [_text(first, n) for n in (2, 3, 4, 5)]
        return texts + [
            _text(record, n) for record in (second, third) for n in (1, 2, 3, 4)
        ]
    return [_text(first, 4), _text(second, 4), _text(first, 5), _text(second, 5)]


def _span(first: int, last: int) -> int:
    return first + 0x0D - last + 1 if last < first else last + 5 - first + 1


@dataclass
class _Values:
    """What a line function sets: the function code, the bytes of the line record and the
    fields of the line's datapoint (``words`` order: minimum, maximum, offset, factor, step)."""

    code: int = 0x3F
    height: int = 0
    flag: int = 0
    knob: int = 0
    marker: int = 1
    byte3: int = 0
    byte4: int = 0
    byte6: int = 0
    byte7: int = 0
    aux: int = 0
    text: int = 0
    minimum: int = 0
    maximum: int = 0
    offset: int = 0
    factor: int = ONE
    step: int = 0


class LineWriter:
    """Writes the line records; ``scenes`` are the numbers of the light scenes and
    ``level_0_flag`` is Bool4 of the display level 0 record."""

    def __init__(
        self,
        lines: Lines,
        texts: Texts,
        datapoints: list[Datapoint],
        scenes: frozenset[int],
        level_0_flag: bool,
    ) -> None:
        self.lines = lines
        self.texts = texts
        self.datapoints = datapoints
        self.scenes = scenes
        self.level_0_flag = level_0_flag

    def write(self, block: Block) -> None:
        """One record per slot in slot order, a slot without line filled."""
        written = 0
        for line in self.lines.lines:
            gap = (line.slot - written) & 0xFFFF
            block.add(_FILLER * gap)
            written += gap + 1
            block.add(self._line(line))
        block.add(_FILLER * ((LINE_SLOTS - self.lines.lines[-1].slot - 1) & 0xFFFF))

    def _line(self, line: Line) -> bytes:
        values = _Values()
        if line.kind == LEVEL_0:
            self._level_0(line, values)
        elif line.kind == LEVEL_1:
            self._level_1(line, values)
        else:
            self._system(line, values)
        if line.datapoint != _NO_DATAPOINT:
            words = [values.minimum, values.maximum, values.offset, values.factor]
            datapoint = Datapoint(
                line.datapoint,
                line.data_type,
                values.aux,
                values.text,
                [*words, values.step, values.step],
            )
            add_datapoint(self.datapoints, datapoint)
        return self._record(line, values)

    def _record(self, line: Line, values: _Values) -> bytes:
        if line.kind == SYSTEM_LINE:
            height, bit4, marker, byte3 = values.height, 0, values.marker, values.byte3
        else:
            height = line.param(8) & 0xFF
            if height > 2:
                raise enum_error("TEnumZeilenHoehe", height)
            record = line.chain[0]
            if line.kind == LEVEL_0:
                bit4 = self.level_0_flag
                marker = int(bool(line.param(5) & 0xFF or record.strings[3]))
                byte3 = line.param(4) - 1
            else:
                bit4 = record.bools[5]
                marker = (2 if record.bools[4] else 1) if record.bools[3] else 0
                byte3 = line.param(6) - 1
        knob = _KNOB_BITS.get(values.knob)
        if knob is None:
            raise enum_error("TEnumFktDrueckenDesDrehknopfes", values.knob)
        scale = 1 << height if line.kind != SYSTEM_LINE else 1
        byte7 = values.byte7
        if line.kind == LEVEL_0 and line.param(5) & 0xFF == 4:
            byte7 *= scale
        datapoint = line.datapoint if line.datapoint != _NO_DATAPOINT else 0
        return bytes(
            (
                height | (values.code & 0x3F) << 2,
                values.flag | knob << 1 | bit4 << 4 | marker << 5,
                datapoint & 0xFF,
                byte3 * scale & 0xFF,
                values.byte4 * scale & 0xFF,
                0xFF,
                values.byte6 & 0xFF,
                byte7 & 0xFF,
            )
        )

    def _level_0(self, line: Line, values: _Values) -> None:
        function = line.param(5) & 0xFF
        line.data_type = 0xFF
        if function == 1:
            kind = line.param(6) & 0xFF
            if kind > 1:
                raise enum_error("TEnumArtDesWertes", kind)
            decimals = line.param(13)
            values.byte4 = line.param(7) - 1
            values.byte7 = decimals
            values.byte6 = line.param(12) + decimals + (decimals > 0)
            line.data_type = 7
            values.minimum = float_bits(-1000.0)
            values.maximum = float_bits(1000.0)
        elif function == 2:
            values.byte4 = line.param(11) - 1
            values.byte6 = 0x0D
        elif function == 3:
            values.byte4 = line.param(10) - 1
            values.byte6 = 5
        elif function == 4:
            first, last = line.param(11) - 1, line.param(10) - 1
            values.byte7, values.byte4, values.byte6 = first, last, _span(first, last)
        elif function:
            raise enum_error("TEnumZeilenFunktion", function)
        values.code = _LEVEL_0_CODES[function]

    def _level_1(self, line: Line, values: _Values) -> None:
        function = line.param(4) & 0xFF
        if function not in _LEVEL_1_CODES and function != 12:
            raise enum_error("TEnumFunktion", function)
        line.data_type = 0xFF
        if function:
            self._function(line, function, values)
        if function == 12:
            code = _MENU_CODES.get(values.knob)
            if code is None:
                raise enum_error("TEnumFktDrueckenDesDrehknopfes", values.knob)
            values.code = code
        else:
            values.code = _LEVEL_1_CODES[function]

    def _function(self, line: Line, function: int, values: _Values) -> None:
        """Level 1 functions 1 to 13 from the function records of the line; with several the
        values of the last one count (the first one for date and time)."""
        handle = line.chain[0].handle
        matches = [
            chain
            for chain in self.lines.functions[_LEVEL_1_FUNCTIONS[function]]
            if chain[0].parent == handle
        ]
        if function <= 3:
            self._date_time(matches[:1], function, values)
        elif function == 4:
            self._value(line, matches, values)
        elif function in _TEXT_COUNTS:
            self._texts(line, matches, function, values)
        else:
            for chain in matches:
                record = chain[0]
                _position(record, values)
                if function == 6:
                    self._brightness(record, values)
                elif function == 12:
                    values.flag = int(record.bools[3])
                else:
                    values.byte6 = record.params[8]
            if function == 6:
                values.byte7, values.byte6 = 0, 3
                line.data_type = 1
            elif function != 12:
                line.data_type = 8

    def _date_time(
        self, matches: Sequence[Sequence[Record]], function: int, values: _Values
    ) -> None:
        first = last = 0
        for chain in matches:
            params = chain[0].params
            values.knob = params[3] & 0xFF
            first, last = params[8] - 1, params[7] - 1
        if function == 1:
            values.byte6, values.byte4 = 0x0D, first
        elif function == 2:
            values.byte6, values.byte4 = 5, last
        else:
            values.byte7, values.byte4, values.byte6 = first, last, _span(first, last)

    def _texts(
        self,
        line: Line,
        matches: Sequence[Sequence[Record]],
        function: int,
        values: _Values,
    ) -> None:
        """The functions showing value texts (switch, blind, light scene, forced control,
        access control). Each function record adds the lengths of its texts to the ones
        before, and the text address advances by all lengths added so far, per record."""
        texts = [""] * _TEXT_COUNTS[function]
        lengths: list[int] = []
        advance = 0
        selection = status = 0
        for chain in matches:
            record = chain[0]
            _position(record, values)
            texts = _value_texts(chain, function)
            lengths += (len(ansi(text)) + 1 for text in texts)
            values.byte6 = max(lengths) - 1 & 0xFF
            advance += sum(lengths)
            selection, status = record.params[8] & 0xFF, record.params[9] & 0xFF
        line.data_type = 0
        aux = _TEXT_AUX.get(function, status)
        if function == 10 and aux > 1:
            raise enum_error("TEnumLichtszene", aux)
        values.aux = aux
        values.text = self.texts.add_enums(*texts, advance=advance)
        if function != 13:
            return
        if selection == 0:
            line.data_type = 5
            values.byte6 = 6
        elif selection == 1:
            if not 4 <= status <= 7:
                raise enum_error(
                    "T_DB_EnumIopFktZugangskontrolle::TEnumStatusByte", status
                )
        else:
            raise enum_error(
                "T_DB_EnumIopFktZugangskontrolle::TEnumAnzeigeArt", selection
            )

    def _brightness(self, record: Record, values: _Values) -> None:
        factor = float_value(PERCENT)
        values.minimum, values.maximum = (
            _divided(float_value(float_bits(self._number(record, name, text))), factor)
            for name, text in (
                ("sMinWert", record.strings[2]),
                ("sMaxWert", record.strings[3]),
            )
        )
        values.step = float_bits(
            self._number(record, "sSchrittweite", record.strings[4])
        )
        values.factor = PERCENT
        values.offset = 0

    def _value(
        self, line: Line, matches: Sequence[Sequence[Record]], values: _Values
    ) -> None:
        if not matches:
            raise enum_error("TEnumEISTyp", _NO_SELECTOR)
        chain = matches[-1]
        record, second = chain[0], _continuation(chain, 1)
        params = record.params
        _position(record, values)
        selector = params[12] & 0xFF
        values.offset = float_bits(_double(params[7], params[8]))
        values.factor = float_bits(_double(params[9], params[10]))
        step = float_bits(_double(params[16], params[17]))
        values.byte7 = params[14]
        values.byte6 = params[13] + params[14] + (params[14] > 0)
        if selector not in _VALUE_TYPES and selector not in (2, 3, 4, 10):
            raise enum_error("TEnumEISTyp", selector)
        if selector != _FORMAT_SELECTOR:
            values.step = step
        texts = (second.strings[0], second.strings[1])
        names = ("sWertMinWf", "sWertMaxWf")
        if selector in _FLOAT_SELECTORS:
            line.data_type = 7
            values.minimum, values.maximum = (
                float_bits(self._number(record, name, text))
                for name, text in zip(names, texts, strict=True)
            )
            return
        if selector == _UNSIGNED_SELECTOR:
            line.data_type = 5
            values.minimum, values.maximum = (
                self._unsigned(record, name, text)
                for name, text in zip(names, texts, strict=True)
            )
            return
        limits = [
            self._integer(record, name, text)
            for name, text in zip(names, texts, strict=True)
        ]
        values.minimum, values.maximum = (value & 0xFFFFFFFF for value in limits)
        if selector != _FORMAT_SELECTOR:
            line.data_type = _VALUE_TYPES[selector]
            return
        value_format = params[11] & 0xFF
        line.value_format = value_format
        line.data_type = 1
        if value_format == 0:
            values.step = step
        elif value_format in (1, 2):
            factor = float_value(values.factor)
            values.minimum, values.maximum = (
                _divided(value, factor) for value in limits
            )
        elif value_format == 4:
            texts = (
                _text(record, 3),
                _text(second, 3),
                _text(record, 4),
                _text(second, 4),
            )
            values.byte6 = longest(*texts)
            values.text = self.texts.add_enums(*texts)
            values.aux = 1
            line.data_type = 0
        else:
            raise enum_error(
                "T_DB_EnumFunktionWert::TEnumEis6AnzeigeFormat", value_format
            )

    def _system(self, line: Line, values: _Values) -> None:
        slot = line.slot
        system = self.lines.system
        values.maximum = 0xFF
        values.knob = 1
        if slot in (0xA0, 0xA9):
            values.code, values.knob = 8, 0
        elif slot < 0xA9:
            values.code, values.flag = slot - 0x98, 1
            values.marker = int(slot - 0xA0 in self.scenes)
        elif slot == 0xAA:
            values.code, values.byte4 = 1, 0x12
            line.datapoint = 180
            values.maximum, values.factor, values.step, values.aux = 0, 0, ONE, 1
            first, second = system.ok
            values.byte6 = longest(first, "", second, "")
            values.text = self.texts.add_enums(first, second, "", "")
        elif slot <= 0xB6:
            values.code, values.byte4, values.byte6 = 1, 0x0F, 6
            line.datapoint = slot - 0x16
        elif slot == 0xEB:
            values.code, values.flag = 0, 1
            values.byte4 = _half(_TEXT_WIDTH - len(ansi(system.alarm_list[0])))
        elif slot in (0xEC, 0xED):
            values.code = 0
        elif slot == 0xEE:
            values.knob, values.byte6 = 0, 0x10
            half = _half(_TEXT_WIDTH - len(ansi(system.password[0])))
            values.byte3 = math.trunc(half + 0.5)
        else:
            values.code, values.height, values.byte6 = 1, 1, 0x16
            line.datapoint = 0xF1

    def _number(self, record: Record, name: str, text: str) -> float:
        value = str_to_float(text)
        if value is None:
            raise invalid_value(record.handle, name, text)
        return value

    def _integer(self, record: Record, name: str, text: str) -> int:
        value = str_to_int(text)
        if value is None:
            raise invalid_value(record.handle, name, text)
        return value

    def _unsigned(self, record: Record, name: str, text: str) -> int:
        value = scan_unsigned(text)
        if value is None:
            raise invalid_value(record.handle, name, text)
        return value


def _half(value: int) -> int:
    """Half of ``value`` truncated toward zero."""
    return int(value / 2)
