"""The system parameters, the room unit with its display, display level 0, the
temperature measurement and the call system."""

from __future__ import annotations

from xknxeditor.vendor.lkext.blob import ENCODING, Section
from xknxeditor.vendor.lkext.records import RecordType

from .images import Picture, image_section, to_bmp
from .recover_base import NO_OBJECT, TEXT_SIZE, Context, Failed, Rec, View, signed
from .recover_buttons import device_rockers, scene_function
from .recover_lines import level_1, x_position

__all__ = ["room", "system"]

_ROOM = "Raumbediengerät"
_DISPLAY = "Display"
_LEVEL_0 = "Display-Ebene 0"
_SWITCH = "Schalten, EIS 1"
_VALUE = "Wert, EIS 6"
_TONES = (0x10053, 0x10058, 0x1005D)
# Line descriptors and texts of display level 0, one per line.
_LINES = 0x10C29
_LINE_SIZE = 8
_TEXTS = (0x12800, 0x14200)
# The line descriptor and the data point record that point to the text of "Ok".
_OK_LINE = 0x11179
_DATA_POINTS = 0x113A9
_DATA_POINT_SIZE = 0x1A
_IMAGE_NAME = "RecoBckGndImage"
# The background image: three bytes that tell it is there, then 6 pages of 8 rows with one
# byte per column, the top row in the high bit.
_IMAGE_FLAGS = 0x108FD
_IMAGE = 0x10900
_IMAGE_WIDTH = 133
_IMAGE_HEIGHT = 48


def _invert(bit: int) -> int:
    return 1 - bit


def _length(text: str) -> int:
    """The number of bytes of a text read from the device."""
    return len(text.encode(ENCODING, "surrogateescape"))


def system(ctx: Context, name: str) -> None:
    """The system record, the folder of the internal groups and the alarm on removing the
    application module."""
    rec = ctx.db.create(RecordType.SYSTEM, 0, name)
    rec.system = rec.handle
    folder = ctx.db.create(RecordType.INTERNAL_ADDRESS_FOLDER, 0)
    folder[0x1C] = 0x32
    ctx.objects.folder = folder.handle
    allg = ctx.allg
    alarm = allg.bits(7, 2, 1)
    rec[0x6A] = alarm
    if not alarm:
        return
    value = allg.bits(7, 0, 1)
    rec[0x6B] = value
    raw = allg.byte(0xF)
    if value:
        rec[0x34] = raw
        rec[0x6C] = 1
    else:
        rec[0x34] = 0xFF
        rec[0x6C] = raw if raw < 2 else 1
        if raw >= 2:
            ctx.default(name, "Schaltwert", "Ein")
    rec[0x6D] = allg.bits(7, 1, 1)
    ctx.objects.create(
        allg.word(0xC),
        rec.handle,
        "Alarmmeldung",
        _VALUE if value else _SWITCH,
        -1000,
        0x1E,
        selectable=1,
        access=0x77,
        direction=3,
    )


def room(ctx: Context) -> None:
    """The room unit and everything below it."""
    flash = ctx.flash
    rec = ctx.db.create(RecordType.ROOM_CONTROL_UNIT, 1, _ROOM)
    order = flash.bits_at(0x10C27, 0, 3)
    if order in (1, 2):
        rec[0x28] = 2 * (order - 1) + flash.bits_at(0x10C27, 5, 1)
    else:
        ctx.default(_ROOM, "Datum", "TT.MM.JJ")
    rec[0x2C] = flash.bits_at(0x10C28, 0, 1)
    rec[0x6B] = flash.bits_at(0x10C28, 2, 1)
    for tone, base in enumerate(_TONES):
        field = 0x30 + 0x10 * tone
        pitch = {1000: 0, 2000: 1, 3000: 2}.get(flash.word_at(base))
        if pitch is None:
            pitch = 1
            ctx.default(_ROOM, "Tonhöhe", "Mittel")
        rec[field] = pitch
        volume = flash.byte_at(base + 2)
        if volume not in (1, 2, 3):
            volume = 2
            ctx.default(_ROOM, "Lautstärke", "Mittel")
        rec[field + 4] = volume
        for index, parameter in enumerate(("Tondauer", "Tonpause")):
            raw = flash.byte_at(base + 3 + index)
            if raw < 3:
                raw = 10
                ctx.default(_ROOM, f"{parameter} (0,3..25,5) * 1 sek", "1")
            rec[field + 8 + 4 * index] = raw
    for offset, name, text, position, function in (
        (0x12, "Zeitsignal", "Zeit, EIS 3", -1500, 0x26),
        (0x10, "Datum", "Datum, EIS 4", -1000, 0x0D),
    ):
        ctx.objects.create(
            ctx.allg.word(offset),
            rec.handle,
            name,
            text,
            position,
            function,
            access=0x2F,
        )
    _display(ctx, rec.handle)
    device_rockers(ctx, rec.handle)
    _temperature(ctx, rec.handle)
    scene_function(ctx, rec.handle)
    _call_system(ctx, rec.handle)


