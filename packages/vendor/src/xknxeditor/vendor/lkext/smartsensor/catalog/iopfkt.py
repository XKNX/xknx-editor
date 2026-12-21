"""Display line functions: the function element of a line of display level 1 or 2 and the alarm
message of a switching or value line.

A function element and an alarm message are children of their line and parts of it (roles
``function`` and ``alarm``): their rows are shown with the line's, their communication objects
belong to the line (see ``line_objects``)."""

from __future__ import annotations

import struct
from collections.abc import Callable, Sequence
from dataclasses import replace
from decimal import Decimal
from typing import NoReturn

from xknxeditor.vendor.lkext import RecordType
from xknxeditor.vendor.lkext.smartsensor.model import (
    NAME,
    YES_NO,
    Choice,
    Column,
    Element,
    ElementClass,
    Field,
    Kind,
    ModelError,
    ObjectSpec,
    Slot,
    Text,
    boolean,
    param,
    string,
)

__all__ = [
    "ALARMS",
    "CLASSES",
    "DELETE_LEVEL_2",
    "INVERTED_ON",
    "LINE_FUNCTION",
    "LINE_FUNCTIONS",
    "LINE_FUNCTION_HANDLE",
    "LINE_LEVEL",
    "LINE_SELECTABLE",
    "MESSAGES",
    "NOT_A_CHOICE",
    "NOT_INVERTED_ON",
    "WIDTH",
    "create_function",
    "line_objects",
    "refuse",
]

# Characters of a display line.
WIDTH = 22
# Alarm messages of a device.
ALARMS = 12

# Slots of the line a function reads.
LINE_FUNCTION = param(4)
LINE_FUNCTION_HANDLE = param(5)
LINE_SELECTABLE = boolean(4)
LINE_LEVEL = param(12)

LINE_FUNCTIONS = (
    Choice(0, Text("No function", "Keine Funktion")),
    Choice(1, Text("Date", "Datum")),
    Choice(2, Text("Time", "Uhrzeit")),
    Choice(3, Text("Date and time", "Datum + Uhrzeit")),
    Choice(4, Text("Value", "Wert")),
    Choice(5, Text("Switching", "Schalten")),
    Choice(6, Text("Brightness value", "Helligkeitswert")),
    Choice(7, Text("Blind", "Jalousie")),
    Choice(8, Text("ASCII-text", "ASCII-Text")),
    Choice(9, Text("ASCII-text with feedback", "ASCII-Text mit Rückmeldung")),
    Choice(10, Text("Light scene extension", "Lichtszenennebenstelle")),
    Choice(11, Text("Forced action", "Zwangsführung")),
    Choice(12, Text("Menu point", "Menüpunkt")),
    Choice(13, Text("Access control", "Zugangskontrolle")),
)
_FUNCTION_NAMES = {choice.value: choice.text for choice in LINE_FUNCTIONS}
_FUNCTION_RECORDS = {
    1: RecordType.FUNCTION_DATE_TIME,
    2: RecordType.FUNCTION_DATE_TIME,
    3: RecordType.FUNCTION_DATE_TIME,
    4: RecordType.FUNCTION_VALUE,
    5: RecordType.FUNCTION_SWITCH,
    6: RecordType.FUNCTION_BRIGHTNESS,
    7: RecordType.FUNCTION_BLIND,
    8: RecordType.FUNCTION_ASCII,
    9: RecordType.FUNCTION_ASCII,
    10: RecordType.FUNCTION_SCENE,
    11: RecordType.FUNCTION_FORCED_CONTROL,
    12: RecordType.FUNCTION_MENU_ITEM,
    13: RecordType.FUNCTION_ACCESS_CONTROL,
}

INVERTED_ON = Text("Inverted (Object = 0: ON)", "Invertiert (Objekt = 0: EIN)")
NOT_INVERTED_ON = Text(
    "Not inverted (Object = 1: ON)", "Nicht Invertiert (Objekt = 1: EIN)"
)
NOT_A_CHOICE = Text(
    "Choose one of the listed values.", "Bitte einen der aufgeführten Werte wählen."
)
DELETE_LEVEL_2 = Text(
    "Delete level 2 and all substructured lines?",
    "Soll die Display-Ebene 2 und alle untergeordneten Zeilen gelöscht werden?",
)
_NOT_A_NUMBER = Text("Enter a number.", "Bitte eine Zahl eingeben.")
_OUT_OF_VALID_RANGE = Text(
    "Value out of valid range.", "Wert auserhalb des gültigen Wertebereichs."
)
_STEP_OUT_OF_RANGE = Text(
    "Step width out of valid range.",
    "Schrittweite auserhalb des gültigen Wertebereichs.",
)
_VALID_RANGE = Text("Valid value range: {range}", "Gültiger Wertebereich: {range}")
_TOO_BIG = Text("Value is too big.", "Wert ist zu groß.")
_TOO_SMALL = Text("Value is too small.", "Wert ist zu klein.")
_MINIMUM_ABOVE_MAXIMUM = Text(
    "Minimum value is bigger than max. value!",
    "Der Minimalwert überschreitet den Maximalwert !",
)
_NO_ALARM = Text(
    "The selected setting permits no alarm message.\n"
    "The alarm message will be deleted.\n\nContinue?",
    "Die gewählte Einstellung erlaubt keine Alarmmeldung.\n"
    "Die vorhandene Alarmmeldung wird gelöscht.\n\nFortfahren?",
)
MESSAGES = (
    NOT_A_CHOICE,
    DELETE_LEVEL_2,
    _NOT_A_NUMBER,
    _OUT_OF_VALID_RANGE,
    _STEP_OUT_OF_RANGE,
    _VALID_RANGE,
    _TOO_BIG,
    _TOO_SMALL,
    _MINIMUM_ABOVE_MAXIMUM,
    _NO_ALARM,
)

_FUNCTION_PARAMETERS = Text("Function parameters", "Funktionsparameter")
_ALARM_CAPTION = Text("Alarm message", "Alarmmeldung")
_KNOB_LABEL = Text(
    "Function at pressing rotary button", "Funktion bei Drücken des Drehknopfes"
)
_NO_FUNCTION = Choice(0, Text("No function", "Keine Funktion"))
_EDIT = Choice(1, Text("Edit", "Editieren"))
_SELECTION_MENU = Choice(2, Text("Selection menu", "Auswahlmenü"))
_ENABLE = (
    Choice(1, Text("Enabled", "Freigegeben")),
    Choice(0, Text("Disabled", "Gesperrt")),
)
_TELEGRAMS = (
    Choice(1, Text("1 - telegram", "1-Telegramm")),
    Choice(0, Text("0 - telegram", "0-Telegramm")),
)
_VALUE_X = Text(
    "X-position of value (1..{maximum})", "X-Position des Wertes (1..{maximum})"
)(maximum=WIDTH)
_INPUT = (0, 1, 0, 1, 0, 0)
_OUTPUT = (1, 1, 0, 1, 0, 0)

