"""The lines of display levels 1 and 2 with their functions and alarms."""

from __future__ import annotations

import struct

from xknxeditor.vendor.lkext.records import RecordType
from xknxeditor.vendor.lkext.smartsensor.model import Text

from .recover_base import NO_OBJECT, TEXT_SIZE, Context, Failed, Rec, View, float32

__all__ = ["level_1", "x_position"]

_LEVEL_1 = "Display-Ebene 1"
_MAX_X = 22
_DESCRIPTORS = 0x7B46
_DESCRIPTOR_COUNT = 0x9F
_DATA_POINTS = 0x113A9
_DATA_POINT_SIZE = 0x1A
_ALARMS = 0x125F2
_ALARM_SIZE = 0x16
_ALARM_COUNT = 12
_UPC_ALARMS = 0x8078
_ALARM_TEXTS = (0x13CA0, 0x156A0)
_SWITCH = "Schalten, EIS 1"
# Value types of a data point: EIS type, object name, function and register size.
_VALUE_TYPES = {
    4: (2, "EIS 5 Objekt", 0x3F, 4),
    5: (3, "EIS 6 Objekt", 0x40, 1),
    6: (4, "EIS 9 Objekt", 0x41, 4),
    7: (6, "EIS 10 Objekt", 0x42, 2),
    8: (7, "EIS 10 Objekt", 0x43, 2),
    9: (9, "EIS 11 Objekt", 0x44, 4),
    10: (10, "EIS 11 Objekt", 0x45, 4),
    11: (13, "EIS 14 Objekt", 0x46, 1),
    12: (14, "EIS 14 Objekt", 0x47, 1),
}
_EIS_5, _EIS_6, _EIS_9, _EIS_SWITCH = 2, 3, 4, 0xF
_PERCENT = 0x3EC8C8C9
_DEGREES = 0x3FB4B4B5
_ONE = 0x3F800000
# Access control: whether the line shows a state, and which.
_ACCESS = {22: (0, 6), 23: (1, 4), 24: (1, 5), 25: (1, 6), 26: (1, 7)}
_REPEAT = {600: 0x1B, 3000: 0x1E, 6000: 0x1F, 18000: 0x21, 36000: 0x23, 54000: 0x24}


def x_position(
    ctx: Context,
    unit: str,
    raw: int,
    limit: int,
    parameter: str,
    initial: int = 1,
    *,
    scale: int = 1,
) -> int:
    """A column from a byte holding it minus one, times ``scale`` (the size of the
    characters); the byte wraps, so 0xFF gives 0."""
    x = ((raw + scale) & 0xFF) // scale
    if x <= limit:
        return x
    ctx.default(unit, parameter.replace("%d", str(limit)), str(initial))
    return initial


def level_1(ctx: Context, parent: int) -> None:
    rec = ctx.db.create(RecordType.DISPLAY_LEVEL_1, parent, _LEVEL_1)
    rec[0x1C] = 2
    for number in range(1, 13):
        _Line(ctx, rec.handle, number, 0, 0).reconstruct()


def _level_2(ctx: Context, parent: int, owner: int, active: frozenset[int]) -> None:
    if owner in active:
        raise Failed(f"The submenu of line {owner} contains itself")
    rec = ctx.db.create(RecordType.DISPLAY_LEVEL_2, parent, f"Display-Ebene 2-{owner}")
    rec[0x1C] = 1
    for number in range(1, 13):
        _Line(ctx, rec.handle, number, 1, owner, active | {owner}).reconstruct()


def _double(rec: Rec, offset: int, value: float) -> None:
    low, high = struct.unpack("<ii", struct.pack("<d", value))
    rec[offset] = low
    rec[offset + 4] = high


def _bits_of_float32(value: float) -> int:
    try:
        return struct.unpack("<i", struct.pack("<f", value))[0]
    except OverflowError:
        return struct.unpack("<i", struct.pack("<f", value * float("inf")))[0]