def _display(ctx: Context, parent: int) -> None:
    rec = ctx.db.create(RecordType.DISPLAY, parent, _DISPLAY)
    rec[0x1C] = 1
    chain = ctx.db.chain(rec, 5, _DISPLAY)
    _lcd(ctx, rec, chain[0])
    _general(ctx, chain[0])
    _system_texts(ctx, chain[1:])
    _level_0(ctx, rec.handle)
    level_1(ctx, rec.handle)


def _lcd(ctx: Context, rec: Rec, more: Rec) -> None:
    """Standby, backlight, brightness, contrast and the symbols."""
    flash, allg = ctx.flash, ctx.allg

    def default(parameter: str, value: str) -> None:
        ctx.default(_DISPLAY, parameter, value)

    def obj(number: int, name: str, text: str, function: int, offset: int) -> None:
        ctx.object(number, rec.handle, name, text, function, offset)

    raw = flash.byte_at(0x100DB)
    time = {0: 3, 2: 0, 5: 1, 10: 2, 30: 3, 60: 4}.get(raw)
    if time is None:
        time = 3
        default("Zeit ohne Bedienung", "30 min")
    rec[0x30] = time
    if raw:
        standby = allg.word(0x14)
        if standby == NO_OBJECT:
            rec[0x28] = 1
        else:
            rec[0x28] = 2
            obj(standby, "Freigabe Standby-Modus", _SWITCH, 0x29, -9000)
            rec[0x2C] = _invert(allg.bits(6, 7, 1))
    backlight = allg.bits(9, 2, 2)
    rec[0x34] = backlight
    if backlight == 2:
        duration = {1: 0, 3: 1, 5: 2, 10: 3, 30: 4, 60: 5}.get(flash.byte_at(0x10C21))
        if duration is None:
            duration = 1
            default("Dauer Hintergrundbeleuchtung", "3 min")
        rec[0x38] = duration
        enable = allg.word(0x16)
        if enable != NO_OBJECT:
            rec[0x6B] = 1
            obj(enable, "Freigabe Hintergrundbeleuchtung", _SWITCH, 0x2D, -8500)
        rec[0x3C] = _invert(allg.bits(6, 6, 1))
    else:
        rec[0x38] = rec[0x3C] = 1
    if backlight == 3:
        obj(allg.word(0x18), "Hintergrundbeleuchtung", _SWITCH, 0x2B, -8000)
        rec[0x40] = _invert(allg.bits(6, 5, 1))
    else:
        rec[0x40] = 1
    if backlight:
        preset = {0x80: 0, 0xA0: 1}.get(flash.byte_at(0x10C22))
        if preset is None:
            preset = 0
            default("Beleuchtungsstärken-Vorgabe", "Normal")
        rec[0x44] = preset
    else:
        rec[0x6C] = 1
    contrast = {20: 0, 40: 1, 60: 2}.get(flash.byte_at(0x100D9))
    if contrast is None:
        contrast = 1
        default("Kontrast", "Mittel")
    rec[0x54] = contrast
    obj(allg.word(0x1C), "LCD-Kontrast", _VALUE, 0x2A, -7000)
    brightness = allg.word(0x1A)
    value = allg.bits(6, 4, 1)
    rec[0x48] = value
    if value:
        rec[0x50] = 0x7F
    else:
        rec[0x4C] = _invert(allg.bits(6, 3, 1))
    if brightness != NO_OBJECT:
        rec[0x6C] = 1
        text = _VALUE if value else _SWITCH
        obj(brightness, "LCD-Beleuchtungsstärke", text, 0x2C, -7500)
    for index, (offset, byte, bit, name, function) in enumerate(
        (
            (0x1E, 6, 2, "Symbol 'Haus'", 0x2E),
            (0x20, 6, 1, "Symbol 'Innen-Temperatur'", 0x2F),
            (0x22, 6, 0, "Symbol 'Außen-Temperatur'", 0x30),
            (0x24, 7, 7, "Symbol 'Lüfter'", 0x32),
        )
    ):
        number = allg.word(offset)
        present = number != NO_OBJECT
        rec[0x6D + index] = present
        if present:
            obj(number, name, _SWITCH, function, -6500 + 500 * index)
            rec[0x58 + 4 * index] = _invert(allg.bits(byte, bit, 1))
        else:
            rec[0x58 + 4 * index] = 1
    fan = allg.word(0x26)
    if fan != NO_OBJECT:
        rec[0x71] = 1
        obj(fan, "Wert 'Lüfter'", _VALUE, 0x31, -4500)
    # The symbols of the controller, each there without the others.
    if all(allg.word(offset) == NO_OBJECT for offset in range(0x30, 0x3C, 2)):
        return
    more[0x48] = 1
    modes = allg.bits(9, 7, 1)
    more[0x4C] = modes
    switch = "Schalten, EIS1"

    def symbol(offset: int, name: str, text: str, function: int, position: int) -> None:
        number = allg.word(offset)
        if number != NO_OBJECT:
            obj(number, name, text, function, position)

    if modes:
        for offset, name, function, position in (
            (0x30, "Symbol Komfortbetrieb", 0x39, -4960),
            (0x32, "Symbol Standby-Betrieb", 0x3A, -4950),
            (0x34, "Symbol Nachtbetrieb", 0x3B, -4940),
            (0x36, "Symbol Frost-/Hitzeschutz", 0x3C, -4930),
        ):
            symbol(offset, name, switch, function, position)
    else:
        name = "Symbole Regler allgemein"
        symbol(0x30, name, "Statusmeldung allgemein", 0x3D, -4970)
    symbol(0x38, "Symbol Heizen", switch, 0x37, -4990)
    symbol(0x3A, "Symbol Kühlen", switch, 0x38, -4989)