# Slots every function has.
_KNOB = param(4)
_X = param(7)
# The X position a new function gets unless its defaults set another.
_BASE_X = 18


def refuse(element: Element, slot: Slot, old: str, *parts: Text | str) -> NoReturn:
    """Puts the old value of a refused change back and raises the plug-in's message."""
    element.put(slot, old if slot.column in (Column.NAME, Column.STRING) else int(old))
    raise ModelError(*parts)


def create_function(line: Element, function: int) -> int:
    """Creates the function element for line function ``function``; its handle, 0 for none."""
    record_type = _FUNCTION_RECORDS.get(function)
    return 0 if record_type is None else line.create(record_type).handle


def line_objects(line: Element) -> list[ObjectSpec]:
    """The objects of a line: those of its function and of its alarm message."""
    specs: list[ObjectSpec] = []
    for child in line.children():
        objects = _OBJECTS.get(child.record.record_type)
        if objects is not None:
            specs += objects(child)
    return specs


def _line_function(element: Element) -> int:
    line = element.parent
    return 0 if line is None else int(line.get(LINE_FUNCTION))


def _named(function: Element) -> None:
    name = _FUNCTION_NAMES.get(_line_function(function))
    if name is not None:
        function.put(NAME, name.de)


def _knob_possible(function: Element) -> bool:
    line = function.parent
    return line is not None and bool(line.get(LINE_SELECTABLE))


def _knob_is(value: int) -> Callable[[Element], bool]:
    return lambda function: _knob_possible(function) and function.get(_KNOB) == value


def _value_x(visible: Callable[[Element], bool] | None = None) -> Field:
    return Field(
        "value_x",
        _VALUE_X,
        Kind.INTEGER,
        _X,
        caption=_FUNCTION_PARAMETERS,
        minimum=Decimal(1),
        maximum=Decimal(WIDTH),
        step=Decimal(1),
        visible=visible,
    )


def _knob(
    choices: tuple[Choice, ...],
    visible: Callable[[Element], bool] = _knob_possible,
    confirm: Callable[[Element, str], Sequence[Text | str] | None] | None = None,
    changed: Callable[[Element, str], None] | None = None,
) -> Field:
    return Field(
        "knob",
        _KNOB_LABEL,
        Kind.CHOICE,
        _KNOB,
        caption=_FUNCTION_PARAMETERS,
        choices=choices,
        visible=visible,
        confirm=confirm,
        changed=changed,
    )


def _text(
    key: str,
    label: Text,
    slot: Slot,
    visible: Callable[[Element], bool] | None = None,
) -> Field:
    return Field(
        key,
        label,
        Kind.TEXT,
        slot,
        caption=_FUNCTION_PARAMETERS,
        max_length=WIDTH,
        visible=visible,
    )


def _shown_as(english: str, german: str, language: int) -> Text:
    return Text(
        f"Representation text for '{english}' (language {language})",
        f"Abbildungstext für '{german}' (Sprache {language})",
    )


def _put_texts(element: Element, texts: Sequence[tuple[Slot, str]]) -> None:
    for slot, text in texts:
        element.put(slot, text)


def _put_defaults(
    function: Element, knob: int, x: int, texts: Sequence[tuple[Slot, str]] = ()
) -> None:
    _named(function)
    function.put(_KNOB, knob)
    function.put(_X, x)
    _put_texts(function, texts)


def _integer(text: str) -> int:
    try:
        return int(text.strip())
    except ValueError:
        raise ModelError(_NOT_A_NUMBER) from None


def _number(text: str) -> float:
    try:
        return float(text.strip().replace(",", "."))
    except ValueError:
        raise ModelError(_NOT_A_NUMBER) from None


def _float_text(value: float) -> str:
    """A number as the plug-in shows it: up to 15 significant digits, decimal comma."""
    text = f"{value:.15g}"
    if "e" in text:
        mantissa, exponent = text.split("e")
        text = f"{mantissa}E{int(exponent)}"
    return text.replace(".", ",")


def _double(element: Element, number: int) -> float:
    """The floating-point number stored in ParamN (low half) and ParamN+1 (high half)."""
    low, high = (int(element.get(param(n))) & 0xFFFFFFFF for n in (number, number + 1))
    return float(struct.unpack("<d", struct.pack("<II", low, high))[0])


def _put_double(element: Element, number: int, value: float) -> None:
    low, high = struct.unpack("<ii", struct.pack("<d", value))
    element.put(param(number), low)
    element.put(param(number + 1), high)


# Date and time: the kind (date, time or both) follows the line function.
_KIND = param(6)
_DATE_X = param(9)
_TIME_X = param(8)
_DATE_ONLY, _TIME_ONLY, _DATE_AND_TIME = 0, 1, 2


def _date_time_created(function: Element) -> None:
    kind = {1: _DATE_ONLY, 2: _TIME_ONLY, 3: _DATE_AND_TIME}.get(
        _line_function(function), _DATE_ONLY
    )
    _put_defaults(function, 0, _BASE_X)
    function.put(_KIND, kind)
    function.put(_DATE_X, 1)
    function.put(_TIME_X, 1 if kind == _DATE_ONLY else 15)


def _position(key: str, label: Text, slot: Slot, kinds: tuple[int, ...]) -> Field:
    return Field(
        key,
        label,
        Kind.INTEGER,
        slot,
        caption=_FUNCTION_PARAMETERS,
        minimum=Decimal(1),
        maximum=Decimal(WIDTH),
        step=Decimal(1),
        visible=lambda function: function.get(_KIND) in kinds,
    )


_DATE_TIME = ElementClass(
    RecordType.FUNCTION_DATE_TIME,
    _FUNCTION_NAMES[1],
    (
        _position(
            "date_x",
            Text("X-position of date", "X-Position des Datums"),
            _DATE_X,
            (_DATE_ONLY, _DATE_AND_TIME),
        ),
        _position(
            "time_x",
            Text("X-position of time", "X-Position der Uhrzeit"),
            _TIME_X,
            (_TIME_ONLY, _DATE_AND_TIME),
        ),
    ),
    created=_date_time_created,
)

