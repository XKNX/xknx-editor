"""Push buttons and rockers: the rockers of the SmartSensor or of a rocker module with their
blocking and actuation, the keys and rockers and the function of each key and rocker.

A key or rocker keeps its function as a child element of its own class, a part with the role
``function``: the rows of that class belong to the grid of the key or rocker.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from decimal import Decimal
from itertools import chain, count

from xknxeditor.vendor.lkext import RecordType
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
)

__all__ = ["CLASSES", "MESSAGES", "MODULE_RULE"]

# Keys of the SmartSensor and of a rocker module; two keys per rocker.
_KEYS = 8
_MODULES = 6
_ROCKERS = 4
_KEYS_MODE, _ROCKER_MODE = 1, 2
_NOT_BLOCKED, _LIKE_ROCKER = 2, 3

_REMOVE_QUESTION = Text(
    "The following action deletes rockers or keys and connected\n"
    "object associations from the existing project. Continue?",
    "Der folgende Vorgang entfernt Tasten bzw. Wippen und damit verbundene\n"
    "Objekt-Assoziationen aus der bestehenden Projektierung.\n\nFortfahren?",
)
MODULE_RULE = ChildRule(
    RecordType.MODULE_ROCKERS,
    Text("Add pushsensor module", "Tastsensormodul hinzufügen"),
    Text("Delete pushsensor module", "Tastsensormodul löschen"),
    _MODULES,
    Text(
        "Max. number of e2i-modules is reached.\nNo further modules can be added.\n\n"
        "e2i-modules are existing in the device. Further modules can't be administrated. "
        "For inserting new modules, existing ones must be deleted. "
        "Number of existing modules: {count}",
        "Die Maximale Anzahl von e2i-Modulen ist erreicht.\n"
        "Es können keine weiteren Module eingefügt werden.\n\n"
        "In dem Gerät sind schon e2i-Module vorhanden. Weitere Module können nicht verwaltet "
        "werden. Um neue Module einzufügen, müssen erst bestehende Module gelöscht werden. "
        "Anzahl vorhandene Module: {count}",
    )(count=_MODULES),
)
"""The Add/Delete menu entry of rocker modules, for the element that holds them."""
MESSAGES = (
    _REMOVE_QUESTION,
    MODULE_RULE.add,
    MODULE_RULE.delete,
    MODULE_RULE.limit_message,
)

_NO_YES = (YES_NO[1], YES_NO[0])
_OFF_ON = (ON_OFF[1], ON_OFF[0])
_SIGNIFICATION = Text("Signification", "Bezeichnung")
_KEY_DESCRIPTION = Text("Key description", "Tastenbezeichnung")
_NO_FUNCTION = Text("No function", "Keine Funktion")
_SWITCHING = Text("Switching", "Schalten")
_DIMMING = Text("Dimming", "Dimmen")
_SHUTTER = Text("Shutter", "Jalousie")
_MODE_ALTERATION = Text("Mode-alteration", "Betriebsmodus-Umschaltung")
_ROCKER = Text("Rocker", "Wippe")
_ROCKER_N = Text("Rocker {n}", "Wippe {n}")
_ONE_S = Text("1 s", "1 s")
_TWO_S = Text("2 s", "2 s")
_THREE_S = Text("3 s", "3 s")
_TEN_MS = Text("10 ms", "10 ms")
_HUNDRED_MS = Text("100 ms", "100 ms")

# Rockers of the SmartSensor or of a module.
_POSITION = param(1)
_FORMAT = param(3)
_VALUE = param(4)
_DURATION = param(5)
_KEY_COUNT = param(6)
_ALARM = boolean(3)
_SWITCHING_VALUE = boolean(4)
_RESET = boolean(5)
_OPERATION_LED = boolean(6)
# Blocking.
_BLOCKING = param(3)
_LIKE = param(4)
_POLARITY = boolean(3)
# Key or rocker: the handle and number of its function, its own number.
_FUNCTION_HANDLE = param(3)
_FUNCTION = param(4)
_NUMBER = param(5)
# Status of a rocker.
_STATUS_LED = param(3)


def _blocked(r: int) -> Slot:
    return boolean(3 + r)


def _mode(r: int) -> Slot:
    return param(2 + r)


def _int(element: Element, slot: Slot) -> int:
    return int(element.get(slot))


def _when(slot: Slot, *values: int) -> Callable[[Element], bool]:
    return lambda element: _int(element, slot) in values


def _choices(*items: tuple[int, Text]) -> tuple[Choice, ...]:
    return tuple(Choice(value, text) for value, text in items)


def _choice(
    key: str,
    label: Text,
    slot: Slot,
    choices: tuple[Choice, ...],
    visible: Callable[[Element], bool] | None = None,
) -> Field:
    return Field(key, label, Kind.CHOICE, slot, choices=choices, visible=visible)


def _spin(
    key: str,
    label: Text,
    slot: Slot,
    minimum: int,
    maximum: int,
    visible: Callable[[Element], bool] | None = None,
    step: int = 1,
) -> Field:
    return Field(
        key,
        label,
        Kind.INTEGER,
        slot,
        minimum=Decimal(minimum),
        maximum=Decimal(maximum),
        step=Decimal(step),
        visible=visible,
    )


def _defaults(*values: tuple[Slot, int]) -> Callable[[Element], None]:
    def created(element: Element) -> None:
        for slot, value in values:
            element.put(slot, value)

    return created


# Rockers of the SmartSensor or of a module


def _rocker_count(element: Element) -> int:
    """The rockers of the push-button sensor a blocking or actuation element belongs to."""
    unit = element.parent
    return 0 if unit is None else _int(unit, _KEY_COUNT) // 2


def _has_rockers(element: Element) -> bool:
    return 1 <= _rocker_count(element) <= _ROCKERS


def _alarm_on(unit: Element) -> bool:
    return bool(unit.get(_ALARM))


def _rockers_created(unit: Element) -> None:
    unit.put(_POSITION, 2)
    unit.put(_VALUE, 255)
    unit.put(_DURATION, 2)
    unit.put(_KEY_COUNT, _KEYS)
    unit.put(_SWITCHING_VALUE, 1)
    unit.put(_OPERATION_LED, 1)
    unit.create(RecordType.PUSH_BUTTON_DISABLE)
    unit.create(RecordType.PUSH_BUTTON_ACTUATION)


def _confirm_keys(unit: Element, value: str) -> Sequence[Text | str] | None:
    return (_REMOVE_QUESTION,) if int(value) < _int(unit, _KEY_COUNT) else None


def _keys_changed(unit: Element, old: str) -> None:
    before, after = int(old) // 2, _int(unit, _KEY_COUNT) // 2
    for actuation in unit.children(RecordType.PUSH_BUTTON_ACTUATION):
        for r in range(before, after, -1):
            _clear_rocker(actuation, r)
            actuation.put(_mode(r), 0)
        for r in range(before + 1, after + 1):
            actuation.put(_mode(r), _KEYS_MODE)
            _fill_rocker(actuation, r)
    if after < before:
        for blocking in unit.children(RecordType.PUSH_BUTTON_DISABLE):
            for r in range(after + 1, before + 1):
                blocking.put(_blocked(r), 0)
            if _int(blocking, _BLOCKING) == _LIKE_ROCKER:
                blocking.put(_BLOCKING, _NOT_BLOCKED)
            blocking.put(_LIKE, 0)


def _reset_changed(unit: Element, old: str) -> None:
    if unit.get(_RESET) and not _int(unit, _VALUE):
        unit.put(_VALUE, 255)


def _alarm_objects(unit: Element) -> list[ObjectSpec]:
    if not _alarm_on(unit):
        return []
    value = _int(unit, _FORMAT)
    function = (
        Text("Value, EIS 6", "Wert, EIS 6")
        if value
        else Text("Switching, EIS 1", "Schalten, EIS 1")
    )
    name = Text("Alarm message", "Alarmmeldung")
    return [
        ObjectSpec(0x1E, 8 if value else 1, name, function, (1, 1, 0, 1, 0, 0), -1000)
    ]


def _shows_value(reset: int) -> Callable[[Element], bool]:
    return lambda unit: (
        _alarm_on(unit) and _int(unit, _FORMAT) == 1 and _int(unit, _RESET) == reset
    )


_NAME_FIELD = Field("name", _SIGNIFICATION, Kind.TEXT, NAME)
_DURATION_FIELD = _choice(
    "display_duration",
    Text(
        "Length of operation display illumination", "Leuchtdauer der Betätigungsanzeige"
    ),
    _DURATION,
    _choices((0, _ONE_S), (1, _TWO_S), (2, _THREE_S)),
)
_MODULE_FIELDS = (
    _NAME_FIELD,
    Field(
        "rockers",
        Text("Number of rockers", "Wippenanzahl"),
        Kind.CHOICE,
        _KEY_COUNT,
        choices=_choices((2, Text("1", "1")), (4, Text("2", "2")), (8, Text("4", "4"))),
        confirm=_confirm_keys,
        changed=_keys_changed,
    ),
    _choice(
        "alarm",
        Text(
            "Alarm function after pulling off the user module",
            "Alarmfunktion nach Abziehen des Anwendermoduls",
        ),
        _ALARM,
        _choices(
            (0, Text("Disabled", "Gesperrt")), (1, Text("Enabled", "Freigegeben"))
        ),
    ),
    Field(
        "data_format",
        Text("Data formate", "Datenformat"),
        Kind.CHOICE,
        _FORMAT,
        choices=_choices(
            (0, Text("Switching telegram, 1 bit", "Schalttelegramm, 1 Bit")),
            (1, Text("Value telegram, 1 byte, EIS 6", "Wertetelegramm, 1 Byte, EIS 6")),
        ),
        visible=_alarm_on,
    ),
    _choice(
        "switching_value",
        Text("Switching value", "Schaltwert"),
        _SWITCHING_VALUE,
        _OFF_ON,
        lambda unit: _alarm_on(unit) and _int(unit, _FORMAT) == 0,
    ),
    _spin(
        "value",
        Text("Value (0..255)", "Wert (0..255)"),
        _VALUE,
        0,
        255,
        _shows_value(0),
    ),
    _spin(
        "nonzero_value",
        Text("Value (1..255)", "Wert (1..255)"),
        _VALUE,
        1,
        255,
        _shows_value(1),
    ),
    Field(
        "reset_value",
        Text("Reset value", "Wert zurücksetzen"),
        Kind.CHOICE,
        _RESET,
        choices=_NO_YES,
        visible=_alarm_on,
        changed=_reset_changed,
    ),
    _choice(
        "operation_led", Text("Operation LED", "Betriebs-LED"), _OPERATION_LED, _OFF_ON
    ),
    _DURATION_FIELD,
)


# Blocking


def _blocking_objects(blocking: Element) -> list[ObjectSpec]:
    if _int(blocking, _BLOCKING) == _NOT_BLOCKED:
        return []
    return [
        ObjectSpec(
            0x19,
            1,
            Text("Pushbutton sensor", "Tastsensor"),
            Text("Blocking, EIS 1", "Sperren, EIS 1"),
            (0, 1, 0, 1, 0, 0),
            -7900,
        )
    ]


def _rocker_blocked_visible(r: int) -> Callable[[Element], bool]:
    return lambda blocking: (
        _has_rockers(blocking)
        and _int(blocking, _BLOCKING) == 0
        and _rocker_count(blocking) >= r
    )


_BLOCKING_FIELDS = (
    _choice(
        "blocking",
        Text("Blocking performance", "Sperrverhalten"),
        _BLOCKING,
        _choices(
            (0, Text("Single rocker blocked", "Einzelne Wippe gesperrt")),
            (1, Text("Push-button sensor blocked", "Tastsensor gesperrt")),
            (2, Text("Push-button sensor not blocked", "Tastsensor nicht gesperrt")),
        ),
        _has_rockers,
    ),
    *(
        _choice(
            f"rocker_{r}_blocked",
            Text("Rocker {n} blocked?", "Wippe {n} gesperrt?")(n=r),
            _blocked(r),
            _NO_YES,
            _rocker_blocked_visible(r),
        )
        for r in range(1, _ROCKERS + 1)
    ),
    _choice(
        "like_rocker",
        Text("Performance like rocker", "Verhalten wie Wippe"),
        _LIKE,
        tuple(Choice(r - 1, _ROCKER_N(n=r)) for r in range(1, _ROCKERS + 1)),
        lambda blocking: _has_rockers(blocking) and _int(blocking, _BLOCKING) == 3,
    ),
    _choice(
        "polarity",
        Text("Polarity blocking object", "Polarität Sperrobjekt"),
        _POLARITY,
        _choices(
            (0, Text("Inverted (blocking = 0)", "Invertiert (Sperren = 0)")),
            (1, Text("Not inverted (blocking = 1)", "Nicht invertiert (Sperren = 1)")),
        ),
        lambda blocking: (
            _has_rockers(blocking) and _int(blocking, _BLOCKING) != _NOT_BLOCKED
        ),
    ),
)


# Actuation: per rocker two keys, one rocker or nothing


def _actuation_created(actuation: Element) -> None:
    actuation.put(_POSITION, 2)
    for r in range(1, _ROCKERS + 1):
        actuation.put(_mode(r), _KEYS_MODE)
    for r in range(1, _rocker_count(actuation) + 1):
        _fill_rocker(actuation, r)


def _clear_rocker(actuation: Element, r: int) -> None:
    for child in actuation.children():
        record_type = child.record.record_type
        number = _int(child, _NUMBER)
        if (record_type == RecordType.BUTTON and (number + 1) // 2 == r) or (
            record_type == RecordType.ROCKER and number == r
        ):
            child.delete()


def _fill_rocker(actuation: Element, r: int) -> None:
    mode = _int(actuation, _mode(r))
    if mode == _KEYS_MODE:
        actuation.create(RecordType.BUTTON)
        actuation.create(RecordType.BUTTON)
    elif mode == _ROCKER_MODE:
        actuation.create(RecordType.ROCKER)


def _mode_changed(r: int) -> Callable[[Element, str], None]:
    def changed(actuation: Element, old: str) -> None:
        _clear_rocker(actuation, r)
        _fill_rocker(actuation, r)

    return changed


def _mode_visible(r: int) -> Callable[[Element], bool]:
    return lambda actuation: _has_rockers(actuation) and _rocker_count(actuation) >= r


_MODES = _choices(
    (0, Text("Without function", "Ohne Funktion")),
    (_KEYS_MODE, Text("Keys", "Tasten")),
    (_ROCKER_MODE, _ROCKER),
)
_ACTUATION_FIELDS = tuple(
    Field(
        f"rocker_{r}",
        Text(
            "Rocker {n}: rocker or key function",
            "Wippe {n}: Wippen- oder Tastenfunktion",
        )(n=r),
        Kind.CHOICE,
        _mode(r),
        choices=_MODES,
        visible=_mode_visible(r),
        changed=_mode_changed(r),
    )
    for r in range(1, _ROCKERS + 1)
)


# Keys and rockers


def _free_number(element: Element, preferred: Iterable[int]) -> int:
    """The first number of ``preferred`` that no sibling of the same type has."""
    parent = element.parent
    taken = set[int]()
    if parent is not None:
        taken = {
            _int(other, _NUMBER)
            for other in parent.children(element.record.record_type)
            if other.handle != element.handle
        }
    return next(n for n in chain(preferred, count(1)) if n not in taken)


def _rockers_in(actuation: Element | None, mode: int) -> list[int]:
    if actuation is None:
        return []
    return [r for r in range(1, _ROCKERS + 1) if _int(actuation, _mode(r)) == mode]


def _function(container: Element) -> Element | None:
    return next(
        (
            child
            for child in container.children()
            if child.record.record_type in _FUNCTION_TYPES
        ),
        None,
    )


def _set_function(container: Element, record_type: int) -> None:
    function = _function(container)
    if function is not None:
        function.delete()
    container.create(record_type)


def _function_changed(types: Mapping[int, int]) -> Callable[[Element, str], None]:
    return lambda container, old: _set_function(
        container, types[_int(container, _FUNCTION)]
    )


def _refresh_function(container: Element) -> None:
    function = _function(container)
    if function is not None:
        container.put(_FUNCTION_HANDLE, function.handle)


def _key_created(key: Element) -> None:
    rockers = _rockers_in(key.parent, _KEYS_MODE)
    number = _free_number(key, (k for r in rockers for k in (2 * r - 1, 2 * r)))
    key.put(NAME, f"{_KEY.de} {number}")
    key.put(_POSITION, number)
    key.put(_NUMBER, number)
    key.put(_FUNCTION, 1)
    _set_function(key, RecordType.BUTTON_SWITCH)


def _rocker_created(rocker: Element) -> None:
    number = _free_number(rocker, _rockers_in(rocker.parent, _ROCKER_MODE))
    rocker.put(NAME, f"{_ROCKER.de} {number}")
    rocker.put(_POSITION, 2 * number - 1)
    rocker.put(_NUMBER, number)
    rocker.put(_FUNCTION, 1)
    _set_function(rocker, RecordType.ROCKER_SWITCH)
    rocker.create(RecordType.ROCKER_STATUS)


def _kept(container: Element) -> list[ObjectSpec]:
    """The objects a container keeps while its function cannot create objects."""
    device = container.device
    return [
        ObjectSpec(
            device.record(item.handle).params[8],
            item.object_type,
            None,
            Text(item.function, item.function),
            (0, 0, 0, 0, 0, 0),
            0,
        )
        for item in device.objects()
        if item.owner == container.handle
    ]


def _container_objects(
    name: Text, specs: Mapping[int, Sequence[ObjectSpec]]
) -> Callable[[Element], Sequence[ObjectSpec]]:
    def objects(container: Element) -> Sequence[ObjectSpec]:
        function = _function(container)
        if function is None:
            return []
        found = specs.get(function.record.record_type)
        if found is None:
            return _kept(container)
        named = name(n=_int(container, _NUMBER))
        return [replace(spec, name=named) for spec in found]

    return objects


def _object(
    ident: int, object_type: int, function: Text, writable: bool, order: int
) -> ObjectSpec:
    flags = (1, 1, 0, 1, 0, 0) if writable else (1, 1, 0, 0, 0, 0)
    return ObjectSpec(ident, object_type, None, function, flags, order)


_SWITCHING_EIS_1 = Text("Switching, EIS 1", "Schalten, EIS 1")
_STATUS_OBJECT = ObjectSpec(
    0x20, 1, None, Text("Status", "Status"), (0, 1, 0, 1, 0, 0), -100
)
_SWITCH_OBJECTS = (_object(3, 1, _SWITCHING_EIS_1, True, -1100),)
_DIM_OBJECTS = (
    _object(0x1F, 1, _SWITCHING_EIS_1, True, -1000),
    _object(8, 4, _DIMMING, False, -900),
)
_BLIND_OBJECTS = (
    _object(0x0B, 1, Text("Step mode", "Kurzzeitbetrieb"), False, -800),
    _object(0x0C, 1, Text("Move mode", "Langzeitbetrieb"), True, -700),
)
_KEY_OBJECTS: dict[int, Sequence[ObjectSpec]] = {
    RecordType.BUTTON_NONE: (_STATUS_OBJECT,),
    RecordType.BUTTON_SWITCH: _SWITCH_OBJECTS,
    RecordType.BUTTON_DIM: _DIM_OBJECTS,
    RecordType.BUTTON_BLIND: _BLIND_OBJECTS,
    RecordType.BUTTON_SCENE_EXTENSION: (
        _object(
            0x14, 8, Text("Lightscene extension", "Lichtszenennebenstelle"), False, -500
        ),
    ),
    RecordType.BUTTON_VALUE: (
        _object(9, 8, Text("Dimming value transmitter", "Dimmwertgeber"), False, -600),
    ),
    RecordType.BUTTON_CONTROLLER: (
        _object(
            0x4E,
            8,
            Text("Operation mode alteration", "Betriebsmodusumsch."),
            False,
            -100,
        ),
    ),
}
_ROCKER_OBJECTS: dict[int, Sequence[ObjectSpec]] = {
    RecordType.ROCKER_NONE: (),
    RecordType.ROCKER_SWITCH: _SWITCH_OBJECTS,
    RecordType.ROCKER_DIM: _DIM_OBJECTS,
    RecordType.ROCKER_BLIND: _BLIND_OBJECTS,
    RecordType.ROCKER_CONTROLLER: (),
}

_KEY = Text("Key", "Taste")
_KEY_TYPES = {
    0: RecordType.BUTTON_NONE,
    1: RecordType.BUTTON_SWITCH,
    2: RecordType.BUTTON_DIM,
    3: RecordType.BUTTON_BLIND,
    4: RecordType.BUTTON_SCENE_EXTENSION,
    5: RecordType.BUTTON_VALUE,
    7: RecordType.BUTTON_CONTROLLER,
}
_ROCKER_TYPES = {
    0: RecordType.ROCKER_NONE,
    1: RecordType.ROCKER_SWITCH,
    2: RecordType.ROCKER_DIM,
    3: RecordType.ROCKER_BLIND,
}
_FUNCTION_TYPES = frozenset(
    {
        *range(RecordType.BUTTON_NONE, RecordType.BUTTON_CONTROLLER + 1),
        *range(RecordType.ROCKER_NONE, RecordType.ROCKER_UNIVERSAL_VALUE + 1),
    }
)


_NOT_OFFERED = {
    RecordType.BUTTON_ANALOG_VALUE: Text("Analog value transmitter", "Analogwertgeber"),
    RecordType.ROCKER_CONTROLLER: _MODE_ALTERATION,
    RecordType.ROCKER_UNIVERSAL_VALUE: Text(
        "Universal value transmitter", "Universalwertgeber"
    ),
}


def _with_current_function(container: Element, field: Field) -> Field:
    """A function that cannot be chosen is among the choices of the key or rocker that has
    it, so its row names it."""
    function = _function(container)
    value = _int(container, _FUNCTION)
    if function is None or value in {choice.value for choice in field.choices}:
        return field
    name = _NOT_OFFERED.get(RecordType(function.record.record_type))
    if name is None:
        return field
    return replace(field, choices=(*field.choices, Choice(value, name)))


def _container_fields(
    label: Text, choices: tuple[Choice, ...], types: Mapping[int, int]
) -> tuple[Field, ...]:
    return (
        Field("name", _KEY_DESCRIPTION, Kind.TEXT, NAME),
        Field(
            "function",
            label,
            Kind.CHOICE,
            _FUNCTION,
            choices=choices,
            adapt=_with_current_function,
            changed=_function_changed(types),
        ),
    )


_SWITCHING_KEYING = Text("Switching/keying", "Schalten/Tasten")
_VALUE_TRANSMITTER = Text("Value transmitter", "Wertgeber")
_SCENE_EXTENSION = Text("Light scene extension", "Lichtszenennebenstelle")
_KEY_FIELDS = _container_fields(
    Text("Function of the key", "Funktion der Taste"),
    _choices(
        (0, _NO_FUNCTION),
        (1, _SWITCHING_KEYING),
        (2, _DIMMING),
        (3, _SHUTTER),
        (5, _VALUE_TRANSMITTER),
        (4, _SCENE_EXTENSION),
        (7, _MODE_ALTERATION),
    ),
    _KEY_TYPES,
)
_ROCKER_FIELDS = _container_fields(
    Text("Function of the rocker", "Funktion der Wippe"),
    _choices((0, _NO_FUNCTION), (1, _SWITCHING), (2, _DIMMING), (3, _SHUTTER)),
    _ROCKER_TYPES,
)


def _status_objects(status: Element) -> list[ObjectSpec]:
    rocker = status.parent
    number = 0 if rocker is None else _int(rocker, _NUMBER)
    if number <= 0 or _int(status, _STATUS_LED) in (6, 7):
        return []
    return [replace(_STATUS_OBJECT, name=_ROCKER_N(n=number))]


_STATUS_FIELDS = (
    _choice(
        "status_led",
        Text("Show status object via", "Statusobjekt anzeigen über"),
        _STATUS_LED,
        _choices(
            (0, Text("Left and right status-LED", "Linke und rechte Status-LED")),
            (1, Text("Left status-LED", "Linke Status-LED")),
            (2, Text("Right status-LED", "Rechte Status-LED")),
            (
                3,
                Text(
                    "Inverted left and right status-LED",
                    "Invertierte linke und rechte Status-LED",
                ),
            ),
            (4, Text("Inverted left status-LED", "Invertierte linke Status-LED")),
            (5, Text("Inverted right status-LED", "Invertierte rechte Status-LED")),
            (6, Text("Left and right LED always ON", "Linke und rechte LED immer EIN")),
            (
                7,
                Text("Left and right LED always OFF", "Linke und rechte LED immer AUS"),
            ),
        ),
    ),
)


# Functions of keys and rockers

_LED_TEXTS = {
    0: Text("Always OFF", "Immer AUS"),
    1: Text("Always ON", "Immer EIN"),
    2: Text("Status display (switching object)", "Statusanzeige (Schaltobjekt)"),
    3: Text(
        "Inverted status display (switching object)",
        "Invertierte Statusanzeige (Schaltobjekt)",
    ),
    4: Text("Operation display", "Betätigungsanzeige"),
}


def _led(slot: Slot, *values: int) -> Field:
    return _choice(
        "status_led",
        Text("Function of the status-LED", "Funktion der Status-LED"),
        slot,
        tuple(Choice(value, _LED_TEXTS[value]) for value in values),
    )


_COMMANDS = _choices(
    (0, _NO_FUNCTION),
    (1, Text("ON", "EIN")),
    (2, Text("TOGGLE", "UM")),
    (3, Text("OFF", "AUS")),
)
_PERCENT = _choices(
    (0, Text("1.5 %", "1,5 %")),
    (1, Text("3%", "3%")),
    (2, Text("6%", "6%")),
    (3, Text("12.5 %", "12,5 %")),
    (4, Text("25%", "25%")),
    (5, Text("50%", "50%")),
    (6, Text("100%", "100%")),
)
_DIM_INTERVALS = _choices(
    (0, Text("200 ms", "200 ms")),
    (1, Text("300 ms", "300 ms")),
    (2, Text("400 ms", "400 ms")),
    (3, Text("500 ms", "500 ms")),
    (4, Text("750 ms", "750 ms")),
    (5, _ONE_S),
    (6, _TWO_S),
)
_TIME_BASES = _choices((0, _TEN_MS), (1, _HUNDRED_MS), (4, _ONE_S))
_CONCEPTS = _choices(
    (0, Text("Move-step", "Move-Step")), (1, Text("Step-Move-step", "Step-Move-Step"))
)
_ADJUSTMENT = _choices(
    (0, Text("Blocked", "Gesperrt")), (1, Text("Released", "Freigegeben"))
)
_INTERVALS = _choices(
    (0, Text("0.5 s", "0,5 s")), (1, _ONE_S), (2, _TWO_S), (3, _THREE_S)
)
_INCREASE = Text("Increase brightness by", "Heller dimmen um")
_REDUCE = Text("Reduce brightness by", "Dunkler dimmen um")
_STOP = Text("Send stop telegram", "Stoptelegramm senden")
_DIM_BASE = Text(
    "Time between switching and dimming, basis",
    "Zeit zwischen Schalten und Dimmen, Basis",
)
_DIM_FACTOR = Text(
    "Time between switching and dimming, factor (1..255)",
    "Zeit zwischen Schalten und Dimmen, Faktor (1..255)",
)
_REPETITION = Text("Telegram repetition", "Telegrammwiederholung")
_DIM_INTERVAL = Text(
    "Time between two dimming telegrams", "Zeit zwischen zwei Dimmtelegrammen"
)
_CONCEPT = Text(
    "Operation concept (sequence of telegrams)", "Bedienkonzept (Telegrammfolge)"
)
_LONG_BASE = Text(
    "Time between short- and long-time operation, basis",
    "Zeit zwischen Kurz- und Langzeitbetrieb, Basis",
)
_LONG_FACTOR = Text(
    "Time between short- and long-time operation, factor (1..255)",
    "Zeit zwischen Kurz- und Langzeitbetrieb, Faktor (1..255)",
)
_SLAT_BASE = Text("Lamella adjustment time, basis", "Lamellenverstellzeit, Basis")
_SLAT_FACTOR = Text(
    "Lamella adjustment time, factor (1..255)", "Lamellenverstellzeit, Faktor (1..255)"
)
_LONG_PRESS = Text(
    "Adjustment of values by long pressing of a key",
    "Werteverstellung über langen Tastendruck",
)
_INTERVAL = Text("Time between two telegrams", "Zeit zwischen zwei Telegrammen")
_ROCKER_COMMAND = Text("Command on pressing a rocker", "Befehl beim Drücken der Wippe")
_SINGLE_SURFACE = Text(
    "Permit single-surface operation", "Einflächenbedienung zulassen"
)


def _dim_fields(
    stop: Slot, base: Slot, factor: Slot, repetition: Slot, interval: Slot
) -> tuple[Field, ...]:
    return (
        _choice("stop_telegram", _STOP, stop, _NO_YES),
        _choice("dimming_base", _DIM_BASE, base, _choices((0, _HUNDRED_MS))),
        _spin("dimming_factor", _DIM_FACTOR, factor, 1, 255),
        _choice("repetition", _REPETITION, repetition, _NO_YES),
        _choice(
            "repetition_interval",
            _DIM_INTERVAL,
            interval,
            _DIM_INTERVALS,
            _when(repetition, 1),
        ),
    )


_KEY_DIM_COMMAND = param(5)
_KEY_DIM = (
    _led(param(6), 0, 1, 2, 3, 4),
    _choice(
        "command",
        Text(
            "Command on pressing the key, key function",
            "Befehl beim Drücken der Taste, Tastenfunktion",
        ),
        _KEY_DIM_COMMAND,
        _choices(
            (0, Text("Darker (OFF)", "Dunkler (AUS)")),
            (1, Text("Brighter (ON)", "Heller (EIN)")),
            (2, Text("Brighter / darker (TOGGLE)", "Heller / Dunkler (UM)")),
        ),
    ),
    _choice("brighter", _INCREASE, param(7), _PERCENT, _when(_KEY_DIM_COMMAND, 1, 2)),
    _choice("darker", _REDUCE, param(8), _PERCENT, _when(_KEY_DIM_COMMAND, 0, 2)),
    *_dim_fields(param(4), param(9), param(10), param(3), param(11)),
)

_KEY_BLIND_CONCEPT = param(3)
_KEY_BLIND = (
    _led(param(5), 0, 1, 4),
    _choice("concept", _CONCEPT, _KEY_BLIND_CONCEPT, _CONCEPTS),
    _choice(
        "long_base", _LONG_BASE, param(8), _TIME_BASES, _when(_KEY_BLIND_CONCEPT, 1)
    ),
    _spin("long_factor", _LONG_FACTOR, param(9), 1, 255, _when(_KEY_BLIND_CONCEPT, 1)),
    _choice(
        "direction",
        Text("Key function shutter", "Jalousie Tastenfunktion"),
        param(4),
        _choices((0, Text("DOWN", "AB")), (1, Text("UP", "AUF"))),
    ),
    _choice("slat_base", _SLAT_BASE, param(6), _TIME_BASES),
    _spin("slat_factor", _SLAT_FACTOR, param(7), 1, 255),
)

_KEY_VALUE_ADJUSTMENT = param(3)
_KEY_VALUE = (
    _led(param(5), 0, 1, 4),
    _spin("value", Text("Value (0..255)", "Wert (0..255)"), param(8), 0, 255),
    _choice("adjustment", _LONG_PRESS, _KEY_VALUE_ADJUSTMENT, _ADJUSTMENT),
    _choice(
        "interval", _INTERVAL, param(6), _INTERVALS, _when(_KEY_VALUE_ADJUSTMENT, 1)
    ),
    _spin(
        "step",
        Text("Step width (1..10)", "Schrittweite (1..10)"),
        param(7),
        1,
        10,
        _when(_KEY_VALUE_ADJUSTMENT, 1),
    ),
)

_ANALOG_FUNCTION = param(4)
_ANALOG_ADJUSTMENT = param(3)
_KEY_ANALOG = (
    _led(param(5), 0, 1, 2, 3),
    Field(
        "function_as",
        Text("Function as", "Funktion als"),
        Kind.CHOICE,
        _ANALOG_FUNCTION,
        choices=_choices(
            (0, Text("Temperature value, EIS 5", "Temperaturwertgeber, EIS 5")),
            (
                1,
                Text(
                    "Brightness value transmitter (EIS 5)",
                    "Helligkeitswertgeber (EIS 5)",
                ),
            ),
            (2, Text("Value, EIS 10", "Wertgeber, Eis10")),
        ),
        editable=lambda function: False,
    ),
    _spin(
        "temperature",
        Text("Temperature value (0..40) * 1°C", "Temperaturwert (0..40) * 1°C"),
        param(10),
        0,
        40,
        _when(_ANALOG_FUNCTION, 0),
    ),
    _spin(
        "brightness",
        Text(
            "Brightness value (0..1500) * 1 Lux, in 50 Lux steps",
            "Helligkeitswert (0..1500) * 1 Lux, in 50 Lux Schritten",
        ),
        param(8),
        0,
        1500,
        _when(_ANALOG_FUNCTION, 1),
        step=50,
    ),
    _spin(
        "value",
        Text("value (0..65535)", "Wert (0..65535)"),
        param(12),
        0,
        65535,
        _when(_ANALOG_FUNCTION, 2),
    ),
    _choice("adjustment", _LONG_PRESS, _ANALOG_ADJUSTMENT, _ADJUSTMENT),
    _choice("interval", _INTERVAL, param(6), _INTERVALS, _when(_ANALOG_ADJUSTMENT, 1)),
    _choice(
        "steps",
        Text("Steps", "Schrittweite"),
        param(11),
        tuple(
            Choice(index, Text(str(step), str(step)))
            for index, step in enumerate(
                (1, 2, 5, 10, 20, 50, 75, 100, 200, 500, 750, 1000)
            )
        ),
        lambda function: (
            _int(function, _ANALOG_FUNCTION) == 2
            and _int(function, _ANALOG_ADJUSTMENT) == 1
        ),
    ),
)

_ROCKER_DIM_COMMAND = param(5)
_ROCKER_DIM = (
    _choice(
        "command",
        _ROCKER_COMMAND,
        _ROCKER_DIM_COMMAND,
        _choices(
            (
                0,
                Text(
                    "Left brighter (ON) / right darker (OFF)",
                    "Links Heller (EIN) / Rechts Dunkler (AUS)",
                ),
            ),
            (
                1,
                Text(
                    "Left darker (OFF) / right brighter (ON)",
                    "Links Dunkler (AUS) / Rechts Heller (EIN)",
                ),
            ),
            (2, Text("Left TOGGLE / right TOGGLE", "Links UM / Rechts UM")),
        ),
    ),
    _choice(
        "single_surface",
        _SINGLE_SURFACE,
        boolean(3),
        _NO_YES,
        _when(_ROCKER_DIM_COMMAND, 2),
    ),
    _choice("brighter", _INCREASE, param(6), _PERCENT),
    _choice("darker", _REDUCE, param(7), _PERCENT),
    *_dim_fields(param(4), param(8), param(9), param(3), param(10)),
)

_ROCKER_SWITCH_COMMAND = param(3)
_ROCKER_BLIND_CONCEPT = param(3)
_ROCKER_BLIND_COMMAND = param(6)
_ROCKER_BLIND = (
    _choice("concept", _CONCEPT, _ROCKER_BLIND_CONCEPT, _CONCEPTS),
    _choice(
        "long_base",
        _LONG_BASE,
        param(4),
        _choices((1, _TEN_MS), (1, _HUNDRED_MS), (4, _ONE_S)),
        _when(_ROCKER_BLIND_CONCEPT, 1),
    ),
    _spin(
        "long_factor", _LONG_FACTOR, param(5), 0, 255, _when(_ROCKER_BLIND_CONCEPT, 1)
    ),
    _choice(
        "command",
        _ROCKER_COMMAND,
        _ROCKER_BLIND_COMMAND,
        _choices(
            (
                0,
                Text(
                    "Left shutter UP / right shutter DOWN",
                    "Links Jalousie AUF / Rechts Jalousie AB",
                ),
            ),
            (
                1,
                Text(
                    "Left shutter DOWN / right shutter UP",
                    "Links Jalousie AB / Rechts Jalousie AUF",
                ),
            ),
        ),
    ),
    _choice(
        "single_surface",
        _SINGLE_SURFACE,
        boolean(3),
        _NO_YES,
        _when(_ROCKER_BLIND_COMMAND, 2),
    ),
    _choice("slat_base", _SLAT_BASE, param(7), _TIME_BASES),
    _spin("slat_factor", _SLAT_FACTOR, param(8), 0, 255),
)

_ROCKER_UNIVERSAL = (
    _choice(
        "left_direction",
        Text("Operation leftbutton", "Wirkungssinn linke Taste"),
        param(3),
        _choices(
            (
                0,
                Text(
                    "Running from start to destination (right button reverse)",
                    "Vom Start- zum Zielwert laufen (rechte Taste entgegengesetzt)",
                ),
            ),
            (
                1,
                Text(
                    "Running from destination- to start-value",
                    "Vom Ziel- zum Startwert laufen",
                ),
            ),
        ),
    ),
    _choice(
        "reaction",
        Text("Reaction on push", "Reaktion auf Tastendruck"),
        param(4),
        _choices(
            (0, Text("Start/stop runthrough", "Durchlauf starten bzw. stoppen")),
            (
                1,
                Text(
                    "Run through as long as button pressed",
                    "Durchlauf, solange Taste gedrückt",
                ),
            ),
        ),
    ),
    _spin(
        "step_count",
        Text(
            "Number of steps (per partition) (1..15)",
            "Anzahl der Stufen (je Teilbereich) (1..15)",
        ),
        param(5),
        1,
        15,
    ),
    _choice(
        "run_base",
        Text("Time base for run through", "Zeitbasis für Durchlauf"),
        param(6),
        _choices(
            (0, Text("about 0,5s", "ca. 0,5 s")),
            (1, Text("about 1s", "ca. 1 s")),
            (2, Text("about 2s", "ca. 2 s")),
            (3, Text("about 3s", "ca. 3 s")),
            (4, Text("about 5s", "ca. 5 s")),
        ),
    ),
    _spin(
        "factor_1",
        Text(
            "Time factor for partition 1 (1..255)",
            "Zeitfaktor für Teilbereich 1 (1..255)",
        ),
        param(7),
        1,
        255,
    ),
    _spin(
        "factor_2",
        Text(
            "Time factor for partition 2 (1..255)",
            "Zeitfaktor für Teilbereich 2 (1..255)",
        ),
        param(8),
        1,
        255,
    ),
    _spin(
        "start", Text("Start value (0..253)", "Startwert (0..253)"), param(9), 0, 253
    ),
    _spin(
        "support",
        Text("Support value (1..254)", "Stützwert (1..254)"),
        param(10),
        1,
        254,
    ),
    _spin(
        "destination",
        Text("Destination value (2..255)", "Zielwert (2..255)"),
        param(11),
        2,
        255,
    ),
)

_FUNCTION_CLASSES = tuple(
    replace(cls, role="function")
    for cls in (
        ElementClass(
            RecordType.BUTTON_NONE,
            _NO_FUNCTION,
            (_led(param(3), 0, 1, 2, 3),),
            created=_defaults((param(3), 2)),
        ),
        ElementClass(
            RecordType.BUTTON_SWITCH,
            _SWITCHING_KEYING,
            (
                _led(param(5), 0, 1, 2, 3, 4),
                _choice(
                    "press",
                    Text(
                        "Command on pressing the key", "Befehl beim Drücken der Taste"
                    ),
                    param(3),
                    _COMMANDS,
                ),
                _choice(
                    "release",
                    Text(
                        "Command on releasing the key",
                        "Befehl beim Loslassen der Taste",
                    ),
                    param(4),
                    _COMMANDS,
                ),
            ),
            created=_defaults((param(5), 4), (param(3), 2), (param(4), 0)),
        ),
        ElementClass(
            RecordType.BUTTON_DIM,
            _DIMMING,
            _KEY_DIM,
            created=_defaults(
                (param(6), 4),
                (param(5), 2),
                (param(7), 6),
                (param(8), 6),
                (param(4), 1),
                (param(9), 0),
                (param(10), 4),
                (param(3), 0),
                (param(11), 0),
            ),
        ),
        ElementClass(
            RecordType.BUTTON_BLIND,
            _SHUTTER,
            _KEY_BLIND,
            created=_defaults(
                (param(5), 4),
                (param(3), 1),
                (param(8), 1),
                (param(9), 3),
                (param(4), 1),
                (param(6), 1),
                (param(7), 6),
            ),
        ),
        ElementClass(
            RecordType.BUTTON_SCENE_EXTENSION,
            _SCENE_EXTENSION,
            (
                _led(param(4), 0, 1, 4),
                _spin(
                    "scene",
                    Text("Light scene (1..64)", "Lichtszene (1..64)"),
                    param(5),
                    1,
                    64,
                ),
                _choice(
                    "memory",
                    Text("Memory function", "Speicherfunktion"),
                    boolean(3),
                    _NO_YES,
                ),
            ),
            created=_defaults((param(4), 4), (param(5), 1)),
        ),
        ElementClass(
            RecordType.BUTTON_VALUE,
            _VALUE_TRANSMITTER,
            _KEY_VALUE,
            created=_defaults(
                (param(5), 4),
                (param(8), 255),
                (param(3), 0),
                (param(6), 1),
                (param(7), 10),
            ),
        ),
        ElementClass(
            RecordType.BUTTON_ANALOG_VALUE,
            _NOT_OFFERED[RecordType.BUTTON_ANALOG_VALUE],
            _KEY_ANALOG,
        ),
        ElementClass(
            RecordType.BUTTON_CONTROLLER,
            _MODE_ALTERATION,
            (
                _led(param(3), 0, 1, 4),
                _choice(
                    "mode",
                    Text("Operation mode", "Betriebsmodus"),
                    param(5),
                    _choices(
                        (0, Text("Comfort operation", "Komfortbetrieb")),
                        (1, Text("Standby-operation", "Standby-Betrieb")),
                        (2, Text("Night mode", "Nachtbetrieb")),
                        (
                            3,
                            Text(
                                "Frost-/Heat protection mode",
                                "Frost-/Hitzeschutzbetrieb",
                            ),
                        ),
                    ),
                ),
            ),
            created=_defaults((param(3), 4), (param(5), 0)),
        ),
        ElementClass(RecordType.ROCKER_NONE, _NO_FUNCTION),
        ElementClass(
            RecordType.ROCKER_SWITCH,
            _SWITCHING,
            (
                _choice(
                    "command",
                    _ROCKER_COMMAND,
                    _ROCKER_SWITCH_COMMAND,
                    _choices(
                        (0, Text("Left --- / right ---", "Links --- / Rechts ---")),
                        (1, Text("Left OFF / right ON", "Links AUS / Rechts EIN")),
                        (2, Text("Left ON / right OFF", "Links EIN / Rechts AUS")),
                        (3, Text("Left TOGGLE / right TOGGLE", "Links UM / Rechts UM")),
                    ),
                ),
                _choice(
                    "single_surface",
                    _SINGLE_SURFACE,
                    boolean(3),
                    _NO_YES,
                    _when(_ROCKER_SWITCH_COMMAND, 3),
                ),
            ),
            created=_defaults((param(3), 2)),
        ),
        ElementClass(
            RecordType.ROCKER_DIM,
            _DIMMING,
            _ROCKER_DIM,
            created=_defaults(
                (param(5), 0),
                (param(4), 1),
                (param(7), 6),
                (param(6), 6),
                (param(8), 0),
                (param(9), 4),
                (param(3), 0),
                (param(10), 0),
            ),
        ),
        ElementClass(
            RecordType.ROCKER_BLIND,
            _SHUTTER,
            _ROCKER_BLIND,
            created=_defaults(
                (param(3), 1),
                (param(4), 1),
                (param(5), 3),
                (param(6), 0),
                (param(7), 1),
                (param(8), 6),
            ),
        ),
        ElementClass(
            RecordType.ROCKER_CONTROLLER,
            _MODE_ALTERATION,
            (
                _choice(
                    "command",
                    _ROCKER_COMMAND,
                    param(3),
                    _choices(
                        (
                            0,
                            Text(
                                "Switch over between the operation modes convenience-, "
                                "standby- and night operation",
                                "Umschalten zwischen den Betriebsmodi Komfort-, Standby- und "
                                "Nachtbetrieb",
                            ),
                        ),
                    ),
                ),
            ),
        ),
        ElementClass(
            RecordType.ROCKER_UNIVERSAL_VALUE,
            _NOT_OFFERED[RecordType.ROCKER_UNIVERSAL_VALUE],
            _ROCKER_UNIVERSAL,
        ),
    )
)

CLASSES = (
    ElementClass(
        RecordType.DEVICE_ROCKERS,
        Text("Rockers SmartSensor", "Bedienwippen Raumbediengerät"),
        (_NAME_FIELD, _DURATION_FIELD),
        objects=_alarm_objects,
        created=_rockers_created,
    ),
    ElementClass(
        RecordType.MODULE_ROCKERS,
        Text("Module rockers", "Modul Bedienwippen"),
        _MODULE_FIELDS,
        objects=_alarm_objects,
        created=_rockers_created,
    ),
    ElementClass(
        RecordType.PUSH_BUTTON_DISABLE,
        Text("Blocking", "Sperren"),
        _BLOCKING_FIELDS,
        objects=_blocking_objects,
        created=_defaults(
            (_POSITION, 1), (_BLOCKING, _NOT_BLOCKED), (_LIKE, 1), (_POLARITY, 1)
        ),
    ),
    ElementClass(
        RecordType.PUSH_BUTTON_ACTUATION,
        Text("Actuation", "Betätigung"),
        _ACTUATION_FIELDS,
        created=_actuation_created,
    ),
    ElementClass(
        RecordType.BUTTON,
        _KEY,
        _KEY_FIELDS,
        objects=_container_objects(Text("Key {n}", "Taste {n}"), _KEY_OBJECTS),
        created=_key_created,
        written=_refresh_function,
    ),
    ElementClass(
        RecordType.ROCKER,
        _ROCKER,
        _ROCKER_FIELDS,
        objects=_container_objects(_ROCKER_N, _ROCKER_OBJECTS),
        created=_rocker_created,
        written=_refresh_function,
    ),
    ElementClass(
        RecordType.ROCKER_STATUS,
        Text("Status rocker", "Status Wippe"),
        _STATUS_FIELDS,
        objects=_status_objects,
        created=_defaults((_POSITION, 1)),
    ),
    *_FUNCTION_CLASSES,
)