def _general(ctx: Context, rec: Rec) -> None:
    """Return to level 0, the rotary knob, the languages and the password."""
    flash, allg = ctx.flash, ctx.allg

    def default(parameter: str, value: str) -> None:
        ctx.default(_DISPLAY, parameter, value)

    def obj(number: int, name: str, text: str, function: int, offset: int) -> None:
        ctx.object(number, rec.parent, name, text, function, offset)

    back = {0: 0, 2: 1, 5: 2, 10: 3, 30: 4, 60: 5}.get(flash.byte_at(0x100DA))
    if back is None:
        back = 2
        default("Automatisch zur Display-Ebene 0", "5 min")
    rec[0x28] = back
    knob = allg.bits(9, 0, 2)
    if knob == 3:
        knob = 1
        default("Drehknopf-Beleuchtung", "Immer EIN")
    rec[0x2C] = knob
    if knob == 2:
        obj(allg.word(0x28), "Drehknopfbeleuchtung", _SWITCH, 0x33, -4000)
        rec[0x30] = _invert(allg.bits(7, 6, 1))
    for address, field, low, high, initial, parameter, text in (
        (
            0x1004D,
            0x34,
            4,
            50,
            6,
            "Zeit für 'Langen Tastendruck' (0,4..5) * 1 sek",
            "0.6",
        ),
        (
            0x1004E,
            0x38,
            60,
            150,
            150,
            "Zeit für Tastendruck 'Servicemodus' (6..15) * 1 sek",
            "15",
        ),
    ):
        raw = flash.byte_at(address)
        if not low <= raw <= high:
            raw = initial
            default(parameter, text)
        rec[field] = raw
    sensitivity = {1: 2, 2: 1, 3: 0}.get(flash.byte_at(0x1004F))
    if sensitivity is None:
        sensitivity = 2
        default("Empfindlichkeit des Drehknopfes", "Hoch")
    rec[0x3C] = sensitivity
    rec[0x6B] = flash.bits_at(0x100DD, 1, 1)
    rec[0x6C] = flash.bits_at(0x100DD, 0, 1)
    language = flash.byte_at(0x100D8)
    if language > 1:
        language = 0
        default("Sprachen-Vorgabe", "Sprache 1")
    rec[0x40] = language
    choice = allg.word(0x2A)
    if choice == NO_OBJECT:
        rec[0x44] = 1
    else:
        rec[0x6D] = 1
        obj(choice, "Sprachauswahl", _SWITCH, 0x34, -3500)
        rec[0x44] = _invert(allg.bits(7, 5, 1))
    password = ctx.eeprom.word_at(0x298)
    if password <= 9999:
        rec[0x7C] = f"{password:04d}"
    else:
        rec[0x7C] = "1234"
        default("Passwort für Display-Ebenen (4 Ziffern)", "1234")
    unlock = allg.word(0x2E)
    if unlock != NO_OBJECT:
        rec[0x6E] = 1
        obj(unlock, "Aufheben Passwort-Schutz", _SWITCH, 0x35, -3000)
    change = allg.word(0x2C)
    if change != NO_OBJECT:
        rec[0x6F] = 1
        obj(change, "Passwort-Änderung", "Wert, EIS 10", 0x36, -3250)