# Brightness value: the minimum, maximum and step of editing it with the knob, as texts.
_MINIMUM = string(3)
_MAXIMUM = string(4)
_STEP = string(5)
_BRIGHTNESS_MAXIMUM = 100
_STEP_LIMITS = (1, 50)


def _brightness_created(function: Element) -> None:
    _put_defaults(
        function,
        _EDIT.value,
        _BASE_X,
        ((_MINIMUM, "0"), (_MAXIMUM, "100"), (_STEP, "1")),
    )


def _check_brightness(slot: Slot) -> Callable[[Element, str], None]:
    def changed(function: Element, old: str) -> None:
        try:
            value = _integer(str(function.get(slot)))
            if slot == _STEP:
                low, high = _STEP_LIMITS
                message = _STEP_OUT_OF_RANGE
            elif slot == _MINIMUM:
                low = 0
                high = min(_integer(str(function.get(_MAXIMUM))), _BRIGHTNESS_MAXIMUM)
                message = _OUT_OF_VALID_RANGE
            else:
                low = max(_integer(str(function.get(_MINIMUM))), 0)
                high = _BRIGHTNESS_MAXIMUM
                message = _OUT_OF_VALID_RANGE
        except ModelError as error:
            refuse(function, slot, old, *error.parts)
        if not low <= value <= high:
            refuse(function, slot, old, message, _VALID_RANGE(range=f"{low}..{high}"))

    return changed


def _brightness_limit(key: str, label: Text, slot: Slot) -> Field:
    return Field(
        key,
        label,
        Kind.TEXT,
        slot,
        caption=_FUNCTION_PARAMETERS,
        visible=_knob_is(_EDIT.value),
        changed=_check_brightness(slot),
    )


_BRIGHTNESS = ElementClass(
    RecordType.FUNCTION_BRIGHTNESS,
    _FUNCTION_NAMES[6],
    (
        _value_x(),
        _knob((_NO_FUNCTION, _EDIT)),
        _brightness_limit("minimum", Text("Minimum value", "Minimalwert"), _MINIMUM),
        _brightness_limit("maximum", Text("Maximum value", "Maximalwert"), _MAXIMUM),
        _brightness_limit("step", Text("Step width", "Schrittweite"), _STEP),
    ),
    created=_brightness_created,
)

# Alarm message of a switching or value line.
_ALARM_TEXT_1 = string(3)
_ALARM_TEXT_2 = string(4)
_ALARM_LIMIT = string(5)
_PRIORITY = param(10)
_ILLUMINATION = param(11)
_SIGNAL = param(12)
_RETURN = param(13)
_RETURN_TIME = param(14)
_ACTIVATION = param(15)
_ACKNOWLEDGE_WITH = param(16)
_COMPARISON = param(7, 1)
_ACKNOWLEDGE_TEXT_1 = string(2, 1)
_ACKNOWLEDGE_TEXT_2 = string(3, 1)
_ACKNOWLEDGE = ObjectSpec(
    0x18, 1, None, Text("Acknowledge, EIS 1", "Quittierung, EIS 1"), _OUTPUT, -10
)


def _alarms(element: Element) -> int:
    return sum(
        record.record_type == RecordType.ALARM_MESSAGE
        for record in element.device.records().values()
    )


def _alarm_of(line: Element | None) -> Element | None:
    if line is None:
        return None
    return next(iter(line.children(RecordType.ALARM_MESSAGE)), None)


def _value_function(alarm: Element) -> Element | None:
    """The value function of the alarm's line; None for a switching line."""
    line = alarm.parent
    if line is None:
        return None
    return next(iter(line.children(RecordType.FUNCTION_VALUE)), None)


def _alarm_created(alarm: Element) -> None:
    alarm.put(_X, _BASE_X)
    _put_texts(
        alarm,
        (
            (_ALARM_TEXT_1, "Alarmmeldung"),
            (_ALARM_TEXT_2, "Alarmmessage"),
            (_ALARM_LIMIT, "0"),
            (_ACKNOWLEDGE_TEXT_1, "Quittieren"),
            (_ACKNOWLEDGE_TEXT_2, "Confirm"),
        ),
    )
    for slot, value in (
        (_PRIORITY, 1),
        (_ILLUMINATION, 1),
        (_SIGNAL, 1),
        (_RETURN, 0),
        (_RETURN_TIME, 0x1F),
        (_ACTIVATION, 1),
        (_ACKNOWLEDGE_WITH, 1),
    ):
        alarm.put(slot, value)
    function = _value_function(alarm)
    if function is not None:
        _fit_limit(function, alarm)


def _check_limit(alarm: Element, old: str) -> None:
    function = _value_function(alarm)
    if function is None:
        return
    try:
        _check_value(function, str(alarm.get(_ALARM_LIMIT)))
    except ModelError as error:
        refuse(alarm, _ALARM_LIMIT, old, *error.parts)
    alarm.put(_ALARM_LIMIT, str(alarm.get(_ALARM_LIMIT)).strip().replace(".", ","))


def _alarm_switching(alarm: Element) -> bool:
    return _value_function(alarm) is None