def _scaled(raw: int, factor: int) -> int:
    """The bit pattern of ``raw`` read as a single-precision value times ``factor``'s."""
    return _bits_of_float32(float32(raw) * float32(factor))


def _float_text(value: float) -> str:
    return f"{value:.15g}"


def _value_text(raw: int, eis: int, format_: int) -> str:
    """A value of a data point as the plug-in writes it."""
    if eis == _EIS_5:
        return "0" if raw == 0 else f"{float32(raw):.2f}"
    if eis == _EIS_6:
        if format_ == 0:
            return str(raw)
        if format_ in (1, 2):
            return str(_scaled(raw, _PERCENT if format_ == 1 else _DEGREES))
        raise Failed(f"Unknown display format {format_}")
    if eis == _EIS_9:
        return _float_text(float32(raw))
    if eis in (6, 7, 9, 13, 14):
        return str(raw - (raw >> 31 << 32))
    if eis == 10:
        return str(raw)
    raise Failed(f"No text for the value type {eis}")


class _Line:
    """One line of display level 1 (``level`` 0) or of the submenu of line ``owner`` of
    level 1 (``level`` 1)."""

    def __init__(
        self,
        ctx: Context,
        parent: int,
        number: int,
        level: int,
        owner: int,
        active: frozenset[int] = frozenset(),
    ) -> None:
        self.ctx = ctx
        self.parent = parent
        self.number = number
        self.level = level
        self.owner = owner
        self.active = active
        self.unit = f"{_LEVEL_1}: Zeile {number}"
        if level:
            base = 0x10CA9 + 0x60 * (owner - 1)
            text = 0x12960 + 0x108 * (owner - 1)
            self.index = 12 * (owner - 1) + number + 15
        else:
            base, text, self.index = 0x10C49, 0x12858, number + 3
        self.address = base + 8 * (number - 1)
        self.text = text + TEXT_SIZE * (number - 1)
        self.line = ctx.flash.sub(self.address, 8)
        self.rec: Rec | None = None
        self.descriptor = View(b"", 0)
        self.point = View(b"", 0)
        self.point_number = 0

    @property
    def a(self) -> Rec:
        assert self.rec is not None
        return self.rec

    def default(self, parameter: Text | str, value: Text | str) -> None:
        self.ctx.default(self.unit, parameter, value)

    def x(self, offset: int, parameter: str = "X-Position des Wertes (1..%d)") -> int:
        return x_position(
            self.ctx, self.unit, self.line.byte(offset), _MAX_X, parameter
        )

    def knob(self, value: int) -> int:
        return 0 if self.line.bits(1, 1, 1) else value

    def obj(self, number: int, text: str, function: int, offset: int) -> None:
        if number != NO_OBJECT:
            self.ctx.object(number, self.a.handle, self.a.name, text, function, offset)

    def register(
        self, name: str, size: int, *, number: int = -1, last: bool = True
    ) -> None:
        rec = self.ctx.db.create(
            RecordType.REGISTER, self.a.handle, f"Zeilenregister:{name}"
        )
        rec[0x28] = number
        rec[0x38] = size
        rec[0x50] = 3
        rec[0x58] = 3
        rec[0x6B] = rec[0x6D] = 1
        rec[0x6E] = last

    def function(self, record_type: int, name: str, more: int = 0) -> list[Rec]:
        """The function record and ``more`` records continuing it."""
        rec = self.ctx.db.create(record_type, self.a.handle, name)
        return [rec, *self.ctx.db.chain(rec, more, "Zeile")]

    def texts(self, count: int) -> list[str]:
        return self.ctx.flash.texts(self.point.dword(1) & 0xFFFFFF, count)

    def reconstruct(self) -> None:
        ctx, line = self.ctx, self.line
        kind = line.bits(1, 5, 2)
        if not kind:
            return
        rec = self.rec = ctx.db.create(RecordType.LINE, self.parent)
        more = ctx.db.chain(rec, 1, "Zeile")[0]
        texts = [ctx.flash.text(self.text + 0x1A00 * language) for language in (0, 1)]
        rec[0x80], more[0x80] = texts
        rec.name = (
            texts[ctx.line_names - 1] if ctx.line_names else f"Zeile {self.number}"
        )
        rec[0x1C] = rec[0x3C] = self.number
        rec[0x30] = self.x(3, "X-Position des Textes (1..%d)")
        rec[0x48] = self.level
        rec[0x6B] = 1
        if kind == 3:
            self.default("Service-Zeile", "Nein")
        rec[0x6C] = kind == 2
        rec[0x6D] = line.bits(1, 4, 1)
        code = line.bits(0, 2, 6)
        handle = 0
        if code in (0, 5, 7, 8):
            rec[0x28] = 0xC
            handle = self.menu_item(code)
        elif code in (2, 3, 4):
            rec[0x28] = {2: 2, 3: 1, 4: 3}[code]
            handle = self.date_time({2: 1, 3: 0, 4: 2}[code])
        elif code == 1:
            handle = self.data_point()
        elif code != 0x3F:
            self.default("Zeilenfunktion", "Keine Funktion")
        rec[0x2C] = handle

    def data_point(self) -> int:
        ctx = self.ctx
        number = self.line.byte(2)
        if not number:
            raise Failed(f"{self.unit} has no data point")
        upc = ctx.upc
        descriptor = next(
            (
                address
                for address in range(
                    _DESCRIPTORS, _DESCRIPTORS + 8 * _DESCRIPTOR_COUNT, 8
                )
                if upc.byte_at(address + 1) == self.index
            ),
            None,
        )
        if descriptor is None:
            raise Failed(f"No data point describes {self.unit}")
        self.descriptor = upc.sub(descriptor, 8)
        self.point = ctx.flash.sub(
            _DATA_POINTS + (number - 1) * _DATA_POINT_SIZE, _DATA_POINT_SIZE
        )
        self.point_number = number
        kind = self.descriptor.byte(0)
        if kind in _VALUE_TYPES:
            self.a[0x28] = 4
            return self.value(kind)
        handlers = {
            13: (5, self.switch),
            14: (6, self.brightness),
            15: (7, self.blind),
            16: (8, lambda: self.ascii(0, 0)),
            17: (9, lambda: self.ascii(1, 1)),
            18: (9, lambda: self.ascii(1, 0)),
            19: (0xA, self.scene),
            20: (0xB, self.forced),
        }
        if kind in handlers:
            self.a[0x28], handler = handlers[kind]
            return handler()
        if kind in _ACCESS:
            self.a[0x28] = 0xD
            return self.access(kind)
        raise Failed(f"Unknown data point type {kind} in {self.unit}")

    def date_time(self, art: int) -> int:
        (rec,) = self.function(
            RecordType.FUNCTION_DATE_TIME, ("Datum", "Uhrzeit", "Datum + Uhrzeit")[art]
        )
        rec[0x30] = art
        if art in (0, 2):
            rec[0x3C] = self.x(4 if art == 0 else 7, "X-Position des Datums")
        if art in (1, 2):
            rec[0x38] = self.x(4, "X-Position der Uhrzeit")
        return rec.handle

    def value(self, kind: int) -> int:
        rec, more = self.function(RecordType.FUNCTION_VALUE, "Wert", 1)
        point, line = self.point, self.line
        eis, name, function, size = _VALUE_TYPES[kind]
        rec[0x4C] = eis
        _double(rec, 0x40, 1.0)
        _double(rec, 0x5C, 1.0)
        rec[0x48] = 1
        rec[0x7C], rec[0x80] = "Aus", "Ein"
        rec[0x50], rec[0x54] = 3, 2
        more[0x74], more[0x78], more[0x7C], more[0x80] = "0", "0", "Off", "On"
        self.obj(self.descriptor.word(4), name, function, -10)
        self.register(name, size)
        if eis in (_EIS_5, _EIS_9):
            _double(rec, 0x38, float32(point.dword(9)))
            _double(rec, 0x40, float32(point.dword(0xD)))
            total, decimals = line.byte(6), line.byte(7)
            if total > _MAX_X or decimals > 2:
                rec[0x50], rec[0x54] = 3, 1
                self.default("Vorkommastellen (1..8)", "3")
                self.default("Nachkommastellen (0..2)", "1")
            else:
                digits = total - (decimals > 0) - decimals
                if not 1 <= digits <= 8:
                    digits = 3
                    self.default("Vorkommastellen (1..8)", "3")
                rec[0x50], rec[0x54] = digits, decimals
        elif eis == _EIS_6:
            gain = point.dword(0xD)
            if gain == _ONE:
                bit = self.descriptor.word(2)
                if bit == NO_OBJECT:
                    rec[0x48] = 0
                else:
                    rec[0x48] = 4
                    if bit >= 8:
                        bit = 0
                        self.default("Auszuwertendes Bit", "0")
                    rec[0x58] = bit
                    rec[0x7C], more[0x7C], rec[0x80], more[0x80] = self.texts(4)
            elif gain in (_PERCENT, _DEGREES):
                rec[0x48] = 1 if gain == _PERCENT else 2
                _double(rec, 0x40, float32(gain))
        rec[0x34] = self.x(4)
        if rec[0x48] == 4:
            return rec.handle
        if not line.bits(1, 1, 1):
            rec[0x28] = 1
            format_ = rec[0x48]
            more[0x74] = _value_text(point.dword(1), eis, format_)
            more[0x78] = _value_text(point.dword(5), eis, format_)
            _double(rec, 0x5C, float32(point.dword(0x12)))
        flag, handle = self.alarm(1, eis, rec[0x48])
        more[0x20], more[0x24] = flag, handle
        return rec.handle

    def switch(self) -> int:
        rec, more = self.function(RecordType.FUNCTION_SWITCH, "Schalten", 1)
        rec[0x80], more[0x80], rec[0x7C], more[0x7C] = self.texts(4)
        rec[0x34] = self.x(4)
        rec[0x28] = self.knob(2)
        self.obj(self.descriptor.word(4), _SWITCH, 3, -10)
        self.register(_SWITCH, 1)
        rec[0x40], rec[0x44] = self.alarm(0, _EIS_SWITCH, 5)
        return rec.handle

    def brightness(self) -> int:
        (rec,) = self.function(RecordType.FUNCTION_BRIGHTNESS, "Helligkeitswert")
        point = self.point
        rec[0x7C], rec[0x80], rec[0x84] = "0", "100", "1"
        rec[0x34] = self.x(4)
        if not self.line.bits(1, 1, 1):
            rec[0x28] = 1
            low = _scaled(point.dword(1), _PERCENT) & 0xFFFFFFFF
            high = _scaled(point.dword(5), _PERCENT) & 0xFFFFFFFF
            if high > low and high <= 100:
                rec[0x7C], rec[0x80] = str(low), str(high)
            else:
                self.default("Minimalwert", "0")
                self.default("Maximalwert", "100")
            step = float32(point.dword(0x12))
            if 0 < step <= 50:
                rec[0x84] = _float_text(step)
            else:
                self.default(Text("Step width", "Schrittweite"), "1")
        name = "Helligkeitswert, EIS 6"
        self.obj(self.descriptor.word(4), name, 9, -10)
        self.register(name, 1)
        return rec.handle

    def blind(self) -> int:
        rec, more = self.function(RecordType.FUNCTION_BLIND, "Jalousie", 1)
        texts = self.texts(6)
        rec[0x7C], more[0x7C], rec[0x80], more[0x80], rec[0x84], more[0x84] = texts
        rec[0x34] = self.x(4)
        rec[0x28] = self.knob(2)
        self.obj(self.descriptor.word(6), "Move, EIS 7", 0xC, -10)
        self.obj(self.descriptor.word(4), "Step, EIS 7", 0xB, -9)
        self.register("Jalousie", 1)
        return rec.handle

    def ascii(self, feedback: int, art: int) -> int:
        name = "ASCII-Text mit Rückmeldung" if feedback else "ASCII-Text"
        (rec,) = self.function(RecordType.FUNCTION_ASCII, name)
        rec[0x38] = feedback
        if feedback:
            rec[0x40] = art
        length = self.line.byte(6)
        if not 1 <= length <= _MAX_X:
            length = 14
            self.default("Länge des ASCII-Textes (1..14)", "14")
        rec[0x3C] = length
        rec[0x34] = self.x(4)
        self.obj(self.descriptor.word(4), "Text, EIS 15", 0xF, -10)
        if feedback:
            self.obj(self.descriptor.word(6), "Rückmeldung, EIS 1", 0x27, -9)
        self.register("Text, EIS 15", 0x17)
        return rec.handle

    def scene(self) -> int:
        rec, more = self.function(
            RecordType.FUNCTION_SCENE, "Lichtszenennebenstelle", 1
        )
        rec[0x80], more[0x80], rec[0x84], more[0x84] = self.texts(4)
        scene = self.descriptor.word(2) + 1
        if not 1 <= scene <= 64:
            scene = 1
            self.default("Lichtszenennummer (1..64)", "1")
        rec[0x3C] = scene
        rec[0x34] = self.x(4)
        rec[0x28] = self.knob(2)
        if rec[0x28] == 2:
            selection = self.point.byte(4)
            if selection > 1:
                selection = 0
                self.default("Auswahlfunktionen", "Abrufen")
            rec[0x40] = selection
        name = "Lichtszenennebenestelle, EIS 6"
        self.obj(self.descriptor.word(4), name, 0x10, -10)
        self.register(name, 1)
        return rec.handle

    def forced(self) -> int:
        rec, first, second = self.function(
            RecordType.FUNCTION_FORCED_CONTROL, "Zwangsführung", 2
        )
        texts = self.texts(12)
        rec[0x78], rec[0x7C], rec[0x80], rec[0x84] = texts[:4]
        first[0x74], first[0x78], first[0x7C], first[0x80] = texts[4:8]
        second[0x74], second[0x78], second[0x7C], second[0x80] = texts[8:]
        rec[0x34] = self.x(4)
        rec[0x28] = self.knob(2)
        self.obj(self.descriptor.word(4), "Schalten, EIS 8", 3, -10)
        self.obj(self.descriptor.word(6), "Zwangsführung, EIS 8", 0x12, -10)
        self.register("Zwangsführung, EIS 8", 1)
        return rec.handle

    def menu_item(self, code: int) -> int:
        (rec,) = self.function(RecordType.FUNCTION_MENU_ITEM, "Menüpunkt")
        rec[0x6B] = 1
        rec[0x34] = 3
        rec[0x28] = {0: 3, 5: 5, 7: 4, 8: 6}[code]
        if code == 0:
            _level_2(self.ctx, self.a.handle, self.number, self.active)
        if code in (0, 5):
            heading = self.line.bits(1, 0, 1)
            rec[0x6B] = heading
            if heading:
                rec[0x34] = x_position(
                    self.ctx,
                    self.unit,
                    self.line.byte(4),
                    _MAX_X,
                    "X-Position der Überschrift (1..%d)",
                    3,
                )
        return rec.handle

    def access(self, kind: int) -> int:
        rec, more = self.function(
            RecordType.FUNCTION_ACCESS_CONTROL, "Zugangskontrolle", 1
        )
        state, art = _ACCESS[kind]
        rec[0x3C], rec[0x40] = state, art
        rec[0x80] = rec[0x84] = more[0x80] = more[0x84] = "0"
        if state:
            rec[0x80], more[0x80], rec[0x84], more[0x84] = self.texts(4)
        rec[0x34] = self.x(4)
        name = "Zugangskontrolle, EIS 12"
        self.obj(self.descriptor.word(4), name, 0x28, -10)
        self.register(name, 1 if state else 4, last=False)
        return rec.handle

    def alarm(self, style: int, eis: int, format_: int) -> tuple[int, int]:
        """The alarm of the data point: its flag and the handle of its record, both 0 when
        it has none."""
        ctx = self.ctx
        flash = ctx.flash
        record = next(
            (
                address
                for address in range(
                    _ALARMS, _ALARMS + _ALARM_SIZE * _ALARM_COUNT, _ALARM_SIZE
                )
                if flash.byte_at(address + 1) == self.point_number
            ),
            None,
        )
        if record is None:
            return 0, 0
        params = flash.sub(record, _ALARM_SIZE)
        value = params.byte(0x15) - 1
        block = ctx.upc.sub(_UPC_ALARMS, 0x26)
        slot = next(
            (
                index + 1
                for index in range(_ALARM_COUNT)
                if block.byte(0x18 + index) and block.byte(0x18 + index) == value
            ),
            None,
        )
        if slot is None:
            return 0, 0
        name = ("AlarmMeldung-Schalten", "AlarmMeldung-Wert")[style]
        rec, more = self.function(RecordType.ALARM_MESSAGE, name, 1)
        rec[0x50], rec[0x54], rec[0x58], rec[0x84] = 0x1F, 1, 1, "0"
        rec[0x7C], rec[0x80] = (
            flash.text(base + TEXT_SIZE * (slot - 1)) for base in _ALARM_TEXTS
        )
        priority = params.byte(0)
        if priority > 11:
            rec[0x40] = 1
            self.default("Priorität (1..12); 1=niedrigste", "1")
        else:
            rec[0x40] = 12 - priority
        lighting = {0: 1, 1: 0, 2: 2}.get(params.bits(0x11, 5, 2))
        if lighting is None:
            lighting = 1
            self.default("LCD-Beleuchtung bei Eintreffen eines Alarms", "Ein")
        rec[0x44] = lighting
        signal = params.bits(0x11, 0, 3)
        if signal > 3:
            signal = 1
            self.default("Akustisches Signal", "Signal 1")
        rec[0x48] = signal
        repeat = params.bits(0x11, 7, 1)
        rec[0x4C] = repeat
        if repeat:
            time = _REPEAT.get(params.word(0x13))
            if time is None:
                time = 0x1F
                self.default("Zeit bis zur Wiedervorlage", "10 min")
            rec[0x50] = time
        raw = params.dword(6)
        condition = params.bits(0x0A, 2, 3)
        if style == 0:
            if raw > 1:
                raw = 1
                self.default("Objektwert zur Aktivierung des Alarms", "1-Telegramm")
            elif condition == 4:
                # An alarm on a 0 telegram is stored as "less than 1".
                raw = 0
            rec[0x54] = raw
        else:
            rec[0x84] = _value_text(raw, eis, format_)
            compare = {4: 1, 5: 0}.get(condition)
            if compare is None:
                compare = 0
                self.default("Alarm aktiv, wenn Objektwert", ">=")
            more[0x34] = compare
        acknowledge = block.bits(0x24 + (slot > 8), (slot - 1) % 8, 1)
        rec[0x58] = 1 - acknowledge
        self.obj(block.word(2 * (slot - 1)), "Quittierung, EIS 1", 0x18, -9)
        self.register(f"Alarmmeldung{self.a.name}", 1, number=-2)
        return 1, rec.handle