def _system_texts(ctx: Context, chain: list[Rec]) -> None:
    """The fixed texts of the display in both languages. Four of them are read twice from
    the language 1 address."""
    flash = ctx.flash
    password, ok, back, alarms = chain
    password[0x74] = flash.text(0x13C74)
    password[0x78] = flash.text(0x15674)
    line = flash.sub(_OK_LINE, _LINE_SIZE)
    number = line.byte(2)
    if not number:
        raise Failed("The line of the text 'Ok' has no data point")
    point = flash.sub(_DATA_POINTS + (number - 1) * _DATA_POINT_SIZE, _DATA_POINT_SIZE)
    pointer = point.dword(1) & 0xFFFFFF
    if point.byte(0) or not pointer:
        raise Failed("The data point of the text 'Ok' has no text")
    for field, initial in ((0x74, "Ok"), (0x78, "ok")):
        try:
            text = flash.text(pointer)
        except Failed:
            text = initial
            ctx.default(_DISPLAY, f"Ok-Sprache {1 + (field == 0x78)}", initial)
        ok[field] = text
        pointer += _length(text) + 1
    nn = flash.text(0x16100)
    ok[0x7C] = nn
    ok[0x80] = flash.text(0x16101 + _length(nn))
    for rec, field, address in (
        (back, 0x74, 0x13C5E),
        (back, 0x7C, 0x1369C),
        (alarms, 0x74, 0x13C32),
        (alarms, 0x7C, 0x13C48),
    ):
        rec[field] = rec[field + 4] = flash.text(address)


def _level_0(ctx: Context, parent: int) -> None:
    """Display level 0: its lines, the master function, the symbols and the background
    image."""
    flash, allg = ctx.flash, ctx.allg
    rec = ctx.db.create(RecordType.DISPLAY_LEVEL_0, parent, _LEVEL_0)
    rec[0x1C] = 1
    used = [
        bool(flash.bits_at(_LINES + 1 + _LINE_SIZE * index, 5, 2)) for index in range(4)
    ]
    first, second, third = (
        flash.bits_at(_LINES + _LINE_SIZE * index, 0, 2) for index in range(3)
    )
    arrangement = {
        (True, True, True, True): 0,
        (True, True, False, False): 1,
        (True, False, False, False): 2,
    }.get((used[0], used[1], used[2], used[3]))
    if arrangement is None and used == [True, True, True, False]:
        arrangement = {(1, 0, 0): 3, (0, 1, 0): 5, (0, 0, 1): 4}.get(
            (first, second, third)
        )
    if arrangement is None:
        arrangement = 0
        ctx.default(_LEVEL_0, "Darstellung der Zeilen", "Zeilenanordnung 1")
    rec[0x28] = arrangement
    image = _background_image(flash)
    if image is not None:
        ctx.image = image
        rec[0x7C] = _IMAGE_NAME
    rec[0x6B] = flash.bits_at(0x10C2A, 4, 1)
    master = allg.word(0xA)
    if master == NO_OBJECT:
        rec[0x6D] = 1
    else:
        rec[0x6C] = 1
        value = allg.bits(7, 3, 1)
        rec[0x38] = value
        raw = allg.byte(0xE)
        if value:
            rec[0x3C] = raw
        elif raw > 1:
            rec[0x6D] = 1
            ctx.default(_LEVEL_0, "Schaltwert Master-Funktion", "Ein")
        else:
            rec[0x6D] = raw
        text = _VALUE if value else "Schalten, EIS 1"
        ctx.object(master, rec.handle, "Master-Funktion", text, 0x3E, -1000)
    for index, bit in enumerate((6, 5, 4)):
        rec[0x6E + index] = allg.bits(9, bit, 1)
    for number in range(1, 5):
        if number == 1 or used[number - 1]:
            _level_0_line(ctx, rec.handle, number)