_ALARM_FIELDS = (
    Field(
        "text_1",
        Text("Message text (Language 1)", "Meldungstext (Sprache 1)"),
        Kind.TEXT,
        _ALARM_TEXT_1,
        max_length=WIDTH,
    ),
    Field(
        "text_2",
        Text("Message text (Language 2)", "Meldungstext (Sprache 2)"),
        Kind.TEXT,
        _ALARM_TEXT_2,
        max_length=WIDTH,
    ),
    Field(
        "priority",
        Text("Polarity (1..12), 1=lowest", "Priorität (1..12); 1=niedrigste"),
        Kind.INTEGER,
        _PRIORITY,
        minimum=Decimal(1),
        maximum=Decimal(ALARMS),
        step=Decimal(1),
    ),
    Field(
        "illumination",
        Text(
            "LCD-illumination at alarm arrival",
            "LCD-Beleuchtung bei Eintreffen eines Alarms",
        ),
        Kind.CHOICE,
        _ILLUMINATION,
        choices=(
            Choice(0, Text("Off", "Aus")),
            Choice(1, Text("On", "Ein")),
            Choice(2, Text("Flashing", "Blinken")),
        ),
    ),
    Field(
        "signal",
        Text("Acoustic signal", "Akustisches Signal"),
        Kind.CHOICE,
        _SIGNAL,
        choices=(
            Choice(0, Text("No", "Nein")),
            *(Choice(n, Text(f"Signal {n}", f"Signal {n}")) for n in (1, 2, 3)),
        ),
    ),
    Field(
        "return",
        Text("Alarm return after acknowledge", "Alarmwiedervorlage nach Quittierung"),
        Kind.CHOICE,
        _RETURN,
        choices=YES_NO,
    ),
    Field(
        "return_time",
        Text("Time to return", "Zeit bis zur Wiedervorlage"),
        Kind.CHOICE,
        _RETURN_TIME,
        choices=tuple(
            Choice(value, Text(f"{minutes} min", f"{minutes} min"))
            for value, minutes in (
                (0x1B, 1),
                (0x1E, 5),
                (0x1F, 10),
                (0x21, 30),
                (0x23, 60),
                (0x24, 90),
            )
        ),
        visible=lambda alarm: bool(alarm.get(_RETURN)),
    ),
    Field(
        "activation",
        Text(
            "Object value for alarm activation", "Objektwert zur Aktivierung des Alarms"
        ),
        Kind.CHOICE,
        _ACTIVATION,
        choices=_TELEGRAMS,
        visible=_alarm_switching,
    ),
    Field(
        "limit",
        Text(
            "Limit value for alarm activation", "Grenzwert zur Aktivierung des Alarms"
        ),
        Kind.TEXT,
        _ALARM_LIMIT,
        visible=lambda alarm: not _alarm_switching(alarm),
        changed=_check_limit,
    ),
    Field(
        "comparison",
        Text("Alarm active, if object value", "Alarm aktiv, wenn Objektwert"),
        Kind.CHOICE,
        _COMPARISON,
        choices=(Choice(0, Text(">=", ">=")), Choice(1, Text("<", "<"))),
        visible=lambda alarm: not _alarm_switching(alarm),
    ),
    Field(
        "acknowledge",
        Text("Acknowledge of alarm via", "Quittieren des Alarms mit"),
        Kind.CHOICE,
        _ACKNOWLEDGE_WITH,
        choices=_TELEGRAMS,
    ),
)

_ALARM = ElementClass(
    RecordType.ALARM_MESSAGE,
    Text("AlarmMeldung-Schalten", "AlarmMeldung-Schalten"),
    _ALARM_FIELDS,
    chain=1,
    created=_alarm_created,
)


def _alarm_field(
    enabled: Slot, handle: Slot, visible: Callable[[Element], bool] | None = None
) -> Field:
    def editable(function: Element) -> bool:
        return bool(function.get(enabled)) or _alarms(function) < ALARMS

    def changed(function: Element, old: str) -> None:
        line = function.parent
        if line is None:
            return
        if function.get(enabled):
            function.put(handle, line.create(RecordType.ALARM_MESSAGE).handle)
        else:
            _delete_alarm(function, enabled, handle)

    return Field(
        "alarm",
        Text("Alarm function", "Alarmfunktion"),
        Kind.CHOICE,
        enabled,
        caption=_ALARM_CAPTION,
        choices=_ENABLE,
        visible=visible,
        editable=editable,
        changed=changed,
    )


def _delete_alarm(function: Element, enabled: Slot, handle: Slot) -> None:
    alarm = _alarm_of(function.parent)
    if alarm is not None:
        alarm.delete()
    function.put(enabled, 0)
    function.put(handle, 0)


# Switching: the texts of the two values and the alarm message.
_SWITCH_ALARM = param(10)
_SWITCH_ALARM_HANDLE = param(11)


def _switch_created(function: Element) -> None:
    _put_defaults(
        function,
        _SELECTION_MENU.value,
        _BASE_X,
        (
            (string(4), "Aus"),
            (string(4, 1), "Off"),
            (string(3), "Ein"),
            (string(3, 1), "On"),
        ),
    )


_SWITCH = ElementClass(
    RecordType.FUNCTION_SWITCH,
    _FUNCTION_NAMES[5],
    (
        _text("off_1", _shown_as("0", "0", 1), string(4)),
        _text("off_2", _shown_as("0", "0", 2), string(4, 1)),
        _text("on_1", _shown_as("1", "1", 1), string(3)),
        _text("on_2", _shown_as("1", "1", 2), string(3, 1)),
        _value_x(),
        _knob((_NO_FUNCTION, _SELECTION_MENU)),
        _alarm_field(_SWITCH_ALARM, _SWITCH_ALARM_HANDLE),
    ),
    chain=1,
    created=_switch_created,
)

# Value: EIS type, display format of EIS 6, digits and the range of editing with the knob.
_OFFSET = 8
_GAIN = 10
_STEP_WIDTH = 17
_FORMAT = param(12)
_EIS = param(13)
_BEFORE = param(14)
_AFTER = param(15)
_BIT = param(16)
_VALUE_MINIMUM = string(1, 1)
_VALUE_MAXIMUM = string(2, 1)
_VALUE_ALARM = param(2, 1)
_VALUE_ALARM_HANDLE = param(3, 1)
_EIS_5, _EIS_6, _EIS_9 = 2, 3, 4
_BITS = 4
# Raw value range and digits before and after the decimal point per EIS type.
_RANGES: dict[int, tuple[float, float]] = {
    _EIS_5: (-671088.64, 670760.96),
    _EIS_6: (0, 255),
    _EIS_9: (-214748364.8, 214748364.7),
    6: (-32768, 32767),
    7: (0, 65535),
    9: (-2147483648, 2147483647),
    10: (0, 4294967295),
    13: (-128, 127),
    14: (0, 255),
}
_DIGITS = {
    _EIS_5: (3, 1),
    _EIS_6: (3, 0),
    _EIS_9: (3, 1),
    6: (5, 0),
    7: (5, 0),
    9: (10, 0),
    10: (9, 0),
    13: (3, 0),
    14: (3, 0),
}
_EIS_TYPES = tuple(
    Choice(value, Text(text, text))
    for value, text in (
        (_EIS_5, "EIS 5 (Value)"),
        (_EIS_6, "EIS 6 (Scaling)"),
        (_EIS_9, "EIS 9 (Float value)"),
        (6, "EIS 10 (2 Byte counter signed)"),
        (7, "EIS 10 (2 Byte counter unsigned)"),
        (9, "EIS 11 (4 Byte counter signed)"),
        (10, "EIS 11 (4 Byte counter unsigned)"),
        (13, "EIS 14 (1 Byte counter signed)"),
        (14, "EIS 14 (1 Byte counter unsigned)"),
    )
)
_FORMAT_GAINS = {0: 1.0, 1: 100 / 255, 2: 360 / 255, _BITS: 1.0}
# Ident, object type and function text of the value object per EIS type.
_VALUE_OBJECTS = {
    _EIS_5: (0x3F, 9, "EIS 5"),
    _EIS_6: (0x40, 8, "EIS 6"),
    _EIS_9: (0x41, 11, "EIS 9"),
    6: (0x42, 9, "EIS 10"),
    7: (0x43, 9, "EIS 10"),
    9: (0x44, 11, "EIS 11"),
    10: (0x45, 11, "EIS 11"),
    13: (0x46, 8, "EIS 14"),
    14: (0x47, 8, "EIS 14"),
}


