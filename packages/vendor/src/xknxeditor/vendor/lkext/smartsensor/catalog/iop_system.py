"""The system part of the room control unit: the system (the device), the room control unit,
the heating timer, the room temperature measurement, the call system with its messages, the
folders, the internal group addresses and the memory records (registers, timers, variables)."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from itertools import count

from xknxeditor.vendor.lkext import RecordType
from xknxeditor.vendor.lkext.smartsensor.catalog import ts
from xknxeditor.vendor.lkext.smartsensor.model import (
    ON_OFF,
    YES_NO,
    Choice,
    Element,
    ElementClass,
    Field,
    Kind,
    ObjectSpec,
    Slot,
    Text,
    boolean,
    param,
    string,
)

__all__ = ["CLASSES", "MESSAGES", "MESSAGE_COUNT"]

MESSAGES: tuple[Text, ...] = ()
MESSAGE_COUNT = 5
_POSITION = param(1)

_ENABLE = (
    Choice(1, Text("Enabled", "Freigegeben")),
    Choice(0, Text("Disabled", "Gesperrt")),
)
_GENERAL = Text("General", "Allgemein")


def _choices(*texts: tuple[str, str]) -> tuple[Choice, ...]:
    """Options stored as 0, 1, 2, ... in this order."""
    return tuple(
        Choice(value, Text(english, german))
        for value, (english, german) in enumerate(texts)
    )


def _is(slot: Slot, *values: int) -> Callable[[Element], bool]:
    return lambda element: element.get(slot) in values


# System: the alarm when the user module is pulled off.
_ALARM = boolean(3)
_DATA_FORMAT = boolean(4)
_SWITCHING_VALUE = boolean(5)
_VALUE = param(7)
_RESET = boolean(6)
_ALARM_IDENT = 0x1E
_ALARM_NAME = Text("Alarm message", "Alarmmeldung")


def _alarm_on(system: Element) -> bool:
    return bool(system.get(_ALARM))


def _reset_changed(system: Element, old: str) -> None:
    """Value 0 stands for the reset, so a reset value starts at 255."""
    if system.get(_RESET) and not system.get(_VALUE):
        system.put(_VALUE, 255)


def _system_created(system: Element) -> None:
    system.put(_POSITION, 1)
    system.put(param(5), -1)
    system.put(_SWITCHING_VALUE, 1)
    system.put(_VALUE, 255)


def _system_objects(system: Element) -> list[ObjectSpec]:
    if not _alarm_on(system):
        return []
    if system.get(_DATA_FORMAT):
        object_type, function = 8, Text("Value, EIS 6", "Wert, EIS 6")
    else:
        object_type, function = 1, Text("Switching, EIS 1", "Schalten, EIS 1")
    return [
        ObjectSpec(
            _ALARM_IDENT, object_type, _ALARM_NAME, function, (1, 1, 0, 1, 0, 0), -1000
        )
    ]


def _system_value(key: str, english: str, german: str, reset: int) -> Field:
    """The value row: with the reset, 0 stands for the reset and the range starts at 1."""
    return Field(
        key,
        Text(english, german),
        Kind.INTEGER,
        _VALUE,
        minimum=Decimal(reset),
        maximum=Decimal(255),
        step=Decimal(1),
        visible=lambda system: (
            _alarm_on(system)
            and bool(system.get(_DATA_FORMAT))
            and system.get(_RESET) == reset
        ),
    )


_SYSTEM_FIELDS = (
    Field(
        "alarm",
        Text(
            "Alarm function after pulling off the user module",
            "Alarmfunktion nach Abziehen des Anwendermoduls",
        ),
        Kind.CHOICE,
        _ALARM,
        choices=_ENABLE,
    ),
    Field(
        "data_format",
        Text("Data formate", "Datenformat"),
        Kind.CHOICE,
        _DATA_FORMAT,
        choices=_choices(
            ("Switching telegram, 1 bit", "Schalttelegramm, 1 Bit"),
            ("Value telegram, 1 byte, EIS 6", "Wertetelegramm, 1 Byte, EIS 6"),
        ),
        visible=_alarm_on,
    ),
    Field(
        "switching_value",
        Text("Switching value", "Schaltwert"),
        Kind.CHOICE,
        _SWITCHING_VALUE,
        choices=ON_OFF,
        visible=lambda system: _alarm_on(system) and not system.get(_DATA_FORMAT),
    ),
    _system_value("value", "Value (0..255)", "Wert (0..255)", 0),
    _system_value("value_with_reset", "Value (1..255)", "Wert (1..255)", 1),
    Field(
        "reset",
        Text("Reset value", "Wert zurücksetzen"),
        Kind.CHOICE,
        _RESET,
        choices=YES_NO,
        visible=_alarm_on,
        changed=_reset_changed,
    ),
)

# Room control unit: date and time format and the three signal tones.
_DATE = param(4)
_TIME = param(5)
_AM_PM = boolean(4)
_DATE_TIME_REQUEST = boolean(5)
_DATE_TIME_VALUE_REQUEST = boolean(6)
_SIGNALS = 3
_SIGNAL = Text("Signal {n}", "Signal {n}")
_TONE_LEVELS = _choices(("Low", "Niedrig"), ("Medium", "Mittel"), ("High", "Hoch"))
_VOLUMES = _choices(
    ("Very silent", "Sehr leise"),
    ("Silent", "Leise"),
    ("Medium", "Mittel"),
    ("Loud", "Laut"),
)


def _signal_slot(n: int, offset: int) -> Slot:
    """Tone level, volume, tone duration and tone pause of signal n are Param6..9 for signal
    1, Param10..13 for signal 2 and Param14..17 for signal 3."""
    return param(2 + 4 * n + offset)


def _signal_fields(n: int) -> list[Field]:
    caption = _SIGNAL(n=n)
    fields = [
        Field(
            f"signal_{n}_tone_level",
            Text("Tone level", "Tonhöhe"),
            Kind.CHOICE,
            _signal_slot(n, 0),
            caption=caption,
            choices=_TONE_LEVELS,
        ),
        Field(
            f"signal_{n}_volume",
            Text("Volume", "Lautstärke"),
            Kind.CHOICE,
            _signal_slot(n, 1),
            caption=caption,
            choices=_VOLUMES,
        ),
    ]
    for offset, key, english, german in (
        (2, "tone_duration", "Tone duration", "Tondauer"),
        (3, "tone_pause", "Tone pause", "Tonpause"),
    ):
        fields.append(
            Field(
                f"signal_{n}_{key}",
                Text(f"{english} (0,3..25,5) * 1 sec", f"{german} (0,3..25,5) * 1 sek"),
                Kind.DECIMAL,
                _signal_slot(n, offset),
                caption=caption,
                minimum=Decimal("0.3"),
                maximum=Decimal("25.5"),
                step=Decimal("0.1"),
                decimals=1,
            )
        )
    return fields


_UNIT_FIELDS = (
    Field(
        "date",
        Text("Date", "Datum"),
        Kind.CHOICE,
        _DATE,
        caption=_GENERAL,
        choices=_choices(
            ("DD.MM.YY", "TT.MM.JJ"),
            ("DD.MM.YYYY", "TT.MM.JJJJ"),
            ("MM.DD.YY", "MM.TT.JJ"),
            ("MM.DD.YYYY", "MM.TT.JJJJ"),
        ),
    ),
    Field(
        "time",
        Text("Time", "Uhrzeit"),
        Kind.CHOICE,
        _TIME,
        caption=_GENERAL,
        choices=_choices(("12 hours", "12 Stunden"), ("24 hours", "24 Stunden")),
    ),
    Field(
        "am_pm",
        Text("Display AM/PM", "Anzeige AM/PM"),
        Kind.CHOICE,
        _AM_PM,
        caption=_GENERAL,
        choices=YES_NO,
        visible=_is(_TIME, 0),
    ),
    *(field for n in range(1, _SIGNALS + 1) for field in _signal_fields(n)),
)


def _unit_created(unit: Element) -> None:
    unit.put(_POSITION, 2)
    unit.put(_TIME, 1)
    unit.put(_DATE_TIME_VALUE_REQUEST, 1)
    for n in range(1, _SIGNALS + 1):
        unit.put(_signal_slot(n, 0), 1)
        unit.put(_signal_slot(n, 1), 2)
        unit.put(_signal_slot(n, 2), 10)
        unit.put(_signal_slot(n, 3), 10)


def _unit_objects(unit: Element) -> list[ObjectSpec]:
    specs = [
        ObjectSpec(
            0x26,
            10,
            Text("Time signal", "Zeitsignal"),
            Text("Time, EIS 3", "Zeit, EIS 3"),
            (1, 1, 0, 1, 0, 1),
            -1500,
        ),
        ObjectSpec(
            0x0D,
            10,
            Text("Date", "Datum"),
            Text("Date, EIS 4", "Datum, EIS 4"),
            (1, 1, 0, 1, 0, 1),
            -1000,
        ),
    ]
    if unit.get(_DATE_TIME_REQUEST):
        specs.append(
            ObjectSpec(
                0x1D,
                1,
                Text("Request date/time", "Anfordern Datum/Uhrzeit"),
                Text("Room controller", "Raumbediengerät"),
                (1, 1, 0, 0, 0, 0),
                -2000,
            )
        )
    return specs


# Heating timer: the record holds the switches, two continuation records the 28 switching
# times of the switching-time dialog.
_HEATING_TIMER = boolean(3)
_BLOCK = boolean(4)
_POLARITY = param(3)


def _heating_timer_on(timer: Element) -> bool:
    return bool(timer.get(_HEATING_TIMER))


def _heating_timer_objects(timer: Element) -> list[ObjectSpec]:
    if not _heating_timer_on(timer):
        return []
    specs: list[ObjectSpec] = []
    if timer.get(_BLOCK):
        specs.append(
            ObjectSpec(
                0x19,
                1,
                Text("Deactivate heating timer", "Heizungsuhr deaktivieren"),
                Text("", ""),
                (1, 1, 0, 1, 0, 0),
                -1500,
            )
        )
    specs.append(
        ObjectSpec(
            0x4E,
            8,
            Text("Operation mode, KONNEX", "Betriebsmodus, KONNEX"),
            Text("", ""),
            (1, 1, 0, 0, 0, 0),
            -1000,
        )
    )
    return specs


_HEATING_TIMER_FIELDS = (
    Field(
        "heating_timer",
        Text("Heating timer", "Heizungsuhr"),
        Kind.CHOICE,
        _HEATING_TIMER,
        choices=ON_OFF,
    ),
    Field(
        "block",
        Text("Block heating timer via bus", "Heizungsuhr über Bus sperren"),
        Kind.CHOICE,
        _BLOCK,
        choices=ON_OFF,
        visible=_heating_timer_on,
    ),
    Field(
        "polarity",
        Text("Polarity blocking object", "Polarität Sperrobjekt"),
        Kind.CHOICE,
        _POLARITY,
        choices=_choices(
            ("Inverted (Blocking = 0)", "Invertiert (Sperren = 0)"),
            ("Not inverted (Blocking = 1)", "Nicht invertiert (Sperren = 1)"),
        ),
        visible=lambda timer: _heating_timer_on(timer) and bool(timer.get(_BLOCK)),
    ),
)

# Room temperature measurement.
_REGISTRATION = param(3)
_INTERNAL, _EXTERNAL, _BOTH = 0, 1, 2
_TEMPERATURE = Text("Temperature value, EIS 5", "Temperaturwert, EIS 5")


def _spin(
    key: str,
    english: str,
    german: str,
    slot: Slot,
    minimum: int,
    maximum: int,
    visible: Callable[[Element], bool] | None = None,
) -> Field:
    return Field(
        key,
        Text(english, german),
        Kind.INTEGER,
        slot,
        minimum=Decimal(minimum),
        maximum=Decimal(maximum),
        step=Decimal(1),
        visible=visible,
    )


_TEMPERATURE_FIELDS = (
    Field(
        "registration",
        Text("Temperature registration", "Temperaturerfassung"),
        Kind.CHOICE,
        _REGISTRATION,
        choices=_choices(
            ("Internal probe", "Interner Fühler"),
            ("External probe", "Externer Fühler"),
            ("Internal and external probe", "Interner und externer Fühler"),
        ),
    ),
    Field(
        "ratio",
        Text(
            "Creating of measuring value internal to external",
            "Messwertbildung intern zu extern",
        ),
        Kind.CHOICE,
        param(4),
        choices=_choices(
            *(
                (f"{n}% to {100 - n}%", f"{n}% zu {100 - n}%")
                for n in range(10, 100, 10)
            )
        ),
        visible=_is(_REGISTRATION, _BOTH),
    ),
    _spin(
        "adjustment_internal",
        "Adjustment internal sensor (-128..127) * 0.1 K",
        "Abgleich interner Fühler (-128..127) * 0.1 K",
        param(5),
        -128,
        127,
        visible=_is(_REGISTRATION, _INTERNAL, _BOTH),
    ),
    _spin(
        "adjustment_external",
        "Adjustment external sensor (-128..127) * 0.1 K",
        "Abgleich externer Fühler (-128..127) * 0.1 K",
        param(6),
        -128,
        127,
        visible=_is(_REGISTRATION, _EXTERNAL, _BOTH),
    ),
    _spin(
        "request_time",
        "Request time for external sensor (0..255) * 1 min; 0 = inaktive",
        "Abfragezeit für externen Fühler (0..255) * 1 min; 0 = inaktiv",
        param(7),
        0,
        255,
        visible=_is(_REGISTRATION, _EXTERNAL, _BOTH),
    ),
    _spin(
        "send_on_change",
        "Send at room temperature change of (0..255) * 0.1 K; 0 = no automatical sending",
        "Senden bei Raumtemperatur-Änderung um (0..255) * 0.1 K; 0 = kein autom. Senden",
        param(8),
        0,
        255,
    ),
    _spin(
        "cyclical_sending",
        "Cyclical sending of room temperature (0..255) * 1 min; 0 = inactive",
        "Zyklisches Senden der Raumtemperatur (0..255) * 1 min; 0 = inaktiv",
        param(9),
        0,
        255,
    ),
)


def _temperature_created(measurement: Element) -> None:
    measurement.put(_POSITION, 3)
    measurement.put(param(4), 4)
    measurement.put(param(8), 3)
    measurement.put(param(9), 15)


def _temperature_objects(measurement: Element) -> list[ObjectSpec]:
    specs = [
        ObjectSpec(
            0x48,
            9,
            Text("Current temperature", "Ist-Temperatur"),
            _TEMPERATURE,
            (1, 1, 1, 0, 0, 0),
            10,
        )
    ]
    if measurement.get(_REGISTRATION) in (_EXTERNAL, _BOTH):
        specs.append(
            ObjectSpec(
                0x49,
                9,
                Text("External temp. sensor", "Externer Temp.-Fuehler"),
                _TEMPERATURE,
                (1, 1, 0, 1, 0, 0),
                20,
            )
        )
    return specs


# Call system and its messages: four lines per language, language 2 in a continuation record.
_MESSAGE_LINES = 4
_LINE_LENGTH = 22


def _call_system_created(call_system: Element) -> None:
    call_system.put(_POSITION, 6)
    call_system.put(param(4), 1)
    call_system.put(param(5), 1)
    for _ in range(MESSAGE_COUNT):
        call_system.create(RecordType.CALL_SYSTEM_MESSAGE)


_CALL_OBJECT_FLAGS = (0, 1, 0, 1, 0, 0)
_CALL_SYSTEM_OBJECTS = (
    ObjectSpec(
        0x90,
        8,
        None,
        Text("Message number, EIS 6", "Meldungsnummer, EIS 6"),
        _CALL_OBJECT_FLAGS,
        -1500,
    ),
    ObjectSpec(
        0x91, 15, None, Text("Text, EIS 15", "Text, EIS 15"), _CALL_OBJECT_FLAGS, -1000
    ),
)


def _line(language: int, n: int) -> Slot:
    return string(1 + n, language - 1)


def _message_created(message: Element) -> None:
    parent = message.parent
    taken = set[int]()
    if parent is not None:
        taken = {
            int(other.get(_POSITION))
            for other in parent.children(RecordType.CALL_SYSTEM_MESSAGE)
            if other.handle != message.handle
        }
    message.put(_POSITION, next(n for n in count(1) if n not in taken))
    for n in range(1, _MESSAGE_LINES + 1):
        message.put(_line(1, n), f"Zeile {n}")
        message.put(_line(2, n), f"Line {n}")


_MESSAGE_FIELDS = tuple(
    Field(
        f"language_{language}_line_{n}",
        Text(f"Line {n}", f"Zeile {n}"),
        Kind.TEXT,
        _line(language, n),
        caption=Text(f"Language {language}", f"Sprache {language}"),
        max_length=_LINE_LENGTH,
    )
    for language in (1, 2)
    for n in range(1, _MESSAGE_LINES + 1)
)


def _created_at(position: int) -> Callable[[Element], None]:
    return lambda element: element.put(_POSITION, position)


CLASSES = (
    ElementClass(
        RecordType.SYSTEM,
        Text("System", "System"),
        _SYSTEM_FIELDS,
        objects=_system_objects,
        created=_system_created,
    ),
    ElementClass(
        RecordType.INTERNAL_ADDRESS_FOLDER,
        Text("Internal group addresses", "interne Gruppenadressen"),
        created=_created_at(50),
    ),
    ElementClass(
        RecordType.INTERNAL_ADDRESS,
        Text("New internal group", "Neue interne Gruppe"),
    ),
    ElementClass(RecordType.REGISTER, Text("Register", "Register")),
    ElementClass(RecordType.MEMORY_TIMER, Text("Timer", "Timer")),
    ElementClass(RecordType.VARIABLE, Text("Variable", "Variable")),
    ElementClass(
        RecordType.ROOM_CONTROL_UNIT,
        Text("Room controller", "Raumbediengerät"),
        _UNIT_FIELDS,
        objects=_unit_objects,
        created=_unit_created,
    ),
    ElementClass(
        RecordType.ROOM_TEMPERATURE,
        Text("Room temperature measurement", "Raumtemperaturmessung"),
        _TEMPERATURE_FIELDS,
        objects=_temperature_objects,
        created=_temperature_created,
    ),
    ElementClass(
        RecordType.HEATING_CLOCK,
        Text("Heating timer", "Heizungsuhr"),
        _HEATING_TIMER_FIELDS,
        chain=2,
        objects=_heating_timer_objects,
        created=lambda timer: timer.put(_POLARITY, 1),
    ),
    ElementClass(
        RecordType.CALL_SYSTEM,
        Text("Call system", "Rufsystem"),
        (
            Field(
                "lcd_illumination",
                Text(
                    "LCD-illumination at call arrival",
                    "LCD-Beleuchtung bei Eintreffen eines Rufes",
                ),
                Kind.CHOICE,
                param(4),
                choices=_choices(
                    ("Off", "Aus"), ("On", "Ein"), ("Flashing", "Blinken")
                ),
            ),
            Field(
                "acoustic_signal",
                Text("Acoustic signal", "Akustisches Signal"),
                Kind.CHOICE,
                param(5),
                choices=_choices(
                    ("No", "Nein"),
                    ("Signal 1", "Signal 1"),
                    ("Signal 2", "Signal 2"),
                    ("Signal 3", "Signal 3"),
                ),
            ),
        ),
        objects=lambda call_system: _CALL_SYSTEM_OBJECTS,
        created=_call_system_created,
    ),
    ElementClass(
        RecordType.CALL_SYSTEM_MESSAGE,
        Text("Message", "Meldung"),
        _MESSAGE_FIELDS,
        chain=1,
        created=_message_created,
        chain_label=lambda message: f"{message.name} {message.get(_POSITION)}",
    ),
    ElementClass(
        RecordType.SOFTWARE_MODULE_FOLDER,
        Text("Software modules", "Software-Module"),
        created=_created_at(40),
    ),
    ElementClass(
        RecordType.HARDWARE_MODULE_FOLDER,
        Text("e2i-modules", "e2i-Module"),
        children=(ts.MODULE_RULE,),
        created=_created_at(45),
    ),
)