def _level_0_line(ctx: Context, parent: int, number: int) -> None:
    flash = ctx.flash
    unit = f"{_LEVEL_0}: Zeile {number}"
    rec = ctx.db.create(RecordType.DISPLAY_LEVEL_0_LINE, parent, "Zeile")
    more = ctx.db.chain(rec, 1, "Zeile")[0]
    rec[0x3C] = rec[0x1C] = number
    line = _LINES + _LINE_SIZE * (number - 1)
    font = flash.bits_at(line, 0, 2)
    font = 0 if font == 3 else font
    rec[0x38] = font
    limit = (22, 11, 5)[font]
    scale = 1 << font
    texts = [flash.text(base + TEXT_SIZE * (number - 1)) for base in _TEXTS]
    rec[0x80], more[0x80] = texts
    rec.name = texts[ctx.line_names - 1] if ctx.line_names else f"Zeile {number}"
    rec[0x28] = x_position(
        ctx,
        unit,
        flash.byte_at(line + 3),
        limit,
        "X-Position des Textes (1..%d)",
        scale=scale,
    )
    code = flash.bits_at(line, 2, 6)
    function = {1: 1, 2: 3, 3: 2, 0x3F: 0}.get(code)
    if code == 4 and not font:
        function = 4
    if function is None:
        function = 0 if font else 4
        ctx.default(
            unit, "Zeilenfunktion", "Keine Funktion" if font else "Datum + Uhrzeit"
        )
    elif function == 1:
        _level_0_value(ctx, unit, rec, line, limit, scale)
    elif function:
        if function in (2, 4):
            offset = 7 if function == 4 else 4
            date = flash.byte_at(line + offset)
            rec[0x44] = x_position(
                ctx, unit, date, limit, "X-Position des Datums", scale=scale
            )
        if function in (3, 4):
            time = flash.byte_at(line + 4)
            rec[0x40] = x_position(
                ctx, unit, time, limit, "X-Position der Uhrzeit", scale=scale
            )
    rec[0x2C] = function


def _level_0_value(
    ctx: Context, unit: str, rec: Rec, line: int, limit: int, scale: int
) -> None:
    flash = ctx.flash
    total, decimals = flash.byte_at(line + 6), flash.byte_at(line + 7)
    if total > 22 or decimals > 2:
        rec[0x48], rec[0x4C] = 3, 1
        ctx.default(unit, "Vorkommastellen (1..8)", "3")
        ctx.default(unit, "Nachkommastellen (0..2)", "1")
    else:
        digits = total - (1 if decimals else 0) - decimals
        if not 1 <= digits <= 8:
            digits = 3
            ctx.default(unit, "Vorkommastellen (1..8)", "3")
        rec[0x48], rec[0x4C] = digits, decimals
    rec[0x34] = x_position(
        ctx,
        unit,
        flash.byte_at(line + 4),
        limit,
        "X-Position des Wertes (1..%d)",
        scale=scale,
    )
    index = (line - _LINES) // _LINE_SIZE
    descriptor = next(
        (
            address
            for address in range(0x7B46, 0x7B46 + 0x9F * 8, 8)
            if ctx.upc.byte_at(address + 1) == index
        ),
        None,
    )
    if descriptor is None:
        raise Failed(f"No data point describes the line {index + 1} of display level 0")
    number = ctx.upc.word_at(descriptor + 4)
    if number != NO_OBJECT:
        ctx.object(number, rec.handle, rec.name, "Wert, EIS 5", 0x13, -10)
    register = ctx.db.create(
        RecordType.REGISTER, rec.handle, "Zeilenregister:Wert, EIS 5"
    )
    register[0x28] = -1
    register[0x38] = 4
    register[0x50] = 3
    register[0x58] = 3
    for offset in (0x6B, 0x6D, 0x6E):
        register[offset] = 1