def _eis(function: Element) -> int:
    return int(function.get(_EIS))


def _bits(function: Element) -> bool:
    return _eis(function) == _EIS_6 and function.get(_FORMAT) == _BITS


def _shown_range(function: Element) -> tuple[float, float]:
    low, high = _RANGES[_eis(function)]
    gain, offset = _double(function, _GAIN), _double(function, _OFFSET)
    return low * gain + offset, high * gain + offset


def _check_value(function: Element, text: str) -> float:
    """The number of a text the value function can show, as its range limits it."""
    value = _number(text)
    low, high = _RANGES[_eis(function)]
    gain = _double(function, _GAIN)
    raw = (value - _double(function, _OFFSET)) / gain if gain else value
    shown = "..".join(map(_float_text, _shown_range(function)))
    if raw > high:
        raise ModelError(_TOO_BIG, _VALID_RANGE(range=shown))
    if raw < low:
        raise ModelError(_TOO_SMALL, _VALID_RANGE(range=shown))
    return value


def _fitted(function: Element, text: str) -> str:
    """The text, or the range limit it violates."""
    try:
        _check_value(function, text)
    except ModelError as error:
        low, high = _shown_range(function)
        return _float_text(high if error.parts[0] == _TOO_BIG else low)
    return text


def _reset_range(function: Element) -> None:
    low, high = _shown_range(function)
    function.put(_VALUE_MINIMUM, _float_text(low))
    function.put(_VALUE_MAXIMUM, _float_text(high))


def _fit_x(function: Element) -> None:
    """Moves the value left until its digits fit into the line."""
    after = int(function.get(_AFTER))
    width = int(function.get(_BEFORE)) + after + (1 if after else 0)
    x = int(function.get(_X))
    while x > 0 and width + x > WIDTH:
        x -= 1
    function.put(_X, x)


def _fit_limit(function: Element, alarm: Element) -> None:
    alarm.put(_ALARM_LIMIT, _fitted(function, str(alarm.get(_ALARM_LIMIT))))


def _update_alarm(function: Element) -> None:
    alarm = _alarm_of(function.parent)
    if alarm is None:
        return
    if _bits(function):
        _delete_alarm(function, _VALUE_ALARM, _VALUE_ALARM_HANDLE)
    else:
        _fit_limit(function, alarm)


def _apply_format(function: Element) -> None:
    form = int(function.get(_FORMAT))
    _put_double(function, _OFFSET, 0.0)
    _put_double(function, _GAIN, _FORMAT_GAINS.get(form, 1.0))
    if form == _BITS:
        function.put(_KNOB, 0)
    else:
        function.put(_BEFORE, 3)
        function.put(_AFTER, 0)
        _put_double(function, _STEP_WIDTH, 1.0)
    for slot in (_VALUE_MAXIMUM, _VALUE_MINIMUM):
        function.put(slot, _fitted(function, str(function.get(slot))))
    _fit_x(function)


def _value_type_changed(function: Element, old: str) -> None:
    before, after = _DIGITS[_eis(function)]
    function.put(_BEFORE, before)
    function.put(_AFTER, after)
    _put_double(function, _OFFSET, 0.0)
    _put_double(function, _GAIN, 1.0)
    _put_double(function, _STEP_WIDTH, 1.0)
    if _eis(function) == _EIS_6:
        function.put(_FORMAT, 1)
        _apply_format(function)
    _fit_x(function)
    _reset_range(function)
    _update_alarm(function)


def _confirm_format(function: Element, value: str) -> Sequence[Text | str] | None:
    alarm = _alarm_of(function.parent)
    return (_NO_ALARM,) if alarm is not None and int(value) == _BITS else None


def _format_changed(function: Element, old: str) -> None:
    _update_alarm(function)
    _apply_format(function)


def _check_range(slot: Slot) -> Callable[[Element, str], None]:
    def changed(function: Element, old: str) -> None:
        text = str(function.get(slot)).strip().replace(".", ",")
        try:
            value = _check_value(function, text)
            if slot == _VALUE_MINIMUM:
                other = _number(str(function.get(_VALUE_MAXIMUM)))
                wrong = value > other
            else:
                other = _number(str(function.get(_VALUE_MINIMUM)))
                wrong = value < other
        except ModelError as error:
            refuse(function, slot, old, *error.parts)
        if wrong:
            refuse(function, slot, old, _MINIMUM_ABOVE_MAXIMUM)
        function.put(slot, text)

    return changed


def _value_created(function: Element) -> None:
    _put_defaults(
        function,
        0,
        17,
        (
            (string(3), "Aus"),
            (string(4), "Ein"),
            (string(3, 1), "Off"),
            (string(4, 1), "On"),
        ),
    )
    function.put(_EIS, _EIS_5)
    function.put(_BEFORE, 3)
    function.put(_AFTER, 2)
    function.put(_FORMAT, 1)
    _put_double(function, _STEP_WIDTH, 1.0)
    _put_double(function, _OFFSET, 0.0)
    _put_double(function, _GAIN, 1.0)
    _reset_range(function)


def _value_objects(function: Element) -> list[ObjectSpec]:
    ident, object_type, eis = _VALUE_OBJECTS[_eis(function)]
    text = Text(f"{eis} object", f"{eis} Objekt")
    return [ObjectSpec(ident, object_type, None, text, _OUTPUT, -10)]


def _has_eis(*types: int) -> Callable[[Element], bool]:
    return lambda function: _eis(function) in types


def _not_bits(function: Element) -> bool:
    return not _bits(function)


