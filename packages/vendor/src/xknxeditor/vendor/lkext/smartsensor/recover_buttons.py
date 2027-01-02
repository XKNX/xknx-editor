"""The push-button sensors of the room unit and of the push-button modules, and the light
scene function of the room unit."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from xknxeditor.vendor.lkext.records import RecordType
from xknxeditor.vendor.lkext.smartsensor.model import Text

from .recover_base import NO_OBJECT, TEXT_SIZE, Context, Rec, View, modules

__all__ = ["device_rockers", "hardware_modules", "scene_function"]

_MODULE = 0x800F
_HEADER_SIZE = 0x12
_KEYS_SIZE = 0x70
_KEY_SIZE = 14
_SWITCH = "Schalten, EIS 1"
_LED = "Funktion der Status-LED"
_ACTUATION = "Betätigungsanzeige"
_ROCKER_PRESS = "Befehl beim Drücken der Wippe"
_HUNDRED_MS = "100 ms"
_TIME_BASES = {0: 0, 1: 1, 2: 4}
_BRIGHTER = {raw: 15 - raw for raw in range(9, 16)}
_DARKER = {raw: 7 - raw for raw in range(1, 8)}
# The press commands of the left and the right key of a rocker that switches.
_ROCKER_SWITCH = {(0, 0): 0, (3, 1): 1, (1, 3): 2, (2, 2): 3, (3, 3): 4, (1, 1): 5}
# The status LED modes of the left and the right key of a rocker.
_ROCKER_STATUS = {
    (2, 2): 0,
    (2, 0): 1,
    (0, 2): 2,
    (3, 3): 3,
    (3, 0): 4,
    (0, 3): 5,
    (1, 1): 6,
    (0, 0): 7,
}
# What an analog value transmitter sends.
_ANALOG_KINDS = (
    "Temperaturwertgeber, EIS 5",
    "Helligkeitswertgeber (EIS 5)",
    "Wertgeber, Eis10",
)
_SCENE_UNIT = "Lichtszenen-Funktion"
_OUTPUTS = 12
_SCENES = 8
_OUTPUT_TEXTS = (0x136B2, 0x150B2)
_OUTPUT_VALUES = 0x122B2
_SCENE_FLAGS = 0x11132
_SCENE_TEXTS = (0x135D6, 0x14FD6)
_SCENE_VALUES = 0x100
_SCENE_SIZE = 0x33

type _Function = Callable[[Context, View, Rec, str, int], None]


def _same(values: Iterable[int]) -> dict[int, int]:
    return {value: value for value in values}


def device_rockers(ctx: Context, parent: int) -> None:
    """The push-button sensor of the room unit."""
    _push_buttons(ctx, ctx.buttons, ctx.keys, None, parent)


def hardware_modules(ctx: Context) -> None:
    """The push-button modules."""
    root = ctx.db.create(
        RecordType.HARDWARE_MODULE_FOLDER, 1, "Raumtemperaturregler-Funktion"
    )
    root[0x1C] = 0x2D
    for index, base in enumerate(modules(ctx.upc, ctx.konfig, _MODULE), 1):
        header = ctx.upc.sub(base, _HEADER_SIZE)
        keys = ctx.upc.sub(base + _HEADER_SIZE, _KEYS_SIZE)
        _push_buttons(ctx, header, keys, index, root.handle)


def _push_buttons(
    ctx: Context, header: View, keys: View, index: int | None, parent: int
) -> None:
    """A push-button sensor: of the room unit, or the push-button module ``index``."""
    module = index is not None
    name = "Modul Bedienwippen" if module else "Bedienwippen Raumbediengerät"
    rec = ctx.db.create(
        RecordType.MODULE_ROCKERS if module else RecordType.DEVICE_ROCKERS,
        parent,
        name,
    )
    rec[0x1C] = 2 if index is None else index
    rec[0x6B] = 1
    rec[0x6D] = 1
    rec[0x28] = 0xFF
    base = 0
    if module:
        base = 6
        _alarm(ctx, header, rec, name)
        rec[0x6D] = header.bits(7, 7, 1)
    count = ctx.pick(
        name,
        header.byte(base),
        {0x18: 2, 0x19: 4, 0x1A: 6, 0x1B: 8},
        8,
        "Wippenanzahl",
        "4",
    )
    rec[0x30] = count
    rec[0x2C] = ctx.pick(
        name,
        header.bits(base + 1, 0, 5),
        {6: 0, 7: 1, 8: 2},
        2,
        "Leuchtdauer der Betätigungsanzeige",
        "3 s",
    )
    _lock(ctx, header, base, rec.handle)
    _actuation(ctx, keys, count, rec.handle)


def _alarm(ctx: Context, header: View, rec: Rec, name: str) -> None:
    """The alarm on removing the push-button module."""
    alarm = header.bits(7, 5, 1)
    rec[0x6A] = alarm
    if not alarm:
        return
    reset = header.bits(7, 6, 1)
    rec[0x6C] = reset
    value_format = header.bits(8, 7, 1)
    rec[0x24] = value_format
    raw = header.byte(9)
    if not value_format:
        rec[0x6B] = 1 if raw > 1 else raw
        if raw > 1:
            ctx.default(name, "Schaltwert", "1")
    elif not reset:
        rec[0x28] = raw
    elif raw:
        # The value itself is not kept.
        rec[0x6B] = 1
    else:
        rec[0x28] = 1
        ctx.default(name, "Wert (1..255)", "1")
    text = "Wert, EIS 6" if value_format else _SWITCH
    ctx.object(header.word(0xA), rec.handle, "Alarmmeldung", text, 0x1E, -1000)


def _lock(ctx: Context, header: View, base: int, parent: int) -> None:
    name = "Sperren"
    rec = ctx.db.create(RecordType.PUSH_BUTTON_DISABLE, parent, name)
    rec[0x1C] = 1
    mode = (2, 3, 0, 1)[header.bits(base + 2, 5, 2)]
    rec[0x24] = mode
    if mode == 2:
        rec[0x6A] = 1
        return
    rockers = header.bits(base + 2, 0, 4)
    if mode == 0:
        for rocker in range(4):
            rec[0x6B + rocker] = 1 - (rockers >> rocker & 1)
    elif mode == 3:
        rec[0x28] = ctx.pick(
            name,
            rockers,
            {1: 0, 2: 1, 4: 2, 8: 3},
            1,
            "Verhalten wie Wippe",
            "Wippe 2",
        )
    rec[0x6A] = 1 - header.bits(base + 2, 4, 1)
    ctx.objects.create(
        header.word(base + 6),
        rec.handle,
        "Tastsensor",
        "Sperren, EIS 1",
        -7900,
        0x19,
        update=True,
    )


def _actuation(ctx: Context, keys: View, count: int, parent: int) -> None:
    """The keys and rockers: a pair of keys is one rocker when its first key says so."""
    rec = ctx.db.create(RecordType.PUSH_BUTTON_ACTUATION, parent, "Betätigung")
    rec[0x1C] = 2
    key = 1
    while key <= count:
        offset = _KEY_SIZE * (key - 1)
        # A key without function still has its status object, an unused one has none.
        empty = (
            keys.word(offset + 0xC) == NO_OBJECT
            and keys.byte(offset) == 0xFF
            and keys.bits(offset + 1, 0, 3) == 0
        )
        if key % 2:
            rec[0x24 + 2 * (key - 1)] = 0 if empty else keys.bits(offset + 1, 3, 1) + 1
        address = keys.start + offset
        if empty:
            key += 2
        elif keys.sub(address, _KEY_SIZE).bits(1, 3, 1):
            _rocker(ctx, keys.sub(address, 2 * _KEY_SIZE), (key + 1) >> 1, rec.handle)
            key += 2
        else:
            _key(ctx, keys.sub(address, _KEY_SIZE), key, rec.handle)
            key += 1


def _object(
    ctx: Context,
    data: View,
    offset: int,
    parent: int,
    name: str,
    text: str,
    function: int,
    position: int,
) -> None:
    ctx.objects.create(
        data.word(offset), parent, name, text, position, function, update=True
    )


def _led(
    ctx: Context,
    data: View,
    name: str,
    valid: Iterable[int],
    initial: int = 4,
    text: str = _ACTUATION,
) -> int:
    return ctx.pick(name, data.bits(1, 0, 3), _same(valid), initial, _LED, text)


def _key(ctx: Context, data: View, number: int, parent: int) -> None:
    name = f"Taste {number}"
    rec = ctx.db.create(RecordType.BUTTON, parent, name)
    rec[0x1C] = number
    rec[0x2C] = number
    found = _KEY_FUNCTIONS.get(data.byte(0))
    value, kind, title, handler = found or _KEY_FUNCTIONS[1]
    rec[0x28] = value
    function = ctx.db.create(kind, rec.handle, title)
    handler(ctx, data, function, name, rec.handle)
    if found is None:
        ctx.default(name, "Funktion der Taste", title)
    rec[0x24] = function.handle


def _key_none(ctx: Context, data: View, rec: Rec, name: str, parent: int) -> None:
    rec[0x24] = _led(ctx, data, name, range(4), 2, "Statusanzeige (Schaltobjekt)")
    _object(ctx, data, 0xC, parent, name, "Status", 0x20, -100)


def _key_switch(ctx: Context, data: View, rec: Rec, name: str, parent: int) -> None:
    rec[0x2C] = _led(ctx, data, name, range(5))
    rec[0x24] = data.bits(1, 6, 2)
    rec[0x28] = data.bits(1, 4, 2)
    _object(ctx, data, 6, parent, name, _SWITCH, 3, -1100)


def _key_dim(ctx: Context, data: View, rec: Rec, name: str, parent: int) -> None:
    rec[0x30] = _led(ctx, data, name, range(5))
    press = ctx.pick(
        name,
        data.bits(1, 4, 2),
        {1: 1, 2: 2, 3: 0},
        2,
        "Befehl beim Drücken der Taste, Tastenfunktion",
        "Heller / Dunkler (UM)",
    )
    rec[0x2C] = press
    _dim(ctx, data, rec, name, parent, 0x34, press in (1, 2), press in (0, 2))


def _dim(
    ctx: Context,
    data: View,
    rec: Rec,
    name: str,
    parent: int,
    steps: int,
    brighter: bool,
    darker: bool,
) -> None:
    """The fields of dimming from the field ``steps`` on: the steps brighter and darker,
    the time between switching and dimming (base and factor) and between two dimming
    telegrams."""
    rec[steps] = 6
    rec[steps + 4] = 6
    if brighter:
        rec[steps] = ctx.pick(
            name, data.bits(2, 4, 4), _BRIGHTER, 6, "Heller dimmen um", "100%"
        )
    if darker:
        rec[steps + 4] = ctx.pick(
            name, data.bits(2, 0, 4), _DARKER, 6, "Dunkler dimmen um", "100%"
        )
    rec[0x28] = data.bits(1, 6, 1)
    rec[steps + 8] = ctx.pick(
        name,
        data.bits(3, 4, 3),
        _same(range(2)),
        0,
        "Zeit zwischen Schalten und Dimmen, Basis",
        _HUNDRED_MS,
    )
    factor = data.byte(4)
    if not factor:
        factor = 4
        ctx.default(name, "Zeit zwischen Schalten und Dimmen, Faktor (1..255)", "4")
    rec[steps + 0xC] = factor
    repeat = data.bits(3, 3, 1)
    rec[0x24] = repeat
    if repeat:
        rec[steps + 0x10] = ctx.pick(
            name,
            data.bits(3, 0, 3),
            {raw: raw - 1 for raw in range(1, 8)},
            0,
            "Zeit zwischen zwei Dimmtelegrammen",
            "200 ms",
        )
    _object(ctx, data, 6, parent, name, _SWITCH, 0x1F, -1000)
    _object(ctx, data, 8, parent, name, "Dimmen", 8, -900)


def _key_blind(ctx: Context, data: View, rec: Rec, name: str, parent: int) -> None:
    rec[0x2C] = _led(ctx, data, name, (0, 1, 4))
    _blind_times(ctx, data, rec, name, 0x38)
    rec[0x28] = ctx.pick(
        name, data.bits(1, 4, 2), {0: 1, 1: 0}, 1, "Jalousie Tastenfunktion", "AUF"
    )
    _blind_slats(ctx, data, rec, name, parent, 0x30)


def _blind_times(ctx: Context, data: View, rec: Rec, name: str, time: int) -> None:
    """The operating concept and, for step-move-step, the time between short and long
    operation (base and factor from the field ``time`` on)."""
    concept = ctx.pick(
        name,
        data.bits(1, 6, 2),
        {0: 1, 1: 0},
        1,
        "Bedienkonzept (Telegrammfolge)",
        "Step-Move-Step",
    )
    rec[0x24] = concept
    rec[time] = 1
    rec[time + 4] = 3
    if concept:
        rec[time] = ctx.pick(
            name,
            data.bits(2, 0, 4),
            _TIME_BASES,
            1,
            "Zeit zwischen Kurz- und Langzeitbetrieb, Basis",
            _HUNDRED_MS,
        )
        rec[time + 4] = data.byte(4)


def _blind_slats(
    ctx: Context, data: View, rec: Rec, name: str, parent: int, slats: int
) -> None:
    rec[slats] = ctx.pick(
        name,
        data.bits(2, 4, 4),
        _TIME_BASES,
        1,
        "Lamellenverstellzeit, Basis",
        _HUNDRED_MS,
    )
    rec[slats + 4] = data.byte(5)
    _object(ctx, data, 6, parent, name, "Kurzzeitbetrieb", 0x0B, -800)
    _object(ctx, data, 8, parent, name, "Langzeitbetrieb", 0x0C, -700)


def _key_scene(ctx: Context, data: View, rec: Rec, name: str, parent: int) -> None:
    rec[0x28] = _led(ctx, data, name, (0, 1, 4))
    rec[0x2C] = ctx.pick(
        name,
        data.byte(3) + 1 & 0xFF,
        _same(range(1, 65)),
        1,
        "Lichtszene (1..64)",
        "1",
    )
    rec[0x6A] = ctx.pick(
        name, data.bits(1, 4, 3), _same(range(2)), 0, "Speicherfunktion", "Nein"
    )
    _object(ctx, data, 6, parent, name, "Lichtszenennebenstelle", 0x14, -500)


def _key_value(ctx: Context, data: View, rec: Rec, name: str, parent: int) -> None:
    rec[0x2C] = _led(ctx, data, name, (0, 1, 4))
    rec[0x38] = data.byte(3)
    long_press = data.bits(1, 7, 1)
    rec[0x24] = long_press
    rec[0x30] = 1
    rec[0x34] = 10
    if long_press:
        rec[0x30] = data.bits(2, 4, 2)
        rec[0x34] = ctx.pick(
            name,
            data.bits(2, 0, 4),
            _same(range(1, 11)),
            10,
            "Schrittweite (1..10)",
            "10",
        )
    _object(ctx, data, 6, parent, name, "Dimmwertgeber", 9, -600)


def _key_analog_value(
    ctx: Context, data: View, rec: Rec, name: str, parent: int
) -> None:
    rec[0x2C] = _led(ctx, data, name, range(4))
    kind = ctx.pick(
        name,
        data.bits(1, 4, 3),
        {3: 0, 2: 1, 5: 2},
        0,
        "Funktion als",
        _ANALOG_KINDS[0],
    )
    rec[0x28] = kind
    long_press = data.bits(1, 7, 1)
    rec[0x24] = long_press
    if long_press:
        # The compiler writes 0.5 s and 3 s as the same two bits.
        rec[0x30] = ctx.pick(
            name,
            data.bits(2, 4, 2),
            {0: 0, 2: 1, 3: 2},
            0,
            "Zeit zwischen zwei Telegrammen",
            "0,5 s",
        )
        if kind == 2:
            rec[0x44] = ctx.pick(
                name,
                data.bits(2, 0, 4),
                _same(range(12)),
                0,
                Text("Steps", "Schrittweite"),
                "1",
            )
    rec[(0x40, 0x38, 0x48)[kind]] = data.byte(3) << 8 | data.byte(4)
    # Unlike with the other functions, the numbers of the objects start at byte 7.
    for offset, text, function, position in (
        (7, _ANALOG_KINDS[kind], 0x13, -600),
        (0xB, "Status", 0x20, -100),
    ):
        if data.word(offset) != NO_OBJECT:
            _object(ctx, data, offset, parent, name, text, function, position)


def _key_controller(ctx: Context, data: View, rec: Rec, name: str, parent: int) -> None:
    rec[0x24] = _led(ctx, data, name, (0, 1, 4, 5, 6))
    rec[0x2C] = ctx.pick(
        name,
        data.bits(1, 4, 4),
        {2: 0, 3: 1, 4: 2, 5: 3},
        0,
        "Betriebsmodus",
        Text("Comfort operation", "Komfortbetrieb"),
    )
    _object(ctx, data, 6, parent, name, "Betriebsmodusumsch.", 0x4E, -100)


# Function code: value, record type and name of the function record, and its fields.
_KEY_FUNCTIONS: dict[int, tuple[int, RecordType, str, _Function]] = {
    0x01: (1, RecordType.BUTTON_SWITCH, "Schalten/Tasten", _key_switch),
    0x02: (2, RecordType.BUTTON_DIM, "Dimmen", _key_dim),
    0x03: (3, RecordType.BUTTON_BLIND, "Jalousie", _key_blind),
    0x04: (4, RecordType.BUTTON_SCENE_EXTENSION, "Lichtszenennebenstelle", _key_scene),
    0x05: (5, RecordType.BUTTON_VALUE, "Wertgeber", _key_value),
    0x06: (6, RecordType.BUTTON_ANALOG_VALUE, "Analogwertgeber", _key_analog_value),
    0x08: (
        7,
        RecordType.BUTTON_CONTROLLER,
        "Betriebsmodus-Umschaltung",
        _key_controller,
    ),
    0xFF: (0, RecordType.BUTTON_NONE, "Keine Funktion", _key_none),
}


def _rocker(ctx: Context, data: View, number: int, parent: int) -> None:
    name = f"Wippe {number}"
    rec = ctx.db.create(RecordType.ROCKER, parent, name)
    rec[0x1C] = 2 * number - 1
    rec[0x2C] = number
    found = _ROCKER_FUNCTIONS.get(data.byte(0))
    value, kind, title, handler = found or _ROCKER_FUNCTIONS[1]
    rec[0x28] = value
    function = ctx.db.create(kind, rec.handle, title)
    if handler is not None:
        handler(ctx, data, function, name, rec.handle)
    if found is None:
        ctx.default(name, "Funktion der Wippe", title)
    rec[0x24] = function.handle
    _rocker_status(ctx, data, name, rec.handle)


def _rocker_switch(ctx: Context, data: View, rec: Rec, name: str, parent: int) -> None:
    rec[0x24] = ctx.pick(
        name,
        (data.bits(1, 6, 2), data.bits(0xF, 6, 2)),
        _ROCKER_SWITCH,
        2,
        _ROCKER_PRESS,
        "Links EIN / Rechts AUS",
    )
    rec[0x6A] = data.bits(3, 7, 1)
    _object(ctx, data, 6, parent, name, _SWITCH, 3, -1100)


def _rocker_dim(ctx: Context, data: View, rec: Rec, name: str, parent: int) -> None:
    rec[0x2C] = ctx.pick(
        name,
        data.bits(1, 4, 2),
        {1: 0, 2: 2, 3: 1},
        0,
        _ROCKER_PRESS,
        "Links Heller (EIN) / Rechts Dunkler (AUS)",
    )
    rec[0x6A] = data.bits(3, 7, 1)
    _dim(ctx, data, rec, name, parent, 0x30, True, True)


def _rocker_blind(ctx: Context, data: View, rec: Rec, name: str, parent: int) -> None:
    _blind_times(ctx, data, rec, name, 0x28)
    rec[0x30] = ctx.pick(
        name,
        data.bits(1, 4, 2),
        _same(range(2)),
        0,
        _ROCKER_PRESS,
        "Links Jalousie AUF / Rechts Jalousie AB",
    )
    _blind_slats(ctx, data, rec, name, parent, 0x34)


_ROCKER_FUNCTIONS: dict[int, tuple[int, RecordType, str, _Function | None]] = {
    0x00: (0, RecordType.ROCKER_NONE, "Keine Funktion", None),
    0x01: (1, RecordType.ROCKER_SWITCH, "Schalten", _rocker_switch),
    0x02: (2, RecordType.ROCKER_DIM, "Dimmen", _rocker_dim),
    0x03: (3, RecordType.ROCKER_BLIND, "Jalousie", _rocker_blind),
    # Its only command is 0, which the function record has anyway.
    0x08: (4, RecordType.ROCKER_CONTROLLER, "Betriebsmodus-Umschaltung", None),
}


def _rocker_status(ctx: Context, data: View, name: str, parent: int) -> None:
    rec = ctx.db.create(RecordType.ROCKER_STATUS, parent, "Status Wippe")
    status = ctx.pick(
        name,
        (data.bits(1, 0, 3), data.bits(0xF, 0, 3)),
        _ROCKER_STATUS,
        0,
        "Statusobjekt anzeigen über",
        "Linke und rechte Status-LED",
    )
    rec[0x24] = status
    # The LEDs that are always on or always off show no object, and a rocker for the
    # controller has none: its descriptor holds 0 there.
    if status not in (6, 7) and data.byte(0) != 0x08:
        _object(ctx, data, 0xC, rec.handle, name, "Status", 0x20, -100)


def _value_type(scenes: View, output: int) -> int:
    """Whether the light scene output ``output`` sends values (1) or switches (0)."""
    if output <= 8:
        return scenes.bits(2, output - 1, 1)
    return scenes.bits(3, output - 9, 1)


def scene_function(ctx: Context, parent: int) -> None:
    """The light scene function: its outputs and its scenes."""
    scenes = ctx.scenes
    rec = ctx.db.create(RecordType.SCENE_FUNCTION, parent, _SCENE_UNIT)
    rec[0x1C] = 4
    rec[0x6B] = scenes.word(4) != NO_OBJECT
    rec[0x24] = scenes.byte(0)
    node = f"Next from {_SCENE_UNIT} {rec.handle}"
    previous = rec
    for output in range(1, _OUTPUTS + 1):
        names = ctx.db.continuation(previous, rec.handle, node)
        texts = ctx.db.continuation(names, rec.handle, node)
        previous = texts
        _scene_output(ctx, names, texts, output, rec.handle)
    number = scenes.word(0x2C)
    if number != NO_OBJECT:
        ctx.object(
            number,
            rec.handle,
            "Lichtszenennebenstellen-Eingang",
            "Wert, EIS 6",
            0x14,
            -1000,
        )
    for scene in range(1, _SCENES + 1):
        _scene(ctx, scene, rec.handle)


def _scene_output(
    ctx: Context, names: Rec, texts: Rec, output: int, parent: int
) -> None:
    """Output ``output``: its type and names, the texts of its two values and its
    object."""
    flash = ctx.flash
    values = _value_type(ctx.scenes, output)
    names[0x28] = values + 1
    names[0x2C] = 2
    for offset, address in zip((0x78, 0x7C), _OUTPUT_TEXTS, strict=True):
        names[offset] = flash.text(address + TEXT_SIZE * (output - 1))
    shown = ["Aus", "Off", "Ein", "On"]
    if not values:
        pointer = flash.dword_at(_OUTPUT_VALUES + 26 * (output - 1)) & 0xFFFFFF
        if pointer:
            shown = flash.texts(pointer, 4)
    for offset, text in zip((0x78, 0x7C, 0x80, 0x84), shown, strict=True):
        texts[offset] = text
    number = ctx.scenes.word(4 + 2 * (output - 1))
    if number != NO_OBJECT:
        text, function = (
            ("Wertgeber, EIS 6", output + 0x9F) if values else (_SWITCH, output + 0x92)
        )
        ctx.object(
            number, parent, f"Lichtszenen-Ausgang {output}", text, function, -2000
        )


def _scene(ctx: Context, number: int, parent: int) -> None:
    """Light scene ``number``, when the device has it."""
    flash = ctx.flash
    if not flash.bits_at(_SCENE_FLAGS + 8 * (number - 1), 5, 2):
        return
    data = ctx.eeprom.sub(_SCENE_VALUES + _SCENE_SIZE * (number - 1), _SCENE_SIZE)
    name = f"Lichtszene {number}"
    rec = ctx.db.create(RecordType.SCENE, parent, name)
    rec[0x1C] = number
    for offset, address in zip((0x80, 0x84), _SCENE_TEXTS, strict=True):
        rec[offset] = flash.text(address + TEXT_SIZE * (number - 1))
    rec[0x28] = 1
    recall = ctx.scenes.word(0x1C + 2 * (number - 1))
    if recall != NO_OBJECT:
        rec[0x6B] = 1
        ctx.object(recall, rec.handle, name, "Lichtszenenabruf, EIS 1", 0x10, -1000)
        rec[0x28] = 1 - ctx.scenes.bits(1, number - 1, 1)
    node = f"Next from {name} {rec.handle}"
    previous = rec
    for output in range(1, _OUTPUTS + 1):
        previous = ctx.db.continuation(previous, rec.handle, node)
        previous[0x6A] = (
            data.bits(0x31, output - 1, 1)
            if output <= 8
            else data.bits(0x32, output - 9, 1)
        )
        value = data.byte(4 * (output - 1) + 1)
        previous[0x6B] = 1
        if _value_type(ctx.scenes, output):
            previous[0x28] = value
        elif value > 1:
            ctx.default(name, f"Ausgang {output} - Wert", "Ein")
        else:
            previous[0x6B] = value