def _temperature(ctx: Context, parent: int) -> None:
    name = "Raumtemperaturmessung"
    dm = ctx.temperature
    rec = ctx.db.create(RecordType.ROOM_TEMPERATURE, parent, name)
    rec[0x1C] = 3
    rec[0x28] = 4
    rec[0x38] = 3
    rec[0x3C] = 15
    raw = dm.byte(4)
    mode = 0 if raw == 0xFF else 1 if raw == 0 else 2
    rec[0x24] = mode
    if mode == 2:
        mix = {26: 0, 51: 1, 77: 2, 102: 3, 128: 4, 153: 5, 179: 6, 204: 7, 230: 8}.get(
            raw
        )
        if mix is None:
            mix = 4
            ctx.default(name, "Messwertbildung intern zu extern", "50% zu 50%")
        rec[0x28] = mix
    if mode != 1:
        rec[0x2C] = signed(dm.byte(5))
    if mode:
        rec[0x30] = signed(dm.byte(6))
        rec[0x34] = _minutes(
            ctx,
            name,
            dm.word(0xA),
            0,
            "Abfragezeit für externen Fühler (0..255) * 1 min; 0 = inaktiv",
        )
    rec[0x38] = dm.byte(7)
    rec[0x3C] = _minutes(
        ctx,
        name,
        dm.word(8),
        15,
        "Zyklisches Senden der Raumtemperatur (0..255) * 1 min; 0 = inaktiv",
    )
    text = "Temperaturwert, EIS 5"
    if mode:
        ctx.object(dm.word(0), rec.handle, "Externer Temp.-Fuehler", text, 0x49, 20)
    ctx.object(dm.word(2), rec.handle, "Ist-Temperatur", text, 0x48, 10)


def _minutes(ctx: Context, unit: str, raw: int, initial: int, parameter: str) -> int:
    if raw // 6 <= 255:
        return raw // 6
    ctx.default(unit, parameter, str(initial))
    return initial


def _call_system(ctx: Context, parent: int) -> None:
    name = "Rufsystem"
    flash, dm = ctx.flash, ctx.call
    rec = ctx.db.create(RecordType.CALL_SYSTEM, parent, name)
    rec[0x1C] = 6
    lighting = {0: 1, 1: 0, 2: 2}.get(flash.bits_at(0x126FA, 5, 2))
    if lighting is None:
        lighting = 1
        ctx.default(name, "LCD-Beleuchtung bei Eintreffen eines Rufes", "Ein")
    rec[0x28] = lighting
    signal = flash.bits_at(0x126FA, 0, 3)
    if signal > 3:
        signal = 1
        ctx.default(name, "Akustisches Signal", "Signal 1")
    rec[0x2C] = signal
    ctx.object(dm.word(0), rec.handle, name, "Meldungsnummer, EIS 6", 0x90, -1500)
    ctx.object(dm.word(2), rec.handle, name, "Text, EIS 15", 0x91, -1000)
    for message in range(1, 6):
        record = ctx.db.create(RecordType.CALL_SYSTEM_MESSAGE, rec.handle, "Meldung")
        record[0x1C] = message
        more = ctx.db.continuation(
            record, record.handle, f"Next from Meldung {message} {record.handle}"
        )
        for target, base in ((record, 0x13DA8), (more, 0x157A8)):
            for line in range(4):
                target[0x78 + 4 * line] = flash.text(
                    base + 0x58 * (message - 1) + TEXT_SIZE * line
                )


def _background_image(flash: View) -> Section | None:
    """The background image as the plug-in stores it, None when the device has none."""
    if not all(flash.byte_at(_IMAGE_FLAGS + index) for index in range(3)):
        return None
    pages = flash.block(_IMAGE, _IMAGE_WIDTH * _IMAGE_HEIGHT // 8)
    rows = [
        [
            bool(pages[(y >> 3) * _IMAGE_WIDTH + x] >> (7 - (y & 7)) & 1)
            for x in range(_IMAGE_WIDTH)
        ]
        for y in range(_IMAGE_HEIGHT)
    ]
    return image_section([Picture(_IMAGE_NAME, to_bmp(rows))])
