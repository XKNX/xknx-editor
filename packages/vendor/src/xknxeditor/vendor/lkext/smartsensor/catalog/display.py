"""Display: the display settings with the system texts, display level 0 with its line
arrangement, display level 1 and the display levels 2 below menu point lines, and the lines."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from decimal import Decimal
from itertools import count

from xknxeditor.vendor.lkext import RecordType
from xknxeditor.vendor.lkext.smartsensor.catalog.iopfkt import (
    DELETE_LEVEL_2,
    INVERTED_ON,
    LINE_FUNCTION,
    LINE_FUNCTION_HANDLE,
    LINE_FUNCTIONS,
    LINE_LEVEL,
    LINE_SELECTABLE,
    NOT_INVERTED_ON,
    WIDTH,
    create_function,
    line_objects,
    refuse,
)
from xknxeditor.vendor.lkext.smartsensor.model import (
    NAME,
    ON_OFF,
    YES_NO,
    ChildRule,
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

__all__ = ["CLASSES", "LINES", "MESSAGES"]

# Lines of a display level 1 or 2.
LINES = 12

_ARRANGEMENT_QUESTION = Text(
    "By change of line arrangement possibly\nexisting lines are deleted.\n\n"
    "Change the line arrangement?",
    "Durch den Wechsel der Zeilenanordnung werden eventuell\n"
    "vorhandene Zeilen gelöscht.\n\nSoll die Zeilenanordnung gewechselt werden?",
)
_PASSWORD_WRONG = Text(
    "Password wrong.\n\nThe password must have 4 digits from 0 to 9 !",
    "Passwort fehlerhaft eingetragen.\n\n"
    "Das Passwort muß 4 Ziffern von 0 bis 9 enthalten!",
)
_ASSOCIATIONS = Text(
    "This process will delete associations.\nContinue?",
    "Dieser Vorgang wird Assoziationen löschen.\nFortfahren?",
)
_WHOLE_NUMBER = Text("Enter a whole number.", "Bitte eine ganze Zahl eingeben.")
_DELETE_LINE = Text(
    "Delete line and all substructured elements?",
    "Soll die Zeile und alle untergeordneten Elemente gelöscht werden?",
)
MESSAGES = (
    _ARRANGEMENT_QUESTION,
    _PASSWORD_WRONG,
    _ASSOCIATIONS,
    _WHOLE_NUMBER,
    _DELETE_LINE,
)

_GENERAL = Text("General", "Allgemein")
_SIGNIFICATION = Text("Signification", "Bezeichnung")
_TEXT_1 = Text("Text (Language 1)", "Text (Sprache 1)")
_TEXT_2 = Text("Text (Language 2)", "Text (Sprache 2)")
_POLARITY_ON = (Choice(0, INVERTED_ON), Choice(1, NOT_INVERTED_ON))
_ALWAYS_OFF = Choice(0, Text("Always OFF", "Immer AUS"))
_ALWAYS_ON = Choice(1, Text("Always ON", "Immer EIN"))
_SWITCHED = Text("Switching via object", "Schalten über Objekt")
_DATA_FORMATS = (
    Choice(0, Text("Switching telegram, 1 bit", "Schalttelegramm, 1 Bit")),
    Choice(1, Text("Value telegram (1 byte, EIS 6)", "Werttelegramm, 1 Byte, EIS 6")),
)
_SWITCH = Text("Switching, EIS 1", "Schalten, EIS 1")
_SWITCH_SYMBOL = Text("Switching, EIS 1", "Schalten, EIS1")
_VALUE = Text("Value, EIS 6", "Wert, EIS 6")
_INPUT = (0, 1, 0, 1, 0, 0)
_POSITION = param(1)


def _integer(element: Element, slot: Slot) -> int:
    return int(element.get(slot))


def _is(slot: Slot, *values: int) -> Callable[[Element], bool]:
    return lambda element: element.get(slot) in values


def _choice(
    key: str,
    label: Text,
    slot: Slot,
    choices: tuple[Choice, ...],
    caption: Text | None,
    visible: Callable[[Element], bool] | None = None,
    changed: Callable[[Element, str], None] | None = None,
) -> Field:
    return Field(
        key,
        label,
        Kind.CHOICE,
        slot,
        caption=caption,
        choices=choices,
        visible=visible,
        changed=changed,
    )


def _spin(
    key: str,
    label: Text,
    slot: Slot,
    minimum: int,
    maximum: int,
    caption: Text | None = None,
    visible: Callable[[Element], bool] | None = None,
    changed: Callable[[Element, str], None] | None = None,
) -> Field:
    return Field(
        key,
        label,
        Kind.INTEGER,
        slot,
        caption=caption,
        minimum=Decimal(minimum),
        maximum=Decimal(maximum),
        step=Decimal(1),
        visible=visible,
        changed=changed,
    )


def _lowest_free(element: Element, slot: Slot) -> int:
    """The lowest number from 1 that no other element of this type below the parent has."""
    parent = element.parent
    taken = set[int]()
    if parent is not None:
        taken = {
            _integer(other, slot)
            for other in parent.children(element.record.record_type)
            if other.handle != element.handle
        }
    return next(n for n in count(1) if n not in taken)


# Display: the record holds the LCD settings, continuation record 1 the general settings,
# records 2 to 5 the system texts.
_STANDBY = param(4)
_STANDBY_POLARITY = param(5)
_STANDBY_TIME = param(6)
_BACKLIGHT = param(7)
_BACKLIGHT_TIME = param(8)
_RELEASE_OBJECT = boolean(4)
_RELEASE_POLARITY = param(9)
_BACKLIGHT_POLARITY = param(10)
_BRIGHTNESS = param(11)
_BRIGHTNESS_OBJECT = boolean(5)
_BRIGHTNESS_FORMAT = param(12)
_BRIGHTNESS_POLARITY = param(13)
_BRIGHTNESS_VALUE = param(14)
_CONTRAST = param(15)
_HOUSE = boolean(6)
_HOUSE_POLARITY = param(16)
_INDOOR = boolean(7)
_INDOOR_POLARITY = param(17)
_OUTDOOR = boolean(8)
_OUTDOOR_POLARITY = param(18)
_FAN = boolean(9)
_FAN_POLARITY = param(19)
_FAN_VALUE = boolean(10)
_SYMBOLS = param(12, 1)
_CONTROLLER_MODE = param(13, 1)
_TO_LEVEL_0 = param(4, 1)
_KNOB_LIGHT = param(5, 1)
_KNOB_LIGHT_POLARITY = param(6, 1)
_LONG_PRESS = param(7, 1)
_SERVICE_PRESS = param(8, 1)
_SENSITIVITY = param(9, 1)
_KNOB_STOP = boolean(4, 1)
_MENU_LEVELS = boolean(5, 1)
_LANGUAGE = param(10, 1)
_LANGUAGE_OBJECT = boolean(6, 1)
_LANGUAGE_POLARITY = param(11, 1)
_PASSWORD = string(3, 1)
_PASSWORD_OBJECT = boolean(7, 1)
_PASSWORD_CHANGE = boolean(8, 1)
_PASSWORD_LENGTH = 4
_STANDBY_RELEASE, _BACKLIGHT_ON_KNOB, _BACKLIGHT_SWITCHED = 2, 2, 3
_KNOB_SWITCHED = 2

_LCD = Text("LCD", "LCD")
_SYSTEM_TEXTS = Text("System texts", "Systemtexte")
# System text: label, slots of language 1 and 2, defaults.
_SYSTEM = (
    ("alarm_list", "Alarmlist", "Alarmliste", 5, 1, "Alarmliste", "Alarmlist"),
    (
        "alarm_list_empty",
        "Message: empty alarm list",
        "Meldung: Leere Alarmliste",
        5,
        3,
        "Alarmliste ist leer",
        "Alarmlist is empty",
    ),
    ("ok", "O.K.", "Ok", 3, 1, "Ok", "ok"),
    ("save", "Save", "Speichern", 4, 3, "Speichern", "Save"),
    ("password", "Password", "Passwort", 2, 1, "Passwort", "Password"),
    ("back", "Back", "Zurück", 4, 1, "Zurück", "back"),
    ("not_named", "NN: Not named", "NN: Nicht Normiert", 3, 3, "NN", "nn"),
)
_STARS = "  * * * * "

# Defaults of the display record and of continuation record 1.
_DISPLAY_DEFAULTS = (
    (_POSITION, 1),
    (_STANDBY, 1),
    (_STANDBY_POLARITY, 1),
    (_STANDBY_TIME, 3),
    (_BACKLIGHT, 2),
    (_BACKLIGHT_TIME, 1),
    (_RELEASE_POLARITY, 1),
    (_BACKLIGHT_POLARITY, 1),
    (_BRIGHTNESS_POLARITY, 1),
    (_BRIGHTNESS_VALUE, 127),
    (_CONTRAST, 1),
    (_HOUSE_POLARITY, 1),
    (_INDOOR_POLARITY, 1),
    (_OUTDOOR_POLARITY, 1),
    (_FAN_POLARITY, 1),
    (_TO_LEVEL_0, 2),
    (_KNOB_LIGHT, 1),
    (_KNOB_LIGHT_POLARITY, 1),
    (_LONG_PRESS, 6),
    (_SERVICE_PRESS, 150),
    (_SENSITIVITY, 2),
    (_MENU_LEVELS, 1),
    (_LANGUAGE_POLARITY, 1),
    (_SYMBOLS, 1),
    (_CONTROLLER_MODE, 0),
    (_PASSWORD, "1234"),
)


def _display_created(display: Element) -> None:
    for slot, value in _DISPLAY_DEFAULTS:
        display.put(slot, value)
    for *_, chain, number, first, second in _SYSTEM:
        display.put(string(number, chain), first)
        display.put(string(number + 1, chain), second)
    display.put(string(3, 2), _STARS)
    display.put(string(4, 2), _STARS)
    display.create(RecordType.DISPLAY_LEVEL_0)
    display.create(RecordType.DISPLAY_LEVEL_1)


def _object(
    ident: int, object_type: int, name: Text, function: Text, order: int
) -> ObjectSpec:
    return ObjectSpec(ident, object_type, name, function, _INPUT, order)


_CONTROLLER_SYMBOLS = (
    (0x39, "Symbol comfort mode", "Symbol Komfortbetrieb", -4960),
    (0x3A, "Symbol standby mode", "Symbol Standby-Betrieb", -4950),
    (0x3B, "Symbol night mode", "Symbol Nachtbetrieb", -4940),
    (0x3C, "Symbol frost-/heat protection", "Symbol Frost-/Hitzeschutz", -4930),
)


def _display_objects(display: Element) -> list[ObjectSpec]:
    specs: list[ObjectSpec] = []
    backlight = display.get(_BACKLIGHT)
    if display.get(_STANDBY) == _STANDBY_RELEASE:
        name = Text("Release standby mode", "Freigabe Standby-Modus")
        specs.append(_object(0x29, 1, name, _SWITCH, -9000))
    if backlight == _BACKLIGHT_SWITCHED:
        name = Text("Background illumination", "Hintergrundbeleuchtung")
        specs.append(_object(0x2B, 1, name, _SWITCH, -8000))
    if backlight == _BACKLIGHT_ON_KNOB and display.get(_RELEASE_OBJECT):
        name = Text(
            "Release background illumination", "Freigabe Hintergrundbeleuchtung"
        )
        specs.append(_object(0x2D, 1, name, _SWITCH, -8500))
    if display.get(_BRIGHTNESS_OBJECT):
        name = Text("LCD illumination", "LCD-Beleuchtungsstärke")
        if display.get(_BRIGHTNESS_FORMAT):
            specs.append(_object(0x2C, 8, name, _VALUE, -7500))
        else:
            specs.append(_object(0x2C, 1, name, _SWITCH, -7500))
    contrast = Text("LCD contrast", "LCD-Kontrast")
    specs.append(ObjectSpec(0x2A, 8, contrast, _VALUE, (1, 1, 0, 1, 0, 0), -7000))
    for slot, ident, english, german, object_type, function, order in (
        (_HOUSE, 0x2E, "Symbol 'house'", "Symbol 'Haus'", 1, _SWITCH, -6500),
        (
            _INDOOR,
            0x2F,
            "Symbol 'inside temperature'",
            "Symbol 'Innen-Temperatur'",
            1,
            _SWITCH,
            -6000,
        ),
        (
            _OUTDOOR,
            0x30,
            "Symbol 'outdoor temperature'",
            "Symbol 'Außen-Temperatur'",
            1,
            _SWITCH,
            -5500,
        ),
        (_FAN, 0x32, "Symbol 'fan'", "Symbol 'Lüfter'", 1, _SWITCH, -5000),
        (_FAN_VALUE, 0x31, "Value 'fan'", "Wert 'Lüfter'", 8, _VALUE, -4500),
    ):
        if display.get(slot):
            specs.append(
                _object(ident, object_type, Text(english, german), function, order)
            )
    if display.get(_KNOB_LIGHT) == _KNOB_SWITCHED:
        name = Text("Rotary button illumination", "Drehknopfbeleuchtung")
        specs.append(_object(0x33, 1, name, _SWITCH, -4000))
    if display.get(_LANGUAGE_OBJECT):
        name = Text("Language selection", "Sprachauswahl")
        specs.append(_object(0x34, 1, name, _SWITCH, -3500))
    if display.get(_PASSWORD_OBJECT):
        name = Text("Deactivate password protection", "Aufheben Passwort-Schutz")
        specs.append(_object(0x35, 1, name, _SWITCH, -3000))
    if display.get(_PASSWORD_CHANGE):
        name = Text("Password changing", "Passwort-Änderung")
        specs.append(
            _object(0x36, 9, name, Text("Value, EIS 10", "Wert, EIS 10"), -3250)
        )
    if display.get(_SYMBOLS):
        heating = Text("Symbol heating", "Symbol Heizen")
        cooling = Text("Symbol cooling", "Symbol Kühlen")
        specs.append(_object(0x37, 1, heating, _SWITCH_SYMBOL, -4990))
        specs.append(_object(0x38, 1, cooling, _SWITCH_SYMBOL, -4990))
        if display.get(_CONTROLLER_MODE):
            specs += (
                _object(ident, 1, Text(english, german), _SWITCH_SYMBOL, order)
                for ident, english, german, order in _CONTROLLER_SYMBOLS
            )
        else:
            name = Text("Symbols temperature controller", "Symbole Regler allgemein")
            status = Text("Status message common", "Statusmeldung allgemein")
            specs.append(_object(0x3D, 8, name, status, -4970))
    return specs


def _backlight_changed(display: Element, old: str) -> None:
    if not display.get(_BACKLIGHT):
        display.put(_BRIGHTNESS_OBJECT, 0)


def _symbols_changed(display: Element, old: str) -> None:
    if display.get(_SYMBOLS):
        display.put(_CONTROLLER_MODE, 0)


def _password_changed(display: Element, old: str) -> None:
    password = str(display.get(_PASSWORD))
    if len(password) != _PASSWORD_LENGTH or not all(
        c in "0123456789" for c in password
    ):
        refuse(display, _PASSWORD, old, _PASSWORD_WRONG)


def _service_press_changed(display: Element, old: str) -> None:
    if _integer(display, _SERVICE_PRESS) % 10:
        refuse(display, _SERVICE_PRESS, str(int(Decimal(old) * 10)), _WHOLE_NUMBER)


def _backlight_on(display: Element) -> bool:
    return bool(display.get(_BACKLIGHT))


def _brightness_object(display: Element) -> bool:
    return _backlight_on(display) and bool(display.get(_BRIGHTNESS_OBJECT))


def _polarity(
    key: str, label: Text, slot: Slot, visible: Callable[[Element], bool], caption: Text
) -> Field:
    return _choice(key, label, slot, _POLARITY_ON, caption, visible)


def _times(minutes: Sequence[int], first: int = 0) -> tuple[Choice, ...]:
    return tuple(
        Choice(value, Text(f"{n} min", f"{n} min"))
        for value, n in enumerate(minutes, first)
    )


_DISPLAY_FIELDS = (
    _choice(
        "standby",
        Text("Standby mode", "Standby-Modus"),
        _STANDBY,
        (
            Choice(0, Text("Inactive", "Inaktiv")),
            Choice(
                1,
                Text(
                    "Activated without operation within time.",
                    "Aktiviert ohne Bedienung innerhalb Zeitspanne",
                ),
            ),
            Choice(2, Text("Release via object", "Freigabe über Objekt")),
        ),
        _LCD,
    ),
    _choice(
        "standby_polarity",
        Text(
            "Polarity release object standby mode",
            "Polarität Freigabeobjekt Standby-Modus",
        ),
        _STANDBY_POLARITY,
        (
            Choice(
                0,
                Text(
                    "Inverted (Object = 0 : activated)",
                    "Invertiert (Objekt = 0 : Aktiviert)",
                ),
            ),
            Choice(
                1,
                Text(
                    "Not inverted (Object = 1 : activated)",
                    "Nicht Invertiert (Objekt = 1 : Aktiviert)",
                ),
            ),
        ),
        _LCD,
        _is(_STANDBY, _STANDBY_RELEASE),
    ),
    _choice(
        "standby_time",
        Text("Time without operation", "Zeit ohne Bedienung"),
        _STANDBY_TIME,
        _times((2, 5, 10, 30, 60)),
        _LCD,
        lambda display: bool(display.get(_STANDBY)),
    ),
    _choice(
        "backlight",
        Text("Background illumination", "Hintergrundbeleuchtung"),
        _BACKLIGHT,
        (
            _ALWAYS_OFF,
            _ALWAYS_ON,
            Choice(
                2,
                Text(
                    "At operation of rotary button", "Bei Betätigung des Bedienknopfes"
                ),
            ),
            Choice(3, _SWITCHED),
        ),
        _LCD,
        changed=_backlight_changed,
    ),
    _choice(
        "backlight_time",
        Text("Duration background illumination", "Dauer Hintergrundbeleuchtung"),
        _BACKLIGHT_TIME,
        _times((1, 3)),
        _LCD,
        _is(_BACKLIGHT, _BACKLIGHT_ON_KNOB),
    ),
    _choice(
        "release_object",
        Text(
            "Release object background illumination",
            "Freigabeobjekt Hintergrundbeleuchtung",
        ),
        _RELEASE_OBJECT,
        YES_NO,
        _LCD,
        _is(_BACKLIGHT, _BACKLIGHT_ON_KNOB),
    ),
    _choice(
        "release_polarity",
        Text(
            "Polarity release object background illumination",
            "Polarität Freigabeobjekt Hintergrundbel.",
        ),
        _RELEASE_POLARITY,
        (
            Choice(
                0,
                Text(
                    "Inverted (Object = 0: Release)",
                    "Invertiert (Objekt = 0 : Freigabe)",
                ),
            ),
            Choice(
                1,
                Text(
                    "Not inverted (Object = 1: Release)",
                    "Nicht Invertiert (Objekt = 1 : Freigabe)",
                ),
            ),
        ),
        _LCD,
        lambda display: (
            display.get(_BACKLIGHT) == _BACKLIGHT_ON_KNOB
            and bool(display.get(_RELEASE_OBJECT))
        ),
    ),
    _polarity(
        "backlight_polarity",
        Text(
            "Polarity switching object background illumination",
            "Polarität Schaltobjekt Hintergrundbel.",
        ),
        _BACKLIGHT_POLARITY,
        _is(_BACKLIGHT, _BACKLIGHT_SWITCHED),
        _LCD,
    ),
    _choice(
        "brightness",
        Text("Illumination level preset", "Beleuchtungsstärken-Vorgabe"),
        _BRIGHTNESS,
        (Choice(0, Text("Normal", "Normal")), Choice(1, Text("Bright", "Hell"))),
        _LCD,
        _backlight_on,
    ),
    _choice(
        "brightness_object",
        Text("Illumination level via object", "Beleuchtungsstärke über Objekt"),
        _BRIGHTNESS_OBJECT,
        YES_NO,
        _LCD,
        _backlight_on,
    ),
    _choice(
        "brightness_format",
        Text("Data formate illumination level", "Datenformat Beleuchtungsstärke"),
        _BRIGHTNESS_FORMAT,
        _DATA_FORMATS,
        _LCD,
        _brightness_object,
    ),
    _choice(
        "brightness_polarity",
        Text(
            "Polarity switching object illumination level",
            "Polarität Schaltobjekt Beleuchtungsstärke",
        ),
        _BRIGHTNESS_POLARITY,
        (
            Choice(
                0,
                Text("Inverted (Object = 0: bright)", "Invertiert (Objekt = 0: Hell)"),
            ),
            Choice(
                1,
                Text(
                    "Not inverted (Object = 1: bright)",
                    "Nicht Invertiert (Objekt = 1: Hell)",
                ),
            ),
        ),
        _LCD,
        lambda display: (
            _brightness_object(display) and not display.get(_BRIGHTNESS_FORMAT)
        ),
    ),
    _spin(
        "brightness_value",
        Text(
            "Value illumination brightness (0..255) (0 => off)",
            "Wert Beleuchtungsstärke (0..255) (0 => Aus)",
        ),
        _BRIGHTNESS_VALUE,
        0,
        255,
        _LCD,
        lambda display: (
            _brightness_object(display) and bool(display.get(_BRIGHTNESS_FORMAT))
        ),
    ),
    _choice(
        "contrast",
        Text("Contrast", "Kontrast"),
        _CONTRAST,
        (
            Choice(0, Text("low", "Niedrig")),
            Choice(1, Text("Medium", "Mittel")),
            Choice(2, Text("High", "Hoch")),
        ),
        _LCD,
    ),
    _choice(
        "controller_symbols",
        Text("Symbols regulator status", "Symbole Reglerstatus"),
        _SYMBOLS,
        YES_NO,
        _LCD,
        changed=_symbols_changed,
    ),
    _choice(
        "controller_mode",
        Text("Regulator mode", "Reglerbetriebsmodus"),
        _CONTROLLER_MODE,
        (
            Choice(0, Text("Regulator general", "Regler allgemein")),
            Choice(1, Text("Standard", "Standard")),
        ),
        _LCD,
        lambda display: bool(display.get(_SYMBOLS)),
    ),
    *(
        field
        for key, english, german, enabled, polarity in (
            ("house", "'house'", "'Haus'", _HOUSE, _HOUSE_POLARITY),
            (
                "indoor",
                "'indoor temperature'",
                "'Innen-Temperatur'",
                _INDOOR,
                _INDOOR_POLARITY,
            ),
            (
                "outdoor",
                "'outdoor temperature'",
                "'Außen-Temperatur'",
                _OUTDOOR,
                _OUTDOOR_POLARITY,
            ),
            ("fan", "'fan'", "'Lüfter'", _FAN, _FAN_POLARITY),
        )
        for field in (
            _choice(
                key,
                Text(f"Symbol {english} via object", f"Symbol {german} über Objekt"),
                enabled,
                YES_NO,
                _LCD,
            ),
            _polarity(
                f"{key}_polarity",
                Text(
                    f"Polarity symbol {english} object",
                    f"Polarität Symbol {german}-Objekt",
                ),
                polarity,
                _is(enabled, 1),
                _LCD,
            ),
        )
    ),
    _choice(
        "fan_value",
        Text("Value 'fan' via object", "Wert 'Lüfter' über Objekt"),
        _FAN_VALUE,
        YES_NO,
        _LCD,
    ),
    _choice(
        "to_level_0",
        Text("Automatically to display level 0", "Automatisch zur Display-Ebene 0"),
        _TO_LEVEL_0,
        (Choice(0, Text("No", "Nein")), *_times((2, 5, 10, 30, 60), 1)),
        _GENERAL,
    ),
    _choice(
        "knob_light",
        Text("Rotary button illumination", "Drehknopf-Beleuchtung"),
        _KNOB_LIGHT,
        (_ALWAYS_OFF, _ALWAYS_ON, Choice(2, _SWITCHED)),
        _GENERAL,
    ),
    _polarity(
        "knob_light_polarity",
        Text(
            "Polarity switching object rotary button illumination",
            "Polarität Schaltobjekt Drehknopf-Beleuchtung",
        ),
        _KNOB_LIGHT_POLARITY,
        _is(_KNOB_LIGHT, _KNOB_SWITCHED),
        _GENERAL,
    ),
    Field(
        "long_press",
        Text(
            "Time for 'long key press' (0,4..5) * 1 sec",
            "Zeit für 'Langen Tastendruck' (0,4..5) * 1 sek",
        ),
        Kind.DECIMAL,
        _LONG_PRESS,
        caption=_GENERAL,
        minimum=Decimal("0.4"),
        maximum=Decimal(5),
        step=Decimal("0.1"),
        decimals=1,
    ),
    Field(
        "service_press",
        Text(
            "Time for 'very long key press' (6..15) * 1 sec",
            "Zeit für Tastendruck 'Servicemodus' (6..15) * 1 sek",
        ),
        Kind.DECIMAL,
        _SERVICE_PRESS,
        caption=_GENERAL,
        minimum=Decimal(6),
        maximum=Decimal(15),
        step=Decimal(1),
        decimals=1,
        changed=_service_press_changed,
    ),
    _choice(
        "sensitivity",
        Text("Sensitivity of rotary button", "Empfindlichkeit des Drehknopfes"),
        _SENSITIVITY,
        (
            Choice(0, Text("Low", "Niedrig")),
            Choice(1, Text("Medium", "Mittel")),
            Choice(2, Text("High", "Hoch")),
        ),
        _GENERAL,
    ),
    _choice(
        "knob_stop",
        Text("Rotary button limit", "Drehknopf-Anschlag"),
        _KNOB_STOP,
        YES_NO,
        _GENERAL,
    ),
    _choice(
        "menu_levels",
        Text("Menu level display", "Menüebenen-Anzeige"),
        _MENU_LEVELS,
        (
            Choice(0, Text("Deactivated", "Deaktiviert")),
            Choice(1, Text("Activated", "Aktiviert")),
        ),
        _GENERAL,
    ),
    _choice(
        "language",
        Text("Language preset", "Sprachen-Vorgabe"),
        _LANGUAGE,
        (
            Choice(0, Text("Language 1", "Sprache 1")),
            Choice(1, Text("Language 2", "Sprache 2")),
        ),
        _GENERAL,
    ),
    _choice(
        "language_object",
        Text("Language selection via object", "Sprachauswahl über Objekt"),
        _LANGUAGE_OBJECT,
        YES_NO,
        _GENERAL,
    ),
    _choice(
        "language_polarity",
        Text(
            "Polarity switching object language selection",
            "Polarität Schaltobjekt Sprachauswahl",
        ),
        _LANGUAGE_POLARITY,
        (
            Choice(
                0,
                Text(
                    "Inverted (Object = 0: Language 2)",
                    "Invertiert (Objekt = 0: Sprache 2)",
                ),
            ),
            Choice(
                1,
                Text(
                    "Not inverted (Object = 1: Language 2)",
                    "Nicht Invertiert (Objekt = 1: Sprache 2)",
                ),
            ),
        ),
        _GENERAL,
        _is(_LANGUAGE_OBJECT, 1),
    ),
    Field(
        "password",
        Text(
            "Password for display levels (4 digits)",
            "Passwort für Display-Ebenen (4 Ziffern)",
        ),
        Kind.TEXT,
        _PASSWORD,
        caption=_GENERAL,
        max_length=_PASSWORD_LENGTH,
        too_long=_PASSWORD_WRONG,
        changed=_password_changed,
    ),
    _choice(
        "password_object",
        Text(
            "Cancel password protection via object",
            "Aufheben Passwort-Schutz über Objekt",
        ),
        _PASSWORD_OBJECT,
        YES_NO,
        _GENERAL,
    ),
    _choice(
        "password_change",
        Text("Password change via object value", "Passwort-Änderung über Objektwert"),
        _PASSWORD_CHANGE,
        YES_NO,
        _GENERAL,
    ),
    *(
        Field(
            f"system_{key}_{language}",
            Text(f"{english} (Language {language})", f"{german} (Sprache {language})"),
            Kind.TEXT,
            string(number + language - 1, chain),
            caption=_SYSTEM_TEXTS,
            max_length=WIDTH,
        )
        for key, english, german, chain, number, *_ in _SYSTEM
        for language in (1, 2)
    ),
)

# Display level 0: the line arrangement, the background picture and the master function.
_ARRANGEMENT = param(4)
_PICTURE = string(3)
_PASSWORD_ON_LEAVING = boolean(4)
_MASTER = boolean(5)
_MASTER_FORMAT = param(8)
_MASTER_SWITCH = boolean(6)
_MASTER_VALUE = param(9)
# Height and line function of the lines 1, 2, ... of each arrangement.
_ARRANGEMENTS = (
    ((0, 4), (0, 4), (0, 4), (0, 4)),
    ((1, 0), (1, 0)),
    ((2, 0),),
    ((1, 0), (0, 4), (0, 4)),
    ((0, 4), (0, 4), (1, 0)),
    ((0, 4), (1, 0), (0, 4)),
)


def _level_0_created(level: Element) -> None:
    level.put(_POSITION, 1)
    level.put(_MASTER_SWITCH, 1)
    level.put(_MASTER_VALUE, 255)
    _arrange(level)


def _arrange(level: Element) -> None:
    """Deletes the lines and creates those of the arrangement."""
    for line in level.children(RecordType.DISPLAY_LEVEL_0_LINE):
        line.delete()
    for _ in _ARRANGEMENTS[_integer(level, _ARRANGEMENT)]:
        level.create(RecordType.DISPLAY_LEVEL_0_LINE)


def _master_objects(level: Element) -> list[ObjectSpec]:
    if not level.get(_MASTER):
        return []
    name = Text("Master function", "Master-Funktion")
    if level.get(_MASTER_FORMAT):
        return [ObjectSpec(0x3E, 8, name, _VALUE, (1, 1, 0, 0, 0, 0), -1000)]
    return [ObjectSpec(0x3E, 1, name, _SWITCH, (1, 1, 0, 0, 0, 0), -1000)]


def _master(level: Element) -> bool:
    return bool(level.get(_MASTER))


_LEVEL_0_FIELDS = (
    Field(
        "arrangement",
        Text("Representation of the lines", "Darstellung der Zeilen"),
        Kind.CHOICE,
        _ARRANGEMENT,
        choices=tuple(
            Choice(n, Text("Line arrangement {n}", "Zeilenanordnung {n}")(n=n + 1))
            for n in range(len(_ARRANGEMENTS))
        ),
        confirm=lambda level, value: (_ARRANGEMENT_QUESTION,),
        changed=lambda level, old: _arrange(level),
    ),
    Field(
        "picture",
        Text("Background picture", "Hintergrundbild"),
        Kind.READ_ONLY,
        _PICTURE,
    ),
    _choice(
        "password_on_leaving",
        Text("Password demand at leaving", "Passwortabfrage beim Verlassen"),
        _PASSWORD_ON_LEAVING,
        YES_NO,
        None,
    ),
    _choice(
        "master",
        Text("Master function", "Master-Funktion"),
        _MASTER,
        YES_NO,
        None,
    ),
    _choice(
        "master_format",
        Text("Data formate master function", "Datenformat Master-Funktion"),
        _MASTER_FORMAT,
        _DATA_FORMATS,
        None,
        _master,
    ),
    _choice(
        "master_switch",
        Text("Switching value master function", "Schaltwert Master-Funktion"),
        _MASTER_SWITCH,
        ON_OFF,
        None,
        lambda level: _master(level) and not level.get(_MASTER_FORMAT),
    ),
    _spin(
        "master_value",
        Text("Value 'master function' (0..255)", "Wert Master-Funktion (0..255)"),
        _MASTER_VALUE,
        0,
        255,
        visible=lambda level: _master(level) and bool(level.get(_MASTER_FORMAT)),
    ),
    _choice("house", Text("Symbol 'house'", "Symbol 'Haus'"), boolean(7), ON_OFF, None),
    _choice(
        "indoor",
        Text("Symbol 'indoor temperature'", "Symbol 'Innen-Temperatur'"),
        boolean(8),
        ON_OFF,
        None,
    ),
    _choice(
        "outdoor",
        Text("Symbol 'outdoor temperature'", "Symbol 'Außen-Temperatur'"),
        boolean(9),
        ON_OFF,
        None,
    ),
)

# Line of display level 0: the height sets the text length; date and time, or a value.
_TEXT_X = param(4)
_LEVEL_0_FUNCTION = param(5)
_VALUE_X = param(7)
_HEIGHT = param(8)
_NUMBER = param(9)
_TIME_X = param(10)
_DATE_X = param(11)
_BEFORE = param(12)
_AFTER = param(13)
_LINE_TEXT_1 = string(4)
_LINE_TEXT_2 = string(4, 1)
_HEIGHTS = {0: ("einzeilig", WIDTH), 1: ("zweizeilig", 11), 2: ("vierzeilig", 5)}
_LEVEL_0_VALUE, _DATE, _TIME, _DATE_AND_TIME = 1, 2, 3, 4
_LEVEL_0_FUNCTIONS = tuple(
    Choice(value, LINE_FUNCTIONS[index].text)
    for value, index in (
        (0, 0),
        (_LEVEL_0_VALUE, 4),
        (_DATE, 1),
        (_TIME, 2),
        (_DATE_AND_TIME, 3),
    )
)


def _length(line: Element) -> int:
    return _HEIGHTS.get(_integer(line, _HEIGHT), _HEIGHTS[0])[1]


def _set_level_0_function(line: Element, function: int) -> None:
    line.put(_LEVEL_0_FUNCTION, function)
    if function == _LEVEL_0_VALUE:
        line.put(_BEFORE, 3)
        line.put(_AFTER, 1)
    if function in (_DATE, _DATE_AND_TIME):
        line.put(_DATE_X, 1)
    if function == _TIME:
        line.put(_TIME_X, 1)
    if function == _DATE_AND_TIME:
        line.put(_TIME_X, 15)


def _level_0_line_created(line: Element) -> None:
    number = _lowest_free(line, _NUMBER)
    level = line.parent
    arrangement = _ARRANGEMENTS[0 if level is None else _integer(level, _ARRANGEMENT)]
    height, function = arrangement[min(number, len(arrangement)) - 1]
    for slot, value in (
        (_POSITION, number),
        (_NUMBER, number),
        (_TEXT_X, 1),
        (_VALUE_X, 1),
        (_TIME_X, 1),
        (_DATE_X, 1),
        (_BEFORE, 3),
        (_AFTER, 1),
        (_HEIGHT, height),
    ):
        line.put(slot, value)
    length = _length(line)
    line.put(_LINE_TEXT_1, "Zeile"[:length])
    line.put(_LINE_TEXT_2, "Line"[:length])
    _set_level_0_function(line, function)


def _level_0_line_label(line: Element) -> str:
    return f"{line.name} - {_HEIGHTS.get(_integer(line, _HEIGHT), _HEIGHTS[0])[0]}"


def _text_length(line: Element, field: Field) -> Field:
    return replace(field, max_length=_length(line))


def _x_range(line: Element, field: Field) -> Field:
    return replace(field, maximum=Decimal(_length(line)))


def _level_0_functions(line: Element, field: Field) -> Field:
    """Date and time fit a single-height line only."""
    if not _integer(line, _HEIGHT):
        return field
    choices = tuple(c for c in field.choices if c.value != _DATE_AND_TIME)
    return replace(field, choices=choices)


def _renamed(
    text: Slot, length: Callable[[Element], int]
) -> Callable[[Element, str], None]:
    """Copies the new name of a line into its text of language 1."""
    return lambda line, old: line.put(text, line.name[: length(line)])


def _level_0_line_objects(line: Element) -> list[ObjectSpec]:
    if line.get(_LEVEL_0_FUNCTION) != _LEVEL_0_VALUE:
        return []
    value = Text("Value, EIS 5", "Wert, EIS 5")
    return [ObjectSpec(0x13, 9, None, value, _INPUT, -10)]


def _x_field(
    key: str, label: Text, slot: Slot, visible: Callable[[Element], bool] | None
) -> Field:
    return replace(_spin(key, label, slot, 1, WIDTH, visible=visible), adapt=_x_range)


_TEXT_X_LABEL = Text(
    "X-position of text (1..{maximum})", "X-Position des Textes (1..{maximum})"
)(maximum=WIDTH)
_LEVEL_0_LINE_FIELDS = (
    Field(
        "name",
        _SIGNIFICATION,
        Kind.TEXT,
        NAME,
        changed=_renamed(_LINE_TEXT_1, _length),
        renames_objects=True,
    ),
    Field(
        "text_1",
        _TEXT_1,
        Kind.TEXT,
        _LINE_TEXT_1,
        max_length=WIDTH,
        adapt=_text_length,
    ),
    Field(
        "text_2",
        _TEXT_2,
        Kind.TEXT,
        _LINE_TEXT_2,
        max_length=WIDTH,
        adapt=_text_length,
    ),
    _x_field("text_x", _TEXT_X_LABEL, _TEXT_X, None),
    Field(
        "function",
        Text("Line function", "Zeilenfunktion"),
        Kind.CHOICE,
        _LEVEL_0_FUNCTION,
        choices=_LEVEL_0_FUNCTIONS,
        adapt=_level_0_functions,
        changed=lambda line, old: _set_level_0_function(
            line, _integer(line, _LEVEL_0_FUNCTION)
        ),
    ),
    _spin(
        "digits_before",
        Text("Digits before decimal point (1..8)", "Vorkommastellen (1..8)"),
        _BEFORE,
        1,
        8,
        visible=_is(_LEVEL_0_FUNCTION, _LEVEL_0_VALUE),
    ),
    _spin(
        "digits_after",
        Text("Number of digits after decimal point (0..2)", "Nachkommastellen (0..2)"),
        _AFTER,
        0,
        2,
        visible=_is(_LEVEL_0_FUNCTION, _LEVEL_0_VALUE),
    ),
    _x_field(
        "value_x",
        Text(
            "X-position of value (1..{maximum})", "X-Position des Wertes (1..{maximum})"
        )(maximum=WIDTH),
        _VALUE_X,
        _is(_LEVEL_0_FUNCTION, _LEVEL_0_VALUE),
    ),
    _x_field(
        "date_x",
        Text("X-position of date", "X-Position des Datums"),
        _DATE_X,
        _is(_LEVEL_0_FUNCTION, _DATE, _DATE_AND_TIME),
    ),
    _x_field(
        "time_x",
        Text("X-position of time", "X-Position der Uhrzeit"),
        _TIME_X,
        _is(_LEVEL_0_FUNCTION, _TIME, _DATE_AND_TIME),
    ),
)

# Line of display level 1 or 2 with its line function.
_LINE_TEXT_X = param(6)
_SERVICE = boolean(5)
_PROTECTED = boolean(6)


def _line_created(line: Element) -> None:
    # The line number is the lowest free position of the level's lines.
    number = _lowest_free(line, _POSITION)
    level = line.parent
    in_level_2 = (
        level is not None and level.record.record_type == RecordType.DISPLAY_LEVEL_2
    )
    for slot, value in (
        (_POSITION, number),
        (_NUMBER, number),
        (_LINE_TEXT_X, 1),
        (LINE_SELECTABLE, 1),
        (LINE_LEVEL, int(in_level_2)),
        (_LINE_TEXT_1, "Zeile"),
        (_LINE_TEXT_2, "Line"),
    ):
        line.put(slot, value)


def _confirm_function(line: Element, value: str) -> Sequence[Text | str] | None:
    question: list[Text | str] = []
    if line.children(RecordType.DISPLAY_LEVEL_2):
        question.append(DELETE_LEVEL_2)
    if any(
        item.links or item.internal_links
        for item in line.device.objects()
        if item.owner == line.handle
    ):
        question.append(_ASSOCIATIONS)
    return question or None


def _function_changed(line: Element, old: str) -> None:
    """Replaces the function element; the objects of the old one go with it."""
    for child in line.children():
        child.delete()
    device = line.device
    for item in device.objects():
        if item.owner == line.handle:
            device.remove(item.handle)
    line.put(LINE_FUNCTION_HANDLE, create_function(line, _integer(line, LINE_FUNCTION)))


_LINE_FIELDS = (
    Field(
        "name",
        _SIGNIFICATION,
        Kind.TEXT,
        NAME,
        caption=_GENERAL,
        changed=_renamed(_LINE_TEXT_1, lambda line: WIDTH),
        renames_objects=True,
    ),
    Field(
        "text_1", _TEXT_1, Kind.TEXT, _LINE_TEXT_1, caption=_GENERAL, max_length=WIDTH
    ),
    Field(
        "text_2", _TEXT_2, Kind.TEXT, _LINE_TEXT_2, caption=_GENERAL, max_length=WIDTH
    ),
    _spin("text_x", _TEXT_X_LABEL, _LINE_TEXT_X, 1, WIDTH, _GENERAL),
    _choice(
        "service", Text("Service line", "Service-Zeile"), _SERVICE, YES_NO, _GENERAL
    ),
    _choice(
        "password",
        Text("Password protection", "Passwort-Schutz"),
        _PROTECTED,
        YES_NO,
        _GENERAL,
    ),
    Field(
        "function",
        Text("Line function", "Zeilenfunktion"),
        Kind.CHOICE,
        LINE_FUNCTION,
        choices=LINE_FUNCTIONS,
        confirm=_confirm_function,
        changed=_function_changed,
    ),
)

_LINE_RULE = ChildRule(
    RecordType.LINE,
    Text("Line add", "Zeile Hinzufügen"),
    Text("Line delete", "Zeile löschen"),
    LINES,
    Text("Max. number of lines is reached.", "Maximale Anzahl an Zeilen ist erreicht."),
    minimum=1,
    minimum_message=Text(
        "Line is not possible to delete.\nOne line must be present.",
        "Zeile darf nicht gelöscht werden.\nEs muss eine Zeile bestehen bleiben.",
    ),
    confirm=lambda line: (
        (_DELETE_LINE,) if line.children(RecordType.DISPLAY_LEVEL_2) else None
    ),
)


def _level_1_created(level: Element) -> None:
    level.put(_POSITION, 2)
    level.create(RecordType.LINE)


def _level_2_created(level: Element) -> None:
    line = level.parent
    number = 0 if line is None else _integer(line, _NUMBER)
    level.put(NAME, f"Display-Ebene 2-{number}")
    level.put(_POSITION, 1)
    level.create(RecordType.LINE)


CLASSES = (
    ElementClass(
        RecordType.DISPLAY,
        Text("Display", "Display"),
        _DISPLAY_FIELDS,
        chain=5,
        objects=_display_objects,
        created=_display_created,
    ),
    ElementClass(
        RecordType.DISPLAY_LEVEL_0,
        Text("Display level 0", "Display-Ebene 0"),
        _LEVEL_0_FIELDS,
        objects=_master_objects,
        created=_level_0_created,
    ),
    ElementClass(
        RecordType.DISPLAY_LEVEL_0_LINE,
        Text("Line", "Zeile"),
        _LEVEL_0_LINE_FIELDS,
        chain=1,
        objects=_level_0_line_objects,
        created=_level_0_line_created,
        chain_label=_level_0_line_label,
    ),
    ElementClass(
        RecordType.DISPLAY_LEVEL_1,
        Text("Display level 1", "Display-Ebene 1"),
        children=(_LINE_RULE,),
        created=_level_1_created,
    ),
    ElementClass(
        RecordType.DISPLAY_LEVEL_2,
        Text("Display level 2", "Display-Ebene 2"),
        children=(_LINE_RULE,),
        created=_level_2_created,
    ),
    ElementClass(
        RecordType.LINE,
        Text("Line", "Zeile"),
        _LINE_FIELDS,
        chain=1,
        objects=line_objects,
        created=_line_created,
    ),
)