_VALUE = ElementClass(
    RecordType.FUNCTION_VALUE,
    _FUNCTION_NAMES[4],
    (
        Field(
            "value_type",
            Text("Type of value", "Werttyp"),
            Kind.CHOICE,
            _EIS,
            caption=_FUNCTION_PARAMETERS,
            choices=_EIS_TYPES,
            changed=_value_type_changed,
        ),
        Field(
            "display_format",
            Text("Display formate", "Anzeigeformat"),
            Kind.CHOICE,
            _FORMAT,
            caption=_FUNCTION_PARAMETERS,
            choices=(
                Choice(1, Text("0..100%", "0..100%")),
                Choice(0, Text("0..255", "0..255")),
                Choice(2, Text("0..360°", "0..360°")),
                Choice(_BITS, Text("Bit orientated", "Bitorientiert")),
            ),
            visible=_has_eis(_EIS_6),
            confirm=_confirm_format,
            changed=_format_changed,
        ),
        Field(
            "bit",
            Text("Evaluated bit", "Auszuwertendes Bit"),
            Kind.INTEGER,
            _BIT,
            caption=_FUNCTION_PARAMETERS,
            minimum=Decimal(0),
            maximum=Decimal(7),
            step=Decimal(1),
            visible=_bits,
        ),
        _text("off_1", _shown_as("0", "0", 1), string(3), _bits),
        _text("off_2", _shown_as("0", "0", 2), string(3, 1), _bits),
        _text("on_1", _shown_as("1", "1", 1), string(4), _bits),
        _text("on_2", _shown_as("1", "1", 2), string(4, 1), _bits),
        Field(
            "digits_before",
            Text("Digits before decimal point (1..8)", "Vorkommastellen (1..8)"),
            Kind.INTEGER,
            _BEFORE,
            caption=_FUNCTION_PARAMETERS,
            minimum=Decimal(1),
            maximum=Decimal(8),
            step=Decimal(1),
            visible=_has_eis(_EIS_5, _EIS_9),
        ),
        Field(
            "digits_after",
            Text(
                "Number of digits after decimal point (0..2)", "Nachkommastellen (0..2)"
            ),
            Kind.INTEGER,
            _AFTER,
            caption=_FUNCTION_PARAMETERS,
            minimum=Decimal(0),
            maximum=Decimal(2),
            step=Decimal(1),
            visible=_has_eis(_EIS_5, _EIS_9),
        ),
        _value_x(),
        _knob(
            (_NO_FUNCTION, _EDIT),
            visible=lambda function: _knob_possible(function) and _not_bits(function),
        ),
        Field(
            "minimum",
            Text("Minimum value", "Minimalwert"),
            Kind.TEXT,
            _VALUE_MINIMUM,
            caption=_FUNCTION_PARAMETERS,
            visible=lambda function: _not_bits(function) and _knob_is(1)(function),
            changed=_check_range(_VALUE_MINIMUM),
        ),
        Field(
            "maximum",
            Text("Maximum value", "Maximalwert"),
            Kind.TEXT,
            _VALUE_MAXIMUM,
            caption=_FUNCTION_PARAMETERS,
            visible=lambda function: _not_bits(function) and _knob_is(1)(function),
            changed=_check_range(_VALUE_MAXIMUM),
        ),
        _alarm_field(_VALUE_ALARM, _VALUE_ALARM_HANDLE, _not_bits),
    ),
    chain=1,
    created=_value_created,
)

# Forced action: twelve texts in the record and two continuation records.
_FORCED_TEXTS = (
    ("forced_on", "Forced positioned ON", "Zwangsgeführt EIN", "Zw. EIN", "Force ON"),
    (
        "forced_off",
        "Forced positioned OFF",
        "Zwangsgeführt AUS",
        "Zw. AUS",
        "Force OFF",
    ),
    ("on", "not forced ON", "Nicht zwangsgeführt EIN", "EIN", "ON"),
    ("off", "not forced OFF", "Nicht zwangsgeführt AUS", "AUS", "OFF"),
    ("toggle", "not forced TOGGLE", "Nicht zwangsgeführt UM", "UM", "TOGGLE"),
    ("forced_end", "Forced position OFF", "Zwangsführung aus", "Zw. aus", "Force off"),
)
# Slots of the texts in language 1 and 2, in the order of the texts above.
_FORCED_SLOTS = (
    (string(2), string(3)),
    (string(4), string(5)),
    (string(1, 1), string(2, 1)),
    (string(3, 1), string(4, 1)),
    (string(1, 2), string(2, 2)),
    (string(3, 2), string(4, 2)),
)


def _forced_created(function: Element) -> None:
    texts = [
        (slot, text)
        for (_, _, _, *defaults), slots in zip(
            _FORCED_TEXTS, _FORCED_SLOTS, strict=True
        )
        for slot, text in zip(slots, defaults, strict=True)
    ]
    _put_defaults(function, _SELECTION_MENU.value, 3, texts)


_FORCED = ElementClass(
    RecordType.FUNCTION_FORCED_CONTROL,
    _FUNCTION_NAMES[11],
    (
        *(
            _text(f"{key}_{language}", _shown_as(english, german, language), slot)
            for (key, english, german, *_), slots in zip(
                _FORCED_TEXTS, _FORCED_SLOTS, strict=True
            )
            for language, slot in enumerate(slots, 1)
        ),
        _value_x(),
        _knob((_NO_FUNCTION, _SELECTION_MENU)),
    ),
    chain=2,
    created=_forced_created,
)

# Blind: the texts of up, down and stop.
_BLIND_SELECTION = param(10)
_BLIND_TEXTS = (
    ("up", "up", "Auf", string(3), "Auf", "Up"),
    ("down", "down", "Ab", string(4), "Ab", "Down"),
    ("stop", "Stop", "Stop", string(5), "Stop", "Stop"),
)


def _second(slot: Slot) -> Slot:
    """The slot of the text in language 2, in the continuation record."""
    return string(slot.number, 1)


def _blind_created(function: Element) -> None:
    texts = [
        pair
        for *_, slot, first, second in _BLIND_TEXTS
        for pair in ((slot, first), (_second(slot), second))
    ]
    _put_defaults(function, _SELECTION_MENU.value, _BASE_X, texts)
    function.put(_BLIND_SELECTION, 0)


_BLIND = ElementClass(
    RecordType.FUNCTION_BLIND,
    _FUNCTION_NAMES[7],
    (
        *(
            field
            for key, english, german, slot, *_ in _BLIND_TEXTS
            for field in (
                _text(f"{key}_1", _shown_as(english, german, 1), slot),
                _text(f"{key}_2", _shown_as(english, german, 2), _second(slot)),
            )
        ),
        _value_x(),
        _knob((_NO_FUNCTION, _SELECTION_MENU)),
        Field(
            "selection",
            Text("Selection of functions", "Auswahlfunktionen"),
            Kind.CHOICE,
            _BLIND_SELECTION,
            caption=_FUNCTION_PARAMETERS,
            choices=(Choice(0, Text("Up / Stop / Down", "Auf / Stop / Ab")),),
            visible=_knob_is(_SELECTION_MENU.value),
        ),
    ),
    chain=1,
    created=_blind_created,
)

