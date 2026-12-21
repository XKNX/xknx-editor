"""Room temperature controller: the controller function with its setpoints, its functionality
and its manipulated variable and status output, exactly one of each per device.

The companions are created with the default tree of a device, after the controller's memory
records (see ``defaults.build_tree``). The plug-in offers one control circuit and the operation
modes heating, cooling and both. The
values it keeps for a second circuit and for basic and additional levels are stored with their
defaults and offered nowhere.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from decimal import Decimal

from xknxeditor.vendor.lkext import RecordType
from xknxeditor.vendor.lkext.smartsensor.model import (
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
)

__all__ = ["CLASSES", "MESSAGES"]

MESSAGES: tuple[Text, ...] = ()

_CONTROLLER = RecordType.CONTROLLER_FUNCTION
_SETPOINTS = RecordType.CONTROLLER_SETPOINTS
_FUNCTIONALITY = RecordType.CONTROLLER_FUNCTIONALITY
_OUTPUTS = RecordType.CONTROLLER_OUTPUT_STATUS

_POSITION = param(1)
_NO_YES = YES_NO[::-1]
_GENERAL = Text("General", "Allgemein")
_FURTHER = Text("Further options", "Weitere Einstellungen")

_HEATING, _COOLING, _BOTH = 0, 1, 2
_CONTINUOUS, _PWM, _TWO_POINT = 0, 1, 2
_VIA_HEATING_PARAMETERS = 5
_VIA_COOLING_PARAMETERS = 3
_VIA_BUS = 2

# Controller function: the record, then the parameters of the controllers, then those of the
# additional levels, then those of a second circuit.
_MODE_SWITCHING = param(3)
_OPERATION = param(4)
_OPERATION_BLOCKABLE = param(5)
_SWITCH_OFF = param(6)
_SWITCH_OVER = param(8)
_AFTER_RESET = param(9)
_AUTOMATIC = param(10)
_CYCLICAL = param(14)
_HEATING_CONTROL = param(16)
_HEATING_TYPE = param(17)
_COOLING_CONTROL = param(18)
_COOLING_TYPE = param(19)
_VALVE_PROTECTION = boolean(3)
_COMMON = boolean(4)
_HEATING_BAND = param(2, 1)
_HEATING_RESET = param(3, 1)
_HEATING_UPPER = param(4, 1)
_COOLING_BAND = param(5, 1)
_COOLING_RESET = param(6, 1)
_COOLING_UPPER = param(7, 1)
_HEATING_LOWER = param(8, 1)
_COOLING_LOWER = param(9, 1)
_WINDOW = param(14, 1)

# Proportional band, reset time, upper and lower hysteresis of heating, then of cooling.
_STAGE = (50, 150, 5, -5, 50, 240, 5, -5)
_CONTROLLER_DEFAULTS: tuple[tuple[Slot, int], ...] = (
    (_POSITION, 3),
    (param(13), 20),
    (_HEATING_BAND, 50),
    (_HEATING_RESET, 150),
    (_HEATING_UPPER, 5),
    (_HEATING_LOWER, -5),
    (_COOLING_BAND, 50),
    (_COOLING_RESET, 240),
    (_COOLING_UPPER, 5),
    (_COOLING_LOWER, -5),
    (param(11, 1), 2),
    (_WINDOW, 1),
    *zip((param(n, 2) for n in range(2, 10)), _STAGE, strict=True),
    *zip((param(n, 3) for n in range(6, 14)), _STAGE, strict=True),
)
# What a new operation mode resets, also for a second circuit.
_OPERATION_DEFAULTS: dict[int, tuple[tuple[Slot, int], ...]] = {
    _HEATING: (
        (_COMMON, 0),
        (_HEATING_CONTROL, 0),
        (_HEATING_TYPE, 0),
        (_HEATING_BAND, 50),
        (_HEATING_RESET, 150),
        (param(2, 3), 0),
        (param(4, 3), 0),
        (param(6, 3), 50),
        (param(7, 3), 150),
        (_SWITCH_OVER, 0),
        (_AFTER_RESET, 0),
    ),
    _COOLING: (
        (_COMMON, 0),
        (_COOLING_CONTROL, 0),
        (_COOLING_TYPE, 0),
        (_COOLING_BAND, 50),
        (_COOLING_RESET, 240),
        (param(3, 3), 0),
        (param(5, 3), 0),
        (param(10, 3), 50),
        (param(11, 3), 240),
        (_SWITCH_OVER, 0),
        (_AFTER_RESET, 1),
    ),
    _BOTH: (
        (_COMMON, 0),
        (_HEATING_CONTROL, 0),
        (_COOLING_CONTROL, 0),
        (_HEATING_TYPE, 0),
        (_COOLING_TYPE, 0),
        (_HEATING_BAND, 50),
        (_HEATING_RESET, 150),
        (_COOLING_BAND, 50),
        (_COOLING_RESET, 240),
        (_AFTER_RESET, 0),
    ),
}
# Proportional band and reset time a heating or cooling type sets.
_HEATING_PRESETS = {0: (50, 150), 1: (50, 240), 2: (40, 100), 3: (40, 90), 4: (40, 90)}
_COOLING_PRESETS = {0: (50, 240), 1: (40, 90), 2: (40, 90)}

# Setpoints: the record, then the values of a second circuit.
_BASE_TEMPERATURE = param(3)
_NIGHT_CHANGE = param(4)
_STANDBY_CHANGE = param(5)
_FROST = param(6)
_HEAT = param(7)
_DEAD_BAND_POSITION = param(8)
_DEAD_BAND = param(9)
_SEND_CHANGE = param(10)
_SEND_CYCLE = param(11)
_STANDBY_LOWERING = param(14)
_NIGHT_LOWERING = param(15)
_STANDBY_BOOST = param(16)
_NIGHT_BOOST = param(17)
_BASE_CHANGE = param(18)
_SHIFT_CHANGE = param(19)
_BASE_PERMANENT = boolean(3)
_SHIFT_PERMANENT = boolean(4)
_SETPOINT_DEFAULTS: tuple[tuple[Slot, int], ...] = (
    (_POSITION, 1),
    (_BASE_TEMPERATURE, 210),
    (_FROST, 7),
    (_HEAT, 35),
    (_DEAD_BAND, 20),
    (_SEND_CHANGE, 1),
    (param(12), 3),
    (param(13), -3),
    (_STANDBY_LOWERING, -20),
    (_NIGHT_LOWERING, -40),
    (_STANDBY_BOOST, 20),
    (_NIGHT_BOOST, 40),
    (_BASE_CHANGE, _VIA_BUS),
    *zip(
        (param(n, 1) for n in range(1, 8)),
        (_VIA_BUS, 210, 20, -20, -40, 20, 40),
        strict=True,
    ),
)

# Functionality
_MODE_AFTER_RESET = param(3)
_PRESENCE = param(4)
_EXTENSION_LENGTH = param(5)
_PRESENCE_TYPE = param(6)
_EXTENSION = boolean(3)
_FUNCTIONALITY_DEFAULTS: tuple[tuple[Slot, int], ...] = (
    (_POSITION, 2),
    (_MODE_AFTER_RESET, 1),
    (_EXTENSION_LENGTH, 30),
    (_EXTENSION, 1),
)

# Manipulated variable and status output
_AUTO_SEND = param(3)
_SWITCHING_CYCLE = param(4)
_SENDING_CYCLE = param(5)
_HEATING_OUTPUT = param(6)
_COOLING_OUTPUT = param(7)
_STATUS = param(8)
_SINGLE_STATUS = param(9)
_HEATING_MESSAGE = boolean(4)
_COOLING_MESSAGE = boolean(5)
# The polarities of every output, also of a second circuit and of basic and additional levels.
_POLARITIES = (_HEATING_OUTPUT, _COOLING_OUTPUT, *(param(n) for n in range(10, 16)))
_OUTPUT_DEFAULTS: tuple[tuple[Slot, int], ...] = (
    (_POSITION, 3),
    (_AUTO_SEND, 3),
    (_SWITCHING_CYCLE, 15),
    (_SENDING_CYCLE, 10),
    *((slot, 1) for slot in _POLARITIES),
    (_STATUS, 1),
    (boolean(3), 1),
    (_HEATING_MESSAGE, 1),
)


def _put_all(element: Element, values: Sequence[tuple[Slot, int]]) -> None:
    for slot, value in values:
        element.put(slot, value)


def _operation(controller: Element) -> int:
    return int(controller.get(_OPERATION))


def _heats(controller: Element) -> bool:
    return _operation(controller) in (_HEATING, _BOTH)


def _cools(controller: Element) -> bool:
    return _operation(controller) in (_COOLING, _BOTH)


def _common(controller: Element) -> bool:
    """Heating and cooling send their variable to one object with one controller type."""
    return _operation(controller) == _BOTH and bool(controller.get(_COMMON))


def _heating_control(controller: Element) -> int:
    return int(controller.get(_HEATING_CONTROL))


def _cooling_control(controller: Element) -> int:
    slot = _HEATING_CONTROL if _common(controller) else _COOLING_CONTROL
    return int(controller.get(slot))


def _controls(controller: Element) -> list[int]:
    """The types of the controllers the operation mode uses."""
    return [
        int(controller.get(slot))
        for slot, used in (
            (_HEATING_CONTROL, _heats(controller)),
            (_COOLING_CONTROL, _cools(controller)),
        )
        if used
    ]


def _of_controller(test: Callable[[Element], bool]) -> Callable[[Element], bool]:
    """A test on the controller function of a setpoints or output element."""

    def visible(element: Element) -> bool:
        controller = element.parent
        return controller is not None and test(controller)

    return visible


def _update_outputs(controller: Element) -> None:
    """Sets every output back to normal and drops the message the operation mode has no use
    for, after the operation mode or the common object changed."""
    for outputs in controller.children(_OUTPUTS):
        for slot in _POLARITIES:
            outputs.put(slot, 1)
        if _operation(controller) == _HEATING:
            outputs.put(_COOLING_MESSAGE, 0)
        elif _operation(controller) == _COOLING:
            outputs.put(_HEATING_MESSAGE, 0)
        outputs.update()


def _operation_changed(controller: Element, old: str) -> None:
    _put_all(controller, _OPERATION_DEFAULTS.get(_operation(controller), ()))
    _update_outputs(controller)


def _preset(
    band: Slot, reset: Slot, type_slot: Slot, presets: dict[int, tuple[int, int]]
) -> Callable[[Element, str], None]:
    def changed(controller: Element, old: str) -> None:
        values = presets.get(int(controller.get(type_slot)))
        if values is not None:
            controller.put(band, values[0])
            controller.put(reset, values[1])

    return changed


def _switch_over_changed(controller: Element, old: str) -> None:
    if not controller.get(_SWITCH_OVER):
        controller.put(_AFTER_RESET, 0)


# Communication objects. ``number`` is the place of an object in the plug-in's object table,
# which sorts it.
_INPUT = (0, 1, 0, 1, 0, 0)
_OUTPUT = (1, 1, 0, 1, 0, 0)
_SENDING = (1, 1, 0, 0, 0, 0)


def _object(
    ident: int,
    object_type: int,
    name: Text,
    function: Text,
    flags: tuple[int, int, int, int, int, int],
    number: int,
) -> ObjectSpec:
    return ObjectSpec(ident, object_type, name, function, flags, -10000 + 100 * number)


_KONNEX_MODE = Text("KONNEX mode alteration", "KONNEX Betriebsmodusumschaltung")
_MODE_BIT = Text("Operation mode alteration", "Betriebsmodusumschaltung, EIS 1")
_BLOCKING_FUNCTION = Text("Blocking function, EIS 1", "Sperrfunktion, EIS 1")
_TEMPERATURE_DEFAULT = Text("Temperature default, EIS 5", "Temperaturvorgabe, EIS 5")
_MESSAGE = Text("Message, EIS 1", "Meldung, EIS 1")
_MODE_OBJECTS = {
    0: (
        _object(
            78,
            8,
            Text("Operation mode alteration", "Betriebsmodusumsch."),
            _KONNEX_MODE,
            _INPUT,
            28,
        ),
        _object(
            79,
            8,
            Text("Forced action operation mode", "Zwangsobjekt-Betriebsmodus"),
            _KONNEX_MODE,
            _INPUT,
            32,
        ),
    ),
    1: tuple(
        _object(ident, 1, name, _MODE_BIT, _INPUT, number)
        for ident, number, name in (
            (80, 28, Text("Comfort mode", "Komfortbetrieb")),
            (81, 29, Text("Standby mode", "Standby-Betrieb")),
            (82, 30, Text("Night mode", "Nachtbetrieb")),
            (83, 31, Text("Frost/heat protection", "Frost-/Hitzeschutz")),
        )
    ),
}
# Object type and function text of a manipulated variable per controller type.
_MANIPULATED = {
    _TWO_POINT: (
        1,
        Text("Switching manipulated value, EIS 1", "Schaltende Stellgroesse, EIS 1"),
    ),
    _PWM: (1, Text("PWM manipulated value, EIS 1", "PWM Stellgroesse, EIS 1")),
    _CONTINUOUS: (
        8,
        Text("Continious manipulated value,EIS 6", "Stetige Stellgroesse, EIS 6"),
    ),
}
_PWM_VALUE = Text("PWM manipulated value, EIS 6", "PWM Stellgroesse, EIS 6")
_HEATING_NAME = Text("Heating (circuit 1)", "Heizen (Regelkreis 1)")
_COMMON_NAME = Text("Heating/cooling (circuit 1)", "Heizen/Kuehlen (Regelkreis 1)")
_COOLING_NAME = Text("Cooling (circuit 1)", "Kühlen (Regelkreis 1)")
_SWITCH_OVER_NAME = Text("Heating/cooling alteration", "Heizen/Kühlen Umschaltung")
_SWITCH_OVER_OBJECTS = {
    0: _object(86, 1, _SWITCH_OVER_NAME, _MODE_BIT, _OUTPUT, 35),
    1: _object(87, 1, _SWITCH_OVER_NAME, _MODE_BIT, _INPUT, 35),
}
_OPERATION_BLOCKING = _object(
    92,
    1,
    Text("Blocking regulator operation", "Reglerbedienung sperren"),
    _BLOCKING_FUNCTION,
    _INPUT,
    39,
)
_BLOCKING = _object(
    93,
    1,
    Text("Blocking regulator", "Regler sperren"),
    _BLOCKING_FUNCTION,
    _INPUT,
    40,
)
_CURRENT_TEMPERATURE = _object(
    143,
    9,
    Text("Current temperature", "Ist-Temperatur"),
    Text("Measured/adapted value", "Gemessener/angepasster Wert"),
    _INPUT,
    53,
)
_WINDOW_STATUS = _object(
    85,
    1,
    Text("Window status", "Fensterstatus"),
    Text("Window contact, EIS 1", "Fensterkontakt, EIS 1"),
    _INPUT,
    34,
)


def _manipulated(
    control: int, name: Text, ident: int, number: int, pwm: tuple[int, int]
) -> list[ObjectSpec]:
    """The variable of a controller (``ident`` and ``number`` those of a 2-point controller)
    and, for a PWM controller, its 1-byte value (``pwm``: ident and number)."""
    if control not in _MANIPULATED:
        return []
    object_type, function = _MANIPULATED[control]
    specs = [
        _object(
            ident + _TWO_POINT - control, object_type, name, function, _OUTPUT, number
        )
    ]
    if control == _PWM:
        specs.append(_object(pwm[0], 8, name, _PWM_VALUE, _OUTPUT, pwm[1]))
    return specs


def _controller_objects(controller: Element) -> list[ObjectSpec]:
    specs = list(_MODE_OBJECTS.get(int(controller.get(_MODE_SWITCHING)), ()))
    if _common(controller):
        specs += _manipulated(
            _heating_control(controller), _COMMON_NAME, 99, 42, (125, 46)
        )
    else:
        if _heats(controller):
            specs += _manipulated(
                _heating_control(controller), _HEATING_NAME, 96, 42, (123, 46)
            )
        if _cools(controller):
            specs += _manipulated(
                _cooling_control(controller), _COOLING_NAME, 114, 44, (132, 48)
            )
    if controller.get(_OPERATION_BLOCKABLE) == _VIA_BUS:
        specs.append(_OPERATION_BLOCKING)
    if controller.get(_SWITCH_OFF) == 1:
        specs.append(_BLOCKING)
    switch_over = _SWITCH_OVER_OBJECTS.get(int(controller.get(_SWITCH_OVER)))
    if _operation(controller) == _BOTH and switch_over is not None:
        specs.append(switch_over)
    specs.append(_CURRENT_TEMPERATURE)
    if controller.get(_WINDOW) == 1:
        specs.append(_WINDOW_STATUS)
    return specs


_SETPOINT_TEMPERATURE = _object(
    138,
    9,
    Text("Setpoint temperature", "Soll-Temperatur"),
    Text("Temperature value, EIS 5", "Temperaturwert, EIS 5"),
    _SENDING,
    50,
)
_BASE_SHIFT = _object(
    77,
    9,
    Text("Basic setpoint shifting", "Basis-Sollwertverschiebung"),
    Text("Basic setpoint shifting, EIS 5", "Basis-Sollwertverschiebung, EIS 5"),
    _OUTPUT,
    52,
)
_BASE_SETPOINT = _object(
    75, 9, Text("Basic setpoint", "Basis-Sollwert"), _TEMPERATURE_DEFAULT, _OUTPUT, 26
)
_STANDBY_TEMPERATURE = _object(
    140,
    9,
    Text("Standby temperature", "Standby-Temperatur"),
    _TEMPERATURE_DEFAULT,
    _INPUT,
    70,
)
_NIGHT_TEMPERATURE = _object(
    141,
    9,
    Text("Night temperature", "Nacht-Temperatur"),
    _TEMPERATURE_DEFAULT,
    _INPUT,
    71,
)
_DEAD_BAND_SHIFT = _object(
    142,
    9,
    Text("Dead band shifting", "Totzonenverschiebung"),
    _TEMPERATURE_DEFAULT,
    _INPUT,
    72,
)


def _setpoint_objects(setpoints: Element) -> list[ObjectSpec]:
    specs = [_SETPOINT_TEMPERATURE, _BASE_SHIFT]
    # No row offers 3, but a stored 3 has the object too.
    if setpoints.get(_BASE_CHANGE) in (_VIA_BUS, 3):
        specs.append(_BASE_SETPOINT)
    for slot, spec in (
        (_STANDBY_CHANGE, _STANDBY_TEMPERATURE),
        (_NIGHT_CHANGE, _NIGHT_TEMPERATURE),
        (_SHIFT_CHANGE, _DEAD_BAND_SHIFT),
    ):
        if setpoints.get(slot) == _VIA_BUS:
            specs.append(spec)
    return specs


_PRESENCE_OBJECT = _object(
    84,
    1,
    Text("Presence object", "Präsenzobjekt"),
    Text("presence key/detector EIS 1", "Präsenztaster/-melder, EIS 1"),
    _OUTPUT,
    33,
)

_STATUS_NAME = Text("Regulator status", "Reglerstatus")
_STATUS_OBJECTS = {
    1: _object(
        88,
        8,
        _STATUS_NAME,
        Text("Status message general", "Statusmeldung allgemein"),
        _SENDING,
        36,
    ),
    2: _object(
        89,
        1,
        _STATUS_NAME,
        Text("Status message single, EIS 1", "Statusmeldung einzeln, EIS 1"),
        _SENDING,
        36,
    ),
}
_HEATING_MESSAGE_OBJECT = _object(
    90, 1, Text("Message heating", "Meldung Heizen"), _MESSAGE, _SENDING, 37
)
_COOLING_MESSAGE_OBJECT = _object(
    91, 1, Text("Message cooling", "Meldung Kühlen"), _MESSAGE, _SENDING, 38
)


def _output_objects(outputs: Element) -> list[ObjectSpec]:
    # The status object comes first: a new controller switches the heating message on after
    # its outputs got their objects.
    status = _STATUS_OBJECTS.get(int(outputs.get(_STATUS)))
    specs = [] if status is None else [status]
    if outputs.get(_HEATING_MESSAGE):
        specs.append(_HEATING_MESSAGE_OBJECT)
    if outputs.get(_COOLING_MESSAGE):
        specs.append(_COOLING_MESSAGE_OBJECT)
    return specs


def _choice(
    key: str,
    label: Text,
    slot: Slot,
    choices: tuple[Choice, ...],
    *,
    caption: Text | None = None,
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


def _integer(
    key: str,
    label: Text,
    slot: Slot,
    minimum: int,
    maximum: int,
    *,
    caption: Text | None = None,
    visible: Callable[[Element], bool] | None = None,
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
    )


_CONTROL_TYPES = (
    Choice(_CONTINUOUS, Text("Continuous PI-control", "Stetige PI-Regelung")),
    Choice(_PWM, Text("Switching PI-control (PWM)", "Schaltende PI-Regelung (PWM)")),
    Choice(
        _TWO_POINT,
        Text(
            "Switching 2-point-control (ON/OFF)",
            "Schaltende 2-Punkt-Regelung (EIN/AUS)",
        ),
    ),
)
_BLOWER = Text("Blower convector (4 K / 90 min)", "Gebläsekonvektor (4 K / 90 min)")
_SPLIT_UNIT = Text("Split-unit (4 K / 90 min)", "Split-Unit (4 K / 90 min)")
_VIA_PARAMETERS = Text("Via control parameter", "Über Regelparameter")
_HEATING_TYPES = (
    Choice(
        0,
        Text("Warm water heating (5 K / 150 min)", "Warmwasserheizung (5 K / 150 min)"),
    ),
    Choice(1, Text("Floor heating (5 K / 240 min)", "Fußbodenheizung (5 K / 240 min)")),
    Choice(
        2, Text("Electronic heating (4 K / 100 min)", "Elektroheizung (4 K / 100 min)")
    ),
    Choice(3, _BLOWER),
    Choice(4, _SPLIT_UNIT),
    Choice(_VIA_HEATING_PARAMETERS, _VIA_PARAMETERS),
)
_COOLING_TYPES = (
    Choice(0, Text("Cooling blanket (5 K / 240 min)", "Kühldecke (5 K / 240 min)")),
    Choice(1, _BLOWER),
    Choice(2, _SPLIT_UNIT),
    Choice(_VIA_COOLING_PARAMETERS, _VIA_PARAMETERS),
)
_HEATING_TEXT = Text("Heating", "Heizen")
_COOLING_TEXT = Text("Cooling", "Kühlen")
_NO = Text("No", "Nein")


def _heating_parameters(controller: Element) -> bool:
    return _heats(controller) and _heating_control(controller) != _TWO_POINT


def _cooling_parameters(controller: Element) -> bool:
    return _cools(controller) and _cooling_control(controller) != _TWO_POINT


def _switching_over_by_object(controller: Element) -> bool:
    return _operation(controller) == _BOTH and bool(controller.get(_SWITCH_OVER))


def _switching_over_automatically(controller: Element) -> bool:
    return _operation(controller) == _BOTH and not controller.get(_SWITCH_OVER)


_CONTROLLER_FIELDS = (
    _choice(
        "mode_switching",
        Text("Operation mode shifting", "Betriebsmodus-Umschaltung"),
        _MODE_SWITCHING,
        (
            Choice(0, Text("Via value (Byte)", "Über Wert (Byte)")),
            Choice(
                1,
                Text(
                    "Via switching (4 x 1 bit, similar 566xx)",
                    "Über Schalten (4 x 1 Bit, ähnlich 566xx)",
                ),
            ),
        ),
        caption=_GENERAL,
    ),
    _choice(
        "operation_mode",
        Text("Operating mode", "Betriebsart"),
        _OPERATION,
        (
            Choice(_HEATING, _HEATING_TEXT),
            Choice(_COOLING, _COOLING_TEXT),
            Choice(_BOTH, Text("Heating and Cooling", "Heizen und Kühlen")),
        ),
        caption=_GENERAL,
        changed=_operation_changed,
    ),
    _choice(
        "common_object",
        Text(
            "Send variable heating and cooling to one common object",
            "Stellgröße Heizen und Kühlen auf ein gemeinsames Objekt senden",
        ),
        _COMMON,
        _NO_YES,
        caption=_GENERAL,
        visible=lambda controller: _operation(controller) == _BOTH,
        changed=lambda controller, old: _update_outputs(controller),
    ),
    _choice(
        "control_type",
        Text("Type of control", "Art der Regelung"),
        _HEATING_CONTROL,
        _CONTROL_TYPES,
        caption=_GENERAL,
        visible=_common,
        changed=lambda controller, old: controller.put(
            _COOLING_CONTROL, _heating_control(controller)
        ),
    ),
    _choice(
        "heating_control",
        Text("Type of heating control", "Art der Heizregelung"),
        _HEATING_CONTROL,
        _CONTROL_TYPES,
        caption=_GENERAL,
        visible=lambda controller: _heats(controller) and not _common(controller),
    ),
    _choice(
        "heating_type",
        Text("Type of heating", "Art der Heizung"),
        _HEATING_TYPE,
        _HEATING_TYPES,
        caption=_GENERAL,
        visible=_heating_parameters,
        changed=_preset(_HEATING_BAND, _HEATING_RESET, _HEATING_TYPE, _HEATING_PRESETS),
    ),
    *(
        _integer(
            key,
            label,
            slot,
            minimum,
            maximum,
            caption=_GENERAL,
            visible=lambda controller: (
                _heating_parameters(controller)
                and controller.get(_HEATING_TYPE) == _VIA_HEATING_PARAMETERS
            ),
        )
        for key, label, slot, minimum, maximum in (
            (
                "heating_band",
                Text(
                    "Proportional band heating (10..127) * 0.1 K",
                    "Proportionalbereich Heizen (10..127) * 0.1 K",
                ),
                _HEATING_BAND,
                10,
                127,
            ),
            (
                "heating_reset_time",
                Text(
                    "Reset time heating (0..255) * 1 min; 0 = inactive",
                    "Nachstellzeit Heizen (0..255) * 1 min; 0 = inaktiv",
                ),
                _HEATING_RESET,
                0,
                255,
            ),
        )
    ),
    _integer(
        "heating_upper_hysteresis",
        Text(
            "Upper hysterese limit of the 2-point-controller heating (5..127) * 0.1 K",
            "Obere Hysteresegrenze des 2-Punkt-Reglers Heizen (5..127) * 0.1 K",
        ),
        _HEATING_UPPER,
        5,
        127,
        caption=_GENERAL,
        visible=lambda controller: (
            _operation(controller) == _HEATING
            and _heating_control(controller) == _TWO_POINT
        ),
    ),
    _integer(
        "heating_lower_hysteresis",
        Text(
            "Lower hysterese limit of the 2-point-controller heating (-128..-5) * 0.1 K",
            "Untere Hysteresegrenze des 2-Punkt-Reglers Heizen (-128..-5) * 0.1 K",
        ),
        _HEATING_LOWER,
        -128,
        -5,
        caption=_GENERAL,
        visible=lambda controller: (
            _heats(controller) and _heating_control(controller) == _TWO_POINT
        ),
    ),
    _choice(
        "cooling_control",
        Text("Type of cooling control", "Art der Kühlregelung"),
        _COOLING_CONTROL,
        _CONTROL_TYPES,
        caption=_GENERAL,
        visible=lambda controller: _cools(controller) and not _common(controller),
    ),
    _choice(
        "cooling_type",
        Text("Type of cooling", "Art der Kühlung"),
        _COOLING_TYPE,
        _COOLING_TYPES,
        caption=_GENERAL,
        visible=_cooling_parameters,
        changed=_preset(_COOLING_BAND, _COOLING_RESET, _COOLING_TYPE, _COOLING_PRESETS),
    ),
    *(
        _integer(
            key,
            label,
            slot,
            minimum,
            maximum,
            caption=_GENERAL,
            visible=lambda controller: (
                _cooling_parameters(controller)
                and controller.get(_COOLING_TYPE) == _VIA_COOLING_PARAMETERS
            ),
        )
        for key, label, slot, minimum, maximum in (
            (
                "cooling_band",
                Text(
                    "Proportional band cooling (10..127) * 0.1 K",
                    "Proportionalbereich Kühlen (10..127) * 0.1 K",
                ),
                _COOLING_BAND,
                10,
                127,
            ),
            (
                "cooling_reset_time",
                Text(
                    "Reset time cooling (0..255) * 1 min; 0 = inactive",
                    "Nachstellzeit Kühlen (0..255) * 1 min; 0 = inaktiv",
                ),
                _COOLING_RESET,
                0,
                255,
            ),
        )
    ),
    _integer(
        "cooling_upper_hysteresis",
        Text(
            "Upper hysterese limit of the 2-point-controller cooling (5..127) * 0.1 K",
            "Obere Hysteresegrenze des 2-Punkt-Reglers Kühlen (5..127) * 0.1 K",
        ),
        _COOLING_UPPER,
        5,
        127,
        caption=_GENERAL,
        visible=lambda controller: (
            _cools(controller) and _cooling_control(controller) == _TWO_POINT
        ),
    ),
    _integer(
        "cooling_lower_hysteresis",
        Text(
            "Lower hysterese limit of the 2-point-controller cooling (-128..-5) * 0.1 K",
            "Untere Hysteresegrenze des 2-Punkt-Reglers Kühlen (-128..-5) * 0.1 K",
        ),
        _COOLING_LOWER,
        -128,
        -5,
        caption=_GENERAL,
        visible=lambda controller: (
            _operation(controller) == _COOLING
            and _cooling_control(controller) == _TWO_POINT
        ),
    ),
    _choice(
        "switch_off",
        Text(
            "Switch-off controller (e.g. dew point operation)",
            "Regler abschalten (z.B.Taupunktbetrieb)",
        ),
        _SWITCH_OFF,
        (Choice(0, _NO), Choice(1, Text("Via bus", "Über Bus"))),
        caption=_FURTHER,
    ),
    _choice(
        "switch_over",
        Text(
            "Switch-over between heating and cooling",
            "Umschalten zwischen Heizen und Kühlen",
        ),
        _SWITCH_OVER,
        (
            Choice(0, Text("Automatically", "Automatisch")),
            Choice(1, Text("Via object", "Über Objekt")),
        ),
        caption=_FURTHER,
        visible=lambda controller: _operation(controller) == _BOTH,
        changed=_switch_over_changed,
    ),
    _choice(
        "automatic_transmission",
        Text(
            "Automatic transmission switch-over heating/cooling",
            "Automatisches Senden Heizen/Kühlen-Umschaltung",
        ),
        _AUTOMATIC,
        (
            Choice(
                0,
                Text(
                    "On changing of the operation mode", "Beim Ändern der Betriebsart"
                ),
            ),
            Choice(
                1, Text("On changing the output value", "Beim Ändern der Ausgangsgröße")
            ),
        ),
        caption=_FURTHER,
        visible=_switching_over_automatically,
    ),
    _integer(
        "cyclical_transmission",
        Text(
            "Cyclical transmission heating/cooling switch-over (0..255) * 1 min; "
            "0 = inactive",
            "Zyklisches Senden Heizen/Kühlen-Umschaltung (0..255) * 1 min; 0 = inaktiv",
        ),
        _CYCLICAL,
        0,
        255,
        caption=_FURTHER,
        visible=_switching_over_automatically,
    ),
    _choice(
        "mode_after_reset",
        Text(
            "Operation mode heating/cooling after reset",
            "Betriebsart Heizen/Kühlen nach Reset",
        ),
        _AFTER_RESET,
        (
            Choice(0, _HEATING_TEXT),
            Choice(1, _COOLING_TEXT),
            Choice(2, Text("Operation mode before reset", "Betriebsart vor Reset")),
        ),
        caption=_FURTHER,
        visible=_switching_over_by_object,
    ),
    _choice(
        "valve_protection",
        Text("Valve protection", "Ventilschutz"),
        _VALVE_PROTECTION,
        _NO_YES,
        caption=_FURTHER,
    ),
)

_CHANGES = (
    Choice(0, Text("Deactivated", "Deaktiviert")),
    Choice(_VIA_BUS, Text("Admit via bus", "Über Bus zulassen")),
)
_heats_by_controller = _of_controller(_heats)
_cools_by_controller = _of_controller(_cools)
_both_by_controller = _of_controller(lambda controller: _operation(controller) == _BOTH)

_SETPOINT_FIELDS = (
    Field(
        "base_temperature",
        Text(
            "Basic temperature after reset (7,0..40,0) * 1 °C",
            "Basistemperatur nach Reset (7,0..40,0) * 1 °C",
        ),
        Kind.DECIMAL,
        _BASE_TEMPERATURE,
        minimum=Decimal(7),
        maximum=Decimal(40),
        step=Decimal("0.1"),
        decimals=1,
    ),
    _choice(
        "shift_permanent",
        Text(
            "Accept modification of shift of basic setpoint value permanently",
            "Änderung der Basis-Sollwertverschiebung dauerhaft übernehmen",
        ),
        _SHIFT_PERMANENT,
        _NO_YES,
    ),
    _choice(
        "base_setpoint_change",
        Text(
            "Modification setpoint value of basic temperature",
            "Änderung des Sollwertes der Basistemperatur",
        ),
        _BASE_CHANGE,
        _CHANGES,
    ),
    _choice(
        "base_setpoint_permanent",
        Text(
            "Accept modification of the basic temperature setpoint value permanently",
            "Änderung des Sollwertes der Basistemperatur dauerhaft übernehmen",
        ),
        _BASE_PERMANENT,
        _NO_YES,
        visible=lambda setpoints: bool(setpoints.get(_BASE_CHANGE)),
    ),
    _choice(
        "standby_change",
        Text(
            "Change of standby temperature of 1st circuit",
            "Änderung der Standby-Temperatur des 1. Regelkreises",
        ),
        _STANDBY_CHANGE,
        _CHANGES,
    ),
    _choice(
        "night_change",
        Text(
            "Change of night temperature of the 1st circuit",
            "Änderung der Nacht-Temperatur des 1. Regelkreises",
        ),
        _NIGHT_CHANGE,
        _CHANGES,
    ),
    _integer(
        "frost_protection",
        Text(
            "Setpoint temperature frost protection (7..40) * 1 °C",
            "Solltemperatur Frostschutz (7..40) * 1 °C",
        ),
        _FROST,
        7,
        40,
        visible=_heats_by_controller,
    ),
    _integer(
        "heat_protection",
        Text(
            "Setpoint temperature heat protection (7..45) * 1 °C",
            "Solltemperatur Hitzeschutz (7..45) * 1 °C",
        ),
        _HEAT,
        7,
        45,
        visible=_cools_by_controller,
    ),
    _choice(
        "dead_band_position",
        Text("Dead band position", "Totzonenposition"),
        _DEAD_BAND_POSITION,
        (
            Choice(0, Text("Symmetrical", "Symmetrisch")),
            Choice(1, Text("Asymmetric", "Asymmetrisch")),
        ),
        visible=_both_by_controller,
    ),
    _integer(
        "dead_band",
        Text(
            "Dead band between heating and cooling (0..127) * 0.1 K",
            "Totzone zwischen Heizen und Kühlen (0..127) * 0.1 K",
        ),
        _DEAD_BAND,
        0,
        127,
        visible=_both_by_controller,
    ),
    _choice(
        "dead_band_shift",
        Text("Dead band shift", "Totzonenverschiebung"),
        _SHIFT_CHANGE,
        _CHANGES,
        visible=_both_by_controller,
    ),
    _integer(
        "transmission_change",
        Text(
            "Transmission at setpoint temperature modification by (0..255) * 0.1 K; "
            "0 = no autom. transmission",
            "Senden bei Solltemperatur-Änderung um (0..255) * 0.1 K; "
            "0 = kein autom. Senden",
        ),
        _SEND_CHANGE,
        0,
        255,
    ),
    _integer(
        "cyclical_transmission",
        Text(
            "Cyclical transmission of setpoint temperature (0..255) * 1 min; "
            "0 = inactive",
            "Zyklisches Senden der Solltemperatur (0..255) * 1 min; 0 = inaktiv",
        ),
        _SEND_CYCLE,
        0,
        255,
    ),
    _integer(
        "standby_lowering",
        Text(
            "Lowering of setpoint temperature at standby mode (heating) "
            "(-128..0) * 0.1 K",
            "Absenken der Solltemperatur im Standby-Betrieb (Heizen) (-128..0) * 0.1 K",
        ),
        _STANDBY_LOWERING,
        -128,
        0,
        visible=_heats_by_controller,
    ),
    _integer(
        "night_lowering",
        Text(
            "Lowering of setpoint temperature at night mode (heating) (-128..0) * 0.1 K",
            "Absenken der Solltemperatur im Nacht-Betrieb (Heizen) (-128..0) * 0.1 K",
        ),
        _NIGHT_LOWERING,
        -128,
        0,
        visible=_heats_by_controller,
    ),
    _integer(
        "standby_boost",
        Text(
            "Boost of setpoint value in standby mode (cooling) (0..127) * 0.1 K",
            "Anheben der Solltemperatur im Standby-Betrieb (Kühlen) (0..127) * 0.1 K",
        ),
        _STANDBY_BOOST,
        0,
        127,
        visible=_cools_by_controller,
    ),
    _integer(
        "night_boost",
        Text(
            "Boost of setpoint value in night mode (cooling) (0..127) * 0.1 K",
            "Anheben der Solltemperatur im Nacht-Betrieb (Kühlen) (0..127) * 0.1 K",
        ),
        _NIGHT_BOOST,
        0,
        127,
        visible=_cools_by_controller,
    ),
)


def _presence_key(functionality: Element) -> bool:
    return functionality.get(_PRESENCE) == 1 and functionality.get(_PRESENCE_TYPE) == 0


_FUNCTIONALITY_FIELDS = (
    _choice(
        "mode_after_reset",
        Text("Operation mode after reset", "Betriebsmodus nach Reset"),
        _MODE_AFTER_RESET,
        (
            Choice(
                0,
                Text(
                    "Restore operation mode before reset",
                    "Betriebsmodus vor Reset wiederherstellen",
                ),
            ),
            Choice(1, Text("Convenience operation", "Komfortbetrieb")),
            Choice(2, Text("Standby-operation", "Standby-Betrieb")),
            Choice(3, Text("Night operation", "Nachtbetrieb")),
            Choice(
                4, Text("Frost-/heat protection operation", "Frost-/Hitzeschutzbetrieb")
            ),
        ),
    ),
    _choice(
        "presence_detection",
        Text("Presence detection", "Anwesenheitserfassung"),
        _PRESENCE,
        (
            Choice(0, Text("None", "Keine")),
            Choice(1, Text("Presence object", "Präsenzobjekt")),
        ),
    ),
    _choice(
        "presence_type",
        Text("Type of presence", "Art der Präsenz"),
        _PRESENCE_TYPE,
        (
            Choice(0, Text("Presence key", "Präsenztaste")),
            Choice(1, Text("Presence detector", "Präsenzmelder")),
        ),
        visible=lambda functionality: functionality.get(_PRESENCE) == 1,
    ),
    _choice(
        "comfort_extension",
        Text("Comfort extension", "Komfortverlängerung"),
        _EXTENSION,
        _NO_YES,
        visible=_presence_key,
    ),
    _integer(
        "comfort_extension_length",
        Text(
            "Length of comfort prolongation (1..255) * 1 min",
            "Dauer der Komfortverlängerung (1..255) * 1 min",
        ),
        _EXTENSION_LENGTH,
        1,
        255,
        visible=lambda functionality: (
            _presence_key(functionality) and bool(functionality.get(_EXTENSION))
        ),
    ),
)

_POLARITY = (
    Choice(0, Text("Inverted", "Invertiert")),
    Choice(1, Text("Normal", "Normal")),
)


def _output_shown(heating: bool) -> Callable[[Element], bool]:
    def shown(controller: Element) -> bool:
        uses = _heats(controller) if heating else _cools(controller)
        return uses and not _common(controller)

    return _of_controller(shown)


_OUTPUT_FIELDS = (
    _integer(
        "automatic_transmission",
        Text(
            "Automatic transmission at modification by (0..100) * 1%; 0 = inactive",
            "Automatisches Senden bei Änderung um  (0..100) * 1%; 0 = inaktiv",
        ),
        _AUTO_SEND,
        0,
        100,
        visible=_of_controller(lambda controller: _CONTINUOUS in _controls(controller)),
    ),
    _integer(
        "switching_cycle_time",
        Text(
            "Cycle time of the switching variable (1..255) * 1 min",
            "Zykluszeit der schaltenden Stellgröße (1..255) * 1 min",
        ),
        _SWITCHING_CYCLE,
        1,
        255,
        visible=_of_controller(lambda controller: _PWM in _controls(controller)),
    ),
    _integer(
        "transmission_cycle_time",
        Text(
            "Cycle time for automatic transmission (0..255) * 1 min; 0 = inactive",
            "Zykluszeit für automatisches Senden (0..255) * 1 min; 0 = inaktiv",
        ),
        _SENDING_CYCLE,
        0,
        255,
        visible=_of_controller(
            lambda controller: any(control != _PWM for control in _controls(controller))
        ),
    ),
    _choice(
        "heating_output",
        Text("Output of the variable heating", "Ausgabe der Stellgröße Heizen"),
        _HEATING_OUTPUT,
        _POLARITY,
        visible=_output_shown(heating=True),
    ),
    _choice(
        "cooling_output",
        Text("Output of the variable cooling", "Ausgabe der Stellgröße Kühlen"),
        _COOLING_OUTPUT,
        _POLARITY,
        visible=_output_shown(heating=False),
    ),
    _choice(
        "common_output",
        Text("Output of variable", "Ausgabe der Stellgröße"),
        _HEATING_OUTPUT,
        _POLARITY,
        visible=_of_controller(_common),
        changed=lambda outputs, old: outputs.put(
            _COOLING_OUTPUT, outputs.get(_HEATING_OUTPUT)
        ),
    ),
    _choice(
        "heating_message",
        Text("Indication heating", "Meldung Heizen"),
        _HEATING_MESSAGE,
        _NO_YES,
        visible=_heats_by_controller,
    ),
    _choice(
        "cooling_message",
        Text("Indication cooling", "Meldung Kühlen"),
        _COOLING_MESSAGE,
        _NO_YES,
        visible=_cools_by_controller,
    ),
    _choice(
        "status",
        Text("Status controller", "Status Regler"),
        _STATUS,
        (
            Choice(0, Text("No status", "Kein Status")),
            Choice(1, Text("Controller general", "Regler allgemein")),
            Choice(
                2, Text("Transmit individual state", "Einzelnen Zustand übertragen")
            ),
        ),
    ),
    _choice(
        "single_status",
        Text("Single state", "Einzel Status"),
        _SINGLE_STATUS,
        tuple(
            Choice(value, text)
            for value, text in enumerate(
                (
                    Text("Convenience operation activated", "Komfortbetrieb aktiv"),
                    Text("Standby-operation activated", "Standby-Betrieb aktiv"),
                    Text("Night operation activated", "Nachtbetrieb aktiv"),
                    Text("Frost-/heat protection active", "Frost-/Hitzeschutz aktiv"),
                    Text("Controller blocked", "Regler gesperrt"),
                    Text("Heating / Cooling", "Heizen / Kühlen"),
                    Text("Controller inactivated", "Regler inaktiv"),
                    Text("Frost alarm", "Frostalarm"),
                )
            )
        ),
        visible=lambda outputs: outputs.get(_STATUS) == 2,
    ),
)

CLASSES = (
    ElementClass(
        _CONTROLLER,
        Text("Room temperature controller function", "Raumtemperaturregler-Funktion"),
        _CONTROLLER_FIELDS,
        chain=3,
        objects=_controller_objects,
        created=lambda controller: _put_all(controller, _CONTROLLER_DEFAULTS),
    ),
    ElementClass(
        _SETPOINTS,
        Text("Setpoints", "Sollwerte"),
        _SETPOINT_FIELDS,
        chain=1,
        objects=_setpoint_objects,
        created=lambda setpoints: _put_all(setpoints, _SETPOINT_DEFAULTS),
    ),
    ElementClass(
        _FUNCTIONALITY,
        Text("Functionality", "Funktionalität"),
        _FUNCTIONALITY_FIELDS,
        objects=lambda functionality: (
            [_PRESENCE_OBJECT] if functionality.get(_PRESENCE) == 1 else []
        ),
        created=lambda functionality: _put_all(functionality, _FUNCTIONALITY_DEFAULTS),
    ),
    ElementClass(
        _OUTPUTS,
        Text(
            "Manipulated variable and status output", "Stellgrößen- und Status-Ausgabe"
        ),
        _OUTPUT_FIELDS,
        objects=_output_objects,
        created=lambda outputs: _put_all(outputs, _OUTPUT_DEFAULTS),
    ),
)