# ASCII text: with feedback when the line function is "ASCII-text with feedback".
_FEEDBACK = param(8)
_LENGTH = param(9)
_FEEDBACK_POLARITY = param(10)
_ASCII_WITH_FEEDBACK = 9


def _ascii_created(function: Element) -> None:
    _put_defaults(function, 0, 1)
    function.put(_FEEDBACK, int(_line_function(function) == _ASCII_WITH_FEEDBACK))
    function.put(_LENGTH, 14)
    function.put(_FEEDBACK_POLARITY, 0)


def _ascii_objects(function: Element) -> list[ObjectSpec]:
    specs = [
        ObjectSpec(0x0F, 15, None, Text("Text, EIS 15", "Text, EIS 15"), _INPUT, -10)
    ]
    if function.get(_FEEDBACK):
        feedback = Text("Feedback, EIS 1", "Rückmeldung, EIS 1")
        specs.append(ObjectSpec(0x27, 1, None, feedback, _OUTPUT, -9))
    return specs


_ASCII = ElementClass(
    RecordType.FUNCTION_ASCII,
    _FUNCTION_NAMES[8],
    (
        Field(
            "length",
            Text("Length of ASCII-text (1..14)", "Länge des ASCII-Textes (1..14)"),
            Kind.INTEGER,
            _LENGTH,
            caption=_FUNCTION_PARAMETERS,
            minimum=Decimal(1),
            maximum=Decimal(14),
            step=Decimal(1),
        ),
        Field(
            "polarity",
            Text("Polarity feedback object", "Polarität Rückmelde-Objekt"),
            Kind.CHOICE,
            _FEEDBACK_POLARITY,
            caption=_FUNCTION_PARAMETERS,
            choices=(Choice(0, NOT_INVERTED_ON), Choice(1, INVERTED_ON)),
            visible=lambda function: bool(function.get(_FEEDBACK)),
        ),
        _value_x(),
    ),
    chain=1,
    created=_ascii_created,
)

# Light scene extension: scene number and the texts of recall and store.
_SCENE_NUMBER = param(9)
_SCENE_SELECTION = param(10)


def _scene_created(function: Element) -> None:
    _put_defaults(
        function,
        _SELECTION_MENU.value,
        13,
        (
            (string(4), "Abrufen"),
            (string(4, 1), "Call"),
            (string(5), "Speichern"),
            (string(5, 1), "Store"),
        ),
    )
    function.put(_SCENE_NUMBER, 1)
    function.put(_SCENE_SELECTION, 0)


_SCENE = ElementClass(
    RecordType.FUNCTION_SCENE,
    _FUNCTION_NAMES[10],
    (
        _text("recall_1", _shown_as("Recall", "Abrufen", 1), string(4)),
        _text("recall_2", _shown_as("Recall", "Abrufen", 2), string(4, 1)),
        _text("store_1", _shown_as("Save", "Speichern", 1), string(5)),
        _text("store_2", _shown_as("Save", "Speichern", 2), string(5, 1)),
        Field(
            "scene",
            Text("Light scene number (1..64)", "Lichtszenennummer (1..64)"),
            Kind.INTEGER,
            _SCENE_NUMBER,
            caption=_FUNCTION_PARAMETERS,
            minimum=Decimal(1),
            maximum=Decimal(64),
            step=Decimal(1),
        ),
        _value_x(),
        _knob((_NO_FUNCTION, _SELECTION_MENU)),
        Field(
            "selection",
            Text("Selection of functions", "Auswahlfunktionen"),
            Kind.CHOICE,
            _SCENE_SELECTION,
            caption=_FUNCTION_PARAMETERS,
            choices=(
                Choice(0, Text("Calling", "Abrufen")),
                Choice(1, Text("Call / Save", "Abrufen / Speichern")),
            ),
            visible=_knob_is(_SELECTION_MENU.value),
        ),
    ),
    chain=1,
    created=_scene_created,
)

# Access control: code number or one bit of the status byte with its texts.
_SHOWN = param(9)
_STATUS_BIT = param(10)
_CODE_NUMBER, _STATUS_BYTE = 0, 1
_STATUS_SLOTS = (string(4), string(5), string(4, 1), string(5, 1))
# Texts of a status bit: '0' and '1' in language 1, then in language 2.
_STATUS_TEXTS = {
    4: ("Normal", "Verschlüsselt", "Normal", "Encoded"),
    5: ("L->R", "R->L", "L->R", "R->L"),
    6: ("Nicht akzeptiert", "Akzeptiert", "Not accepted", "Accepted"),
    7: ("Ok", "Fehler", "Ok", "Error"),
}


def _status_texts(function: Element) -> None:
    """Puts the texts of the shown bit and moves them left until the longest one fits."""
    texts = _STATUS_TEXTS.get(int(function.get(_STATUS_BIT)), ("",) * 4)
    longest = max(map(len, texts))
    old = x = int(function.get(_X))
    while x > 0 and longest + x > WIDTH:
        x -= 1
    if not x:
        x, texts = old, ("",) * 4
    function.put(_X, x)
    _put_texts(function, list(zip(_STATUS_SLOTS, texts, strict=True)))


def _shown_changed(function: Element, old: str) -> None:
    function.put(_X, 1)
    if function.get(_SHOWN) == _STATUS_BYTE:
        _status_texts(function)


def _access_created(function: Element) -> None:
    _put_defaults(function, 0, _BASE_X)
    function.put(_SHOWN, _CODE_NUMBER)
    function.put(_STATUS_BIT, 6)
    _status_texts(function)


def _status_byte(function: Element) -> bool:
    return function.get(_SHOWN) == _STATUS_BYTE


_ACCESS = ElementClass(
    RecordType.FUNCTION_ACCESS_CONTROL,
    _FUNCTION_NAMES[13],
    (
        Field(
            "shown",
            Text("Display mode", "Anzeige"),
            Kind.CHOICE,
            _SHOWN,
            caption=_FUNCTION_PARAMETERS,
            choices=(
                Choice(_CODE_NUMBER, Text("Code number", "Codenummer")),
                Choice(_STATUS_BYTE, Text("Status byte", "Status-Byte")),
            ),
            changed=_shown_changed,
        ),
        Field(
            "bit",
            Text("Displaying bit of status byte", "Anzuzeigendes Bit des Status-Byte"),
            Kind.CHOICE,
            _STATUS_BIT,
            caption=_FUNCTION_PARAMETERS,
            choices=(
                Choice(4, Text("Code info", "Verschlüsselungsinfo")),
                Choice(5, Text("Reading direction", "Leserichtung")),
                Choice(6, Text("Authorization", "Berechtigung")),
                Choice(7, Text("Error status", "Fehlerstatus")),
            ),
            visible=_status_byte,
            changed=lambda function, old: _status_texts(function),
        ),
        _text("off_1", _shown_as("0", "0", 1), string(4), _status_byte),
        _text("off_2", _shown_as("0", "0", 2), string(4, 1), _status_byte),
        _text("on_1", _shown_as("1", "1", 1), string(5), _status_byte),
        _text("on_2", _shown_as("1", "1", 2), string(5, 1), _status_byte),
        _value_x(),
    ),
    chain=1,
    created=_access_created,
)

# Menu point: a jump to another page; "jump to lower level" has a display level 2 below the line.
_TITLE = boolean(4)
_LOWER_LEVEL, _ALARM_PAGE, _SCENE_PAGE = 3, 4, 5


def _in_level_1(function: Element) -> bool:
    line = function.parent
    return line is not None and not line.get(LINE_LEVEL)


def _level_2(function: Element) -> list[Element]:
    line = function.parent
    return [] if line is None else line.children(RecordType.DISPLAY_LEVEL_2)


def _menu_created(function: Element) -> None:
    knob = _LOWER_LEVEL if _in_level_1(function) else 0
    _put_defaults(function, knob, 3)
    function.put(_TITLE, 1)
    line = function.parent
    if knob == _LOWER_LEVEL and line is not None:
        line.create(RecordType.DISPLAY_LEVEL_2)


def _confirm_jump(function: Element, value: str) -> Sequence[Text | str] | None:
    return (DELETE_LEVEL_2,) if _level_2(function) else None


def _jump_changed(function: Element, old: str) -> None:
    line = function.parent
    knob = int(function.get(_KNOB))
    if knob == _LOWER_LEVEL and not _in_level_1(function):
        refuse(function, _KNOB, old, NOT_A_CHOICE)
    for level in _level_2(function):
        level.delete()
    if knob == _LOWER_LEVEL and line is not None:
        line.create(RecordType.DISPLAY_LEVEL_2)


def _with_title(function: Element) -> bool:
    return _knob_possible(function) and function.get(_KNOB) in (
        _LOWER_LEVEL,
        _SCENE_PAGE,
    )


_MENU = ElementClass(
    RecordType.FUNCTION_MENU_ITEM,
    _FUNCTION_NAMES[12],
    (
        _knob(
            (
                _NO_FUNCTION,
                Choice(
                    _LOWER_LEVEL, Text("Jump to lower level", "Sprung in Unterebene")
                ),
                Choice(
                    _ALARM_PAGE, Text("Jump to alarm page", "Sprung zur Alarmseite")
                ),
                Choice(
                    _SCENE_PAGE,
                    Text("Jump to lightscene page", "Sprung zur Lichtszenenseite"),
                ),
                Choice(6, Text("Jump 'back'", "Sprung 'Zurück'")),
            ),
            confirm=_confirm_jump,
            changed=_jump_changed,
        ),
        Field(
            "title",
            Text("Line text as title", "Zeilentext als Überschrift"),
            Kind.CHOICE,
            _TITLE,
            caption=_FUNCTION_PARAMETERS,
            choices=YES_NO,
            visible=_with_title,
        ),
        Field(
            "title_x",
            Text(
                "X-position of title (1..{maximum})",
                "X-Position der Überschrift (1..{maximum})",
            )(maximum=WIDTH),
            Kind.INTEGER,
            _X,
            caption=_FUNCTION_PARAMETERS,
            minimum=Decimal(1),
            maximum=Decimal(WIDTH),
            step=Decimal(1),
            visible=lambda function: (
                _with_title(function) and bool(function.get(_TITLE))
            ),
        ),
    ),
    created=_menu_created,
)


def _one(spec: ObjectSpec) -> Callable[[Element], list[ObjectSpec]]:
    return lambda element: [spec]


_OBJECTS: dict[int, Callable[[Element], list[ObjectSpec]]] = {
    RecordType.FUNCTION_SWITCH: _one(
        ObjectSpec(
            3, 1, None, Text("Switching, EIS 1", "Schalten, EIS 1"), _OUTPUT, -10
        )
    ),
    RecordType.FUNCTION_VALUE: _value_objects,
    RecordType.FUNCTION_BRIGHTNESS: _one(
        ObjectSpec(
            9,
            8,
            None,
            Text("Brightness value, EIS 6", "Helligkeitswert, EIS 6"),
            _OUTPUT,
            -10,
        )
    ),
    RecordType.FUNCTION_BLIND: lambda function: [
        ObjectSpec(0x0C, 1, None, Text("Move, EIS 7", "Move, EIS 7"), _OUTPUT, -1500),
        ObjectSpec(0x0B, 1, None, Text("Step, EIS 7", "Step, EIS 7"), _OUTPUT, -1000),
    ],
    RecordType.FUNCTION_FORCED_CONTROL: lambda function: [
        ObjectSpec(
            3, 1, None, Text("Switching, EIS 8", "Schalten, EIS 8"), _OUTPUT, -10
        ),
        ObjectSpec(
            0x12,
            2,
            None,
            Text("Forced action, EIS 8", "Zwangsführung, EIS 8"),
            _OUTPUT,
            -10,
        ),
    ],
    RecordType.FUNCTION_ASCII: _ascii_objects,
    RecordType.FUNCTION_SCENE: _one(
        ObjectSpec(
            0x10,
            8,
            None,
            Text("Light scene extension, EIS 6", "Lichtszenennebenestelle, EIS 6"),
            _OUTPUT,
            -10,
        )
    ),
    RecordType.FUNCTION_ACCESS_CONTROL: _one(
        ObjectSpec(
            0x28,
            11,
            None,
            Text("Access control, EIS 12", "Zugangskontrolle, EIS 12"),
            _INPUT,
            -10,
        )
    ),
    RecordType.ALARM_MESSAGE: _one(_ACKNOWLEDGE),
}

CLASSES = (
    *(
        replace(cls, role="function")
        for cls in (
            _DATE_TIME,
            _BRIGHTNESS,
            _SWITCH,
            _VALUE,
            _FORCED,
            _BLIND,
            _ASCII,
            _SCENE,
            _ACCESS,
            _MENU,
        )
    ),
    replace(_ALARM, role="alarm"),
)
