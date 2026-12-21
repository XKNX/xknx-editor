"""Part 11: the parameter blocks of the display unit in the main controller (general settings,
display lines, light scenes, alarms, call system and room temperature).

The blocks are built from the first display unit record. The display lines, the alarms and
the call system's text take data point numbers from one counter starting at 1, in this order;
a register that carries a data point gets the number + 0x39.
"""

from __future__ import annotations

from collections.abc import Container, Iterable, Mapping, Sequence
from dataclasses import dataclass

from xknxeditor.vendor.lkext.records import Record, RecordType
from xknxeditor.vendor.lkext.smartsensor.compiler.framework import (
    RBG,
    ComObject,
    CompilerError,
    Context,
    Module,
    Register,
    Source,
    Step,
    Timer,
    Variable,
    enum_text,
)

__all__ = ["rbg"]

T = RecordType

_UNUSED = 0xFFFF
_NO_DATAPOINT = -1
_REGISTER_DATAPOINT = 0x39
_ALARM_REGISTER = -2
_CALL_TEXT_REGISTER = -3
_MAX_TIMERS = 12
_MAX_VARIABLES = 21
_TOO_MANY_TIMERS = "Zu viele Timer für Raumbediengerät"
_TOO_MANY_VARIABLES = "Zu viele Variablen für Raumbediengerät"
_PARENT_TEXT = "Suchfehler: Src->Find<int>(Handle, nParent)"
_INVALID_OBJECT = "Ungültiger Objekttyp!"
# Object data formats (Param8): 1 bit or 1 byte.
_DATA_FORMATS = {1: 0, 8: 1}

# General parameters: object function -> slot (and the object's value).
_GENERAL_OBJECTS = {
    0x3E: 0,
    0x1E: 1,
    0x0D: 2,
    0x26: 3,
    0x29: 4,
    0x2D: 5,
    0x2B: 6,
    0x2C: 7,
    0x2A: 8,
    0x2E: 9,
    0x2F: 10,
    0x30: 11,
    0x32: 12,
    0x31: 13,
    0x33: 14,
    0x34: 15,
    0x36: 16,
    0x35: 17,
    0x39: 18,
    0x3D: 18,
    0x3A: 19,
    0x3B: 20,
    0x3C: 21,
    0x37: 22,
    0x38: 23,
}
_MAX_GENERAL_OBJECTS = 23
_MASTER_OBJECT = 0x3E
_BRIGHTNESS_OBJECT = 0x2C
_GENERAL_TYPE_TEXT = (
    "Ungültiger Objekttyp für allgemeine Raumbediengerät-Parameter gefunden "
)
_CONTROLLER_STATUS_VARIABLE = ((0x0B, "wNrMerkerReglerStatVar"),)

# Display lines. The function records a line reads, in reading order.
_LINE_FUNCTIONS = (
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
_LINES_PER_PAGE = 12
_LEVEL0_PLAIN = frozenset((0, 2, 3, 4))
_LEVEL0_DATAPOINT = 1
_LEVEL0_CODE = 4
_LEVEL1_PLAIN = frozenset((0, 1, 2, 3, 0x0C))
_LEVEL1_CODES = {5: 0x0D, 6: 0x0E, 7: 0x0F, 8: 0x10, 0x0A: 0x13, 0x0B: 0x14}
_VALUE_LINE, _FEEDBACK_LINE, _SCENE_LINE, _ACCESS_LINE = 4, 9, 0x0A, 0x0D
_PLAIN_VALUE_FORMATS = frozenset((0, 1, 2, 3, 5))
_NUMBER_VALUE_FORMAT = 4
_EIS_CODES = {2: 4, 3: 5, 4: 6, 6: 7, 7: 8, 9: 9, 0x0A: 0x0A, 0x0D: 0x0B, 0x0E: 0x0C}
_FEEDBACK_CODES = {0: 0x12, 1: 0x11}
_ACCESS_TEXT_CODE = 0x16
_ACCESS_STATUS_CODES = {4: 0x17, 5: 0x18, 6: 0x19, 7: 0x1A}
_LINE_MAIN_OBJECTS = frozenset(
    (0x03, 0x09, 0x0B, 0x0F, 0x10, 0x13, 0x28, *range(0x3F, 0x48))
)
_LINE_STATUS_OBJECTS = frozenset((0x0C, 0x12, 0x27))
_LINE_OTHER_OBJECT = 0x18
_LINE_OBJECT_VALUE = 0x20

# Light scenes.
_SCENE_FUNCTIONS = 12
_SCENE_FUNCTION_GROUPS = (0x93, 0xA0, 0xAD)
_SCENE_EXTRA_OBJECT = 0x14
_SCENE_FUNCTION_VALUE = 0x200
_SCENE_EXTRA_VALUE = 0x220
_SCENE_VALUE = 0x20F
_SCENES = 8
_MAX_SCENE_OBJECTS = 21
_SCENE_TYPE_TEXT = "Ungültiger Objekttyp für Lichtszenenfunktion gefunden "
_SCENE_DELAY_TIMER = ((0x12, "wNrLichtszVerzTimer"),)
_SCENE_STATUS_VARIABLE = ((9, "wNrLichtszStatusVar"),)

# Alarms.
_ALARMS = 12
_ACKNOWLEDGE_OBJECT = 0x18
_ALARM_VALUE = 0x22F

# Call system: object function -> slot.
_CALL_OBJECTS = {0x90: 0, 0x91: 1, 0x18: 2}
_CALL_TEXT_OBJECT = 0x91
_CALL_VALUE = 0x240
_CALL_TEXT_DATAPOINTS = 4
_NO_CALL_TEXT = 0xFF
_CALL_VARIABLES = (
    (5, "wNrZwSpeicherTextZ1Var"),
    (6, "wNrZwSpeicherTextZ2Var"),
    (7, "wNrZwSpeicherTextZ3Var"),
    (8, "wNrZwSpeicherTextZ4Var"),
    (10, "wNrSchreibPosTextVar"),
)
_CALL_MESSAGES = 5

# Room temperature: object function -> slot.
_TEMPERATURE_OBJECTS = {0x49: 0, 0x48: 1}
_TEMPERATURE_VALUE = 0x250
_TEMPERATURE_TIMERS = (
    (0x10, "wNrZyklischSendenTimer"),
    (0x11, "wNrZyklischAbfragenTimer"),
)
_TEMPERATURE_VARIABLES = (
    (0, "wNrExtTempVar"),
    (1, "wNrIntTempVar"),
    (2, "wNrMittelTempVar"),
    (3, "wNrAbwBisSendenVar"),
    (4, "wNrZaehlerMittelwBildVar"),
)
_INTERNAL_SENSOR, _EXTERNAL_SENSOR, _BOTH_SENSORS = 0, 1, 2
# Weight of the internal sensor for the shares 10 % to 90 %.
_SENSOR_MIX = (0x1A, 0x33, 0x4D, 0x66, 0x80, 0x99, 0xB3, 0xCC, 0xE6)
# Minutes are written in 10 s units.
_MINUTE = 6


def rbg(ctx: Context) -> Mapping[str, Step]:
    """Reads the display unit's records."""
    unit = _DisplayUnit.read(ctx)
    return {
        "rbg_lines": unit.build_lines,
        "rbg_alarm": unit.build_alarms,
        "rbg_call_system": unit.build_call_system,
        "rbg_general": unit.build_general,
        "rbg_light_scenes": unit.build_light_scenes,
        "rbg_temperature": unit.build_temperature,
    }


@dataclass(frozen=True)
class _Line:
    """A display line of level 0 (``Param5`` is its function) or level 1 (``Param4``)."""

    record: Record
    line_id: int
    level0: bool

    @property
    def function(self) -> int:
        params = self.record.params
        return _s8(params[4] if self.level0 else params[3])


@dataclass(eq=False)
class _DisplayUnit:
    """The records of the display unit and the next data point number."""

    ctx: Context
    module: Module
    unit: Record
    display: tuple[Record, Record]
    system: Record
    level0: Record
    functions: dict[RecordType, list[Record]]
    lines: list[_Line]
    scene_function: Record | None
    scenes: list[Record]
    alarms: list[Record]
    call_system: Record
    temperature: Record
    next_datapoint: int = 1

    @classmethod
    def read(cls, ctx: Context) -> _DisplayUnit:
        source = ctx.source
        unit = _first(
            source,
            T.ROOM_CONTROL_UNIT,
            "Suchfehler: Src->Find<int>(Typ, ncIopRaumbediengeraet)",
        )[0]
        display = _first(
            source, T.DISPLAY, "Suchfehler: Src->Find<int>(Typ, ncIopDisplay)"
        )
        if len(display) < 2:
            raise CompilerError(
                f"Display record {display[0].handle} has no continuation"
            )
        system = _first(
            source, T.SYSTEM, "Suchfehler: Src->Find<int>(typ, ncIopSystem)"
        )[0]
        module = ctx.modules_of(RBG)[0]
        level0 = _members(source, module, T.DISPLAY_LEVEL_0)
        if not level0:
            raise CompilerError("The display unit has no display level 0 record")
        source.chain(level0[0])
        functions = {t: _members(source, module, t) for t in _LINE_FUNCTIONS}
        for record in (r for records in functions.values() for r in records):
            source.chain(record)
        scene_functions = _members(source, module, T.SCENE_FUNCTION)
        if scene_functions:
            source.chain(scene_functions[0])
        scenes = _members(source, module, T.SCENE)
        alarms = _members(source, module, T.ALARM_MESSAGE)
        for record in (*scenes, *alarms):
            source.chain(record)
        call_system = _first(
            source, T.CALL_SYSTEM, "dmParent->Find<int>(ncIOPRufsystem)"
        )[0]
        messages = [
            r
            for r in source.children(call_system.handle)
            if r.record_type == T.CALL_SYSTEM_MESSAGE
        ]
        for message in messages[:_CALL_MESSAGES]:
            if message.next:
                source.find(
                    message.next, "Suchfehler: Src->Find<int>('Handle', Ds.Next, Ds2)"
                )
        temperature = _first(
            source, T.ROOM_TEMPERATURE, "Find<int>(Typ,ncIopRaumTempMessung)"
        )[0]
        return cls(
            ctx,
            module,
            unit,
            (display[0], display[1]),
            system,
            level0[0],
            functions,
            _read_lines(source, module),
            scene_functions[0] if scene_functions else None,
            sorted(scenes, key=lambda r: r.params[0]),
            alarms,
            call_system,
            temperature,
        )

    def build_general(self) -> None:
        """``UserParameterRBGAllgemein``: the objects of the display unit, its display, its
        display level 0 and the system record, the display and alarm settings."""
        owners = {
            self.unit.handle,
            self.display[0].handle,
            self.level0.handle,
            self.system.handle,
        }
        slots = [_UNUSED] * 24
        master = brightness = 0
        for obj in _owned(
            self.ctx.objects,
            owners,
            _MAX_GENERAL_OBJECTS,
            "Zu viele Objekte für allg. Raumbediengeräteparameter",
        ):
            slot = _GENERAL_OBJECTS.get(obj.function)
            if slot is None:
                raise CompilerError(
                    f"Object {obj.number} has the unknown function {obj.function}",
                    enum_text("TEnumObjectIdentifier", obj.function),
                )
            if obj.function == _MASTER_OBJECT:
                master = _data_format(obj, _GENERAL_TYPE_TEXT)
            elif obj.function == _BRIGHTNESS_OBJECT:
                brightness = _data_format(obj, _GENERAL_TYPE_TEXT)
            slots[slot] = obj.number
            obj.module_index = self.module.index
            obj.value = slot
        (status,) = _numbers(
            self._variables(), _CONTROLLER_STATUS_VARIABLE, self.module.index
        )
        display, more = self.display[0].params, self.display[1].params
        level0, system = self.level0, self.system
        polarity = (
            _zero(display[4]) << 7
            | _zero(display[8]) << 6
            | _zero(display[9]) << 5
            | brightness << 4
            | _zero(display[12]) << 3
            | _zero(display[15]) << 2
            | _zero(display[16]) << 1
            | _zero(display[17])
        )
        flags = (
            _zero(display[18]) << 7
            | _zero(more[5]) << 6
            | _zero(more[10]) << 5
            | master << 3
            | system.bools[2] << 2
            | system.bools[5] << 1
            | system.bools[3]
        )
        knob = _s8(more[4])
        if knob not in (0, 1, 2):
            raise CompilerError(
                f"Display record {self.display[1].handle} has the unknown knob lighting "
                f"{knob}",
                enum_text("TEnumDrehknopfBeleuchtung", knob),
            )
        backlight = _s8(display[6])
        if backlight not in (0, 1, 2, 3):
            raise CompilerError(
                f"Display record {self.display[0].handle} has the unknown backlight "
                f"{backlight}",
                enum_text("TEnumHintergrundBeleuchtung", backlight),
            )
        if _s8(more[12]) not in (0, 1):
            raise CompilerError(
                f"Display record {self.display[1].handle} has the unknown flag "
                f"{_s8(more[12])}",
                enum_text("TEnumBool", _s8(more[11])),
            )
        symbols = (
            knob
            | backlight << 2
            | level0.bools[8] << 4
            | level0.bools[7] << 5
            | level0.bools[6] << 6
            | (more[12] & 0xFF) << 7
        )
        data_format = _s8(level0.params[7])
        if data_format == 0:
            master_value = int(level0.bools[5])
        elif data_format == 1:
            master_value = level0.params[8] & 0xFF
        else:
            raise CompilerError(
                f"Display level 0 record {level0.handle} has the unknown data format "
                f"{data_format}",
                enum_text("TEnumDatenformat", data_format),
            )
        alarm_value = (
            system.params[6] & 0xFF if system.bools[3] else int(system.bools[4])
        )
        self.ctx.blocks["UserParameterRBGAllgemein"].add(
            _words(self.module.descriptor.module_type)
            + bytes((self.module.descriptor.byte2, self.module.descriptor.byte3))
            + _words(self._first_register())
            + bytes((polarity, flags, 0, symbols))
            + _words(*slots[:2])
            + bytes((master_value, alarm_value))
            + _words(*slots[2:], status, _UNUSED)
        )

    def build_lines(self) -> None:
        """``UserParameterRBGZeilen``: 8 bytes per display line with a data point, in the
        order of the line ids."""
        block = self.ctx.blocks["UserParameterRBGZeilen"]
        for line in self.lines:
            if (entry := self._line(line)) is not None:
                block.add(entry)

    def build_alarms(self) -> None:
        """``UserParameterRBGAlarm``: per alarm its acknowledge object, its data point and
        whether its flag (``Param16``) is off."""
        if len(self.alarms) > _ALARMS:
            raise CompilerError(f"The display unit has more than {_ALARMS} alarms")
        acknowledge = [0] * _ALARMS
        datapoints = [1] * _ALARMS
        flags = 0
        for index, alarm in enumerate(self.alarms):
            objects = _owned(
                self.ctx.objects,
                {alarm.parent},
                2,
                "Zu viele Objekte für eine Verknüpfung",
            )
            datapoint: int | None = None
            for obj in objects:
                obj.module_index = self.module.index
            for obj in objects:
                if obj.function == _ACKNOWLEDGE_OBJECT:
                    acknowledge[index] = obj.number
                    obj.value = _ALARM_VALUE + index + 1
                    datapoints[index] = self.next_datapoint & 0xFF
                    datapoint = self._take_datapoint(1)
            if datapoint is None:
                raise CompilerError(
                    f"Alarm {alarm.handle} has no acknowledge object",
                    "Kein passendes Quittierungsobjekt für Alarm gefunden ",
                )
            registers = [
                r
                for r in self.ctx.registers
                if r.record.parent == alarm.parent and r.datapoint == _ALARM_REGISTER
            ]
            if len(registers) > 1:
                raise CompilerError(
                    f"Alarm {alarm.handle} has several registers",
                    "Zu viele Register für einen Alarm",
                )
            for register in registers:
                self._claim(register, datapoint + _REGISTER_DATAPOINT)
            flag = _s8(alarm.params[15])
            if flag not in (0, 1):
                raise CompilerError(
                    f"Alarm {alarm.handle} has the unknown flag {flag}",
                    enum_text("TEnumBool", flag),
                )
            flags |= (flag == 0) << index
        self.ctx.blocks["UserParameterRBGAlarm"].add(
            _words(*acknowledge)
            + bytes((value - 1) & 0xFF for value in datapoints)
            + bytes((flags & 0xFF, flags >> 8))
        )

    def build_call_system(self) -> None:
        """``UserParameterRBGRufsystem``: the call system's objects, the first data point of
        its text and its variables; numbers its text registers."""
        index = self.module.index
        slots = [_UNUSED] * len(_CALL_OBJECTS)
        text = _NO_CALL_TEXT
        for obj in _owned(
            self.ctx.objects,
            {self.call_system.handle},
            3,
            "Zu viele Objekte für Rufsystem",
        ):
            slot = _CALL_OBJECTS.get(obj.function)
            if slot is None:
                raise _invalid_object(obj)
            slots[slot] = obj.number
            obj.module_index = index
            obj.value = _CALL_VALUE + slot
            if obj.function == _CALL_TEXT_OBJECT:
                text = self.next_datapoint & 0xFF
                self._take_datapoint(_CALL_TEXT_DATAPOINTS)
        numbers = _numbers(self._variables(), _CALL_VARIABLES, index)
        registers = [
            r
            for r in self.ctx.registers
            if r.record.parent == self.unit.handle
            and r.datapoint == _CALL_TEXT_REGISTER
        ]
        if len(registers) > _CALL_TEXT_DATAPOINTS:
            raise CompilerError(
                f"The call system has more than {_CALL_TEXT_DATAPOINTS} text registers",
                "Zu viele Register für einen Ruftext",
            )
        for offset, register in enumerate(registers):
            datapoint = text + offset + _REGISTER_DATAPOINT
            self._claim(register, _NO_DATAPOINT if text == _NO_CALL_TEXT else datapoint)
        self.ctx.blocks["UserParameterRBGRufsystem"].add(
            _words(*slots) + bytes((text, 0xFF)) + _words(*numbers)
        )

    def build_light_scenes(self) -> None:
        """``UserParameterRBGLichtszenen``: the scene function's objects and their data
        formats, the scene objects and polarities, the status variable and the delay timer."""
        index = self.module.index
        function = self.scene_function
        functions = [_UNUSED] * _SCENE_FUNCTIONS
        formats = 0
        extra = _UNUSED
        objects = _owned(
            self.ctx.objects,
            {function.handle if function else 0},
            _MAX_SCENE_OBJECTS,
            "Zu viele Objekte für die Lichtszenenfkt",
        )
        for obj in objects:
            obj.module_index = index
        for obj in objects:
            slot = _scene_function_slot(obj.function)
            if slot is not None:
                functions[slot] = obj.number
                formats = _set_bit(formats, slot, _data_format(obj, _SCENE_TYPE_TEXT))
                obj.value = _SCENE_FUNCTION_VALUE + slot
            elif obj.function == _SCENE_EXTRA_OBJECT:
                extra = obj.number
                obj.value = _SCENE_EXTRA_VALUE
            else:
                raise CompilerError(
                    f"Object {obj.number} has the unknown function {obj.function}",
                    _SCENE_TYPE_TEXT,
                )
        scenes = [_UNUSED] * _SCENES
        polarities = 0
        for scene in self.scenes:
            number = scene.params[0]
            if not 1 <= number <= _SCENES:
                raise CompilerError(
                    f"Light scene {scene.handle} has the number {number}"
                )
            polarity = _s8(scene.params[3])
            if polarity not in (0, 1):
                raise CompilerError(
                    f"Light scene {scene.handle} has the unknown polarity {polarity}",
                    enum_text("TEnumPolaritaetObjekt", polarity),
                )
            polarities = _set_bit(polarities, number - 1, polarity == 0)
            for obj in self.ctx.objects:
                if obj.record.parent == scene.handle:
                    scenes[number - 1] = obj.number
                    obj.value = _SCENE_VALUE + number
        (delay,) = _numbers(self._timers(), _SCENE_DELAY_TIMER, index)
        (status,) = _numbers(self._variables(), _SCENE_STATUS_VARIABLE, index)
        self.ctx.blocks["UserParameterRBGLichtszenen"].add(
            bytes(
                (
                    function.params[2] & 0xFF if function else 0,
                    polarities,
                    formats & 0xFF,
                    formats >> 8,
                )
            )
            + _words(*functions, *scenes, extra, status, delay)
        )

    def build_temperature(self) -> None:
        """``UserParameterRBGTemperatur``: the temperature objects, the sensor weighting, the
        offsets and times of the room temperature record, its timers and variables."""
        record = self.temperature
        index = self.module.index
        slots = [_UNUSED] * len(_TEMPERATURE_OBJECTS)
        for obj in _owned(
            self.ctx.objects,
            {record.handle},
            2,
            "Zu viele Objekte für Temperaturerfassung",
        ):
            slot = _TEMPERATURE_OBJECTS.get(obj.function)
            if slot is None:
                raise _invalid_object(obj)
            slots[slot] = obj.number
            obj.module_index = index
            obj.value = _TEMPERATURE_VALUE + slot
        timers = _numbers(self._timers(), _TEMPERATURE_TIMERS, index)
        variables = _numbers(self._variables(), _TEMPERATURE_VARIABLES, index)
        params = record.params
        sensors = params[2] & 0xFF
        if sensors == _INTERNAL_SENSOR:
            mix = 0xFF
        elif sensors == _EXTERNAL_SENSOR:
            mix = 0x00
        elif sensors == _BOTH_SENSORS:
            share = _s8(params[3])
            if not 0 <= share < len(_SENSOR_MIX):
                raise CompilerError(
                    f"Room temperature record {record.handle} has the unknown weighting "
                    f"{share}",
                    enum_text("TEnumMesswertbildungInternExtern", share),
                )
            mix = _SENSOR_MIX[share]
        else:
            raise CompilerError(
                f"Room temperature record {record.handle} has the unknown sensing "
                f"{_s8(sensors)}",
                enum_text("TEnumTemperaturErfassung", _s8(sensors)),
            )
        self.ctx.blocks["UserParameterRBGTemperatur"].add(
            _words(*slots)
            + bytes((mix, params[4] & 0xFF, params[5] & 0xFF, params[7] & 0xFF))
            + _words(
                (params[8] & 0xFFFF) * _MINUTE,
                (params[6] & 0xFFFF) * _MINUTE,
                *timers,
                *variables,
            )
        )

    def _line(self, line: _Line) -> bytes | None:
        """The line's entry, or None for a line without a data point. Takes the line's data
        point and gives it to the line's objects and register."""
        handle = line.record.handle
        function = line.function
        position = _UNUSED
        selector = (0, 0)
        if line.level0:
            if function in _LEVEL0_PLAIN:
                return None
            if function != _LEVEL0_DATAPOINT:
                raise CompilerError(
                    f"Display line {handle} has the unknown function {function}",
                    enum_text("TEnumZeilenFunktion", function),
                )
        elif function in _LEVEL1_PLAIN:
            return None
        elif function == _VALUE_LINE:
            for element in self._elements(T.FUNCTION_VALUE, handle):
                selector = (_s8(element.params[12]), 0)
                value_format = _s8(element.params[11])
                if value_format == _NUMBER_VALUE_FORMAT:
                    position = element.params[15] & 0xFFFF
                elif value_format in _PLAIN_VALUE_FORMATS:
                    position = _UNUSED
                else:
                    raise CompilerError(
                        f"Value function {element.handle} has the unknown format "
                        f"{value_format}",
                        enum_text("TEnumEis6AnzeigeFormat", value_format),
                    )
        elif function == _FEEDBACK_LINE:
            for element in self._elements(T.FUNCTION_ASCII, handle):
                selector = (_s8(element.params[9]), 0)
        elif function == _SCENE_LINE:
            for element in self._elements(T.FUNCTION_SCENE, handle):
                position = (element.params[8] - 1) & 0xFFFF
        elif function == _ACCESS_LINE:
            for element in self._elements(T.FUNCTION_ACCESS_CONTROL, handle):
                selector = (_s8(element.params[8]), _s8(element.params[9]))
        elif function not in _LEVEL1_CODES:
            raise CompilerError(
                f"Display line {handle} has the unknown function {function}",
                enum_text("TEnumFunktion", function),
            )
        datapoint = self._take_datapoint(1)
        main = status = _UNUSED
        objects = _owned(
            self.ctx.objects, {handle}, 2, "Zu viele Objekte für eine Zeile"
        )
        for obj in objects:
            obj.module_index = self.module.index
        for obj in objects:
            value = (datapoint - 1) * 2 + _LINE_OBJECT_VALUE
            if obj.function in _LINE_MAIN_OBJECTS:
                main = obj.number
                obj.value = value
            elif obj.function in _LINE_STATUS_OBJECTS:
                status = obj.number
                obj.value = value + 1
            elif obj.function != _LINE_OTHER_OBJECT:
                raise CompilerError(
                    f"Object {obj.number} has the unknown function {obj.function}",
                    "Ungültiger Objekttyp für Zeile gefunden ",
                )
        registers = [
            r
            for r in self.ctx.registers
            if r.record.parent == handle and r.datapoint != _ALARM_REGISTER
        ]
        if len(registers) > 1:
            raise CompilerError(
                f"Display line {handle} has several registers",
                "Zu viele Register für eine Zeile",
            )
        for register in registers:
            self._claim(register, datapoint + _REGISTER_DATAPOINT)
        code = _LEVEL0_CODE if line.level0 else _line_code(function, *selector)
        return bytes((code, line.line_id & 0xFF)) + _words(position, main, status)

    def _elements(self, record_type: RecordType, handle: int) -> list[Record]:
        return [r for r in self.functions[record_type] if r.parent == handle]

    def _take_datapoint(self, count: int) -> int:
        number = self.next_datapoint
        self.next_datapoint = (number + count) & 0xFFFF
        return number

    def _claim(self, register: Register, datapoint: int) -> None:
        register.module_index = self.module.index
        register.datapoint = datapoint
        register.number = datapoint & 0xFF

    def _timers(self) -> list[Timer]:
        return _owned(
            self.ctx.timers, {self.unit.handle}, _MAX_TIMERS, _TOO_MANY_TIMERS
        )

    def _variables(self) -> list[Variable]:
        return _owned(
            self.ctx.variables, {self.unit.handle}, _MAX_VARIABLES, _TOO_MANY_VARIABLES
        )

    def _first_register(self) -> int:
        """The position of the display unit's first register in the register table."""
        ordered = sorted(self.ctx.registers, key=lambda r: (r.module_offset, r.number))
        return next(
            (
                position
                for position, register in enumerate(ordered)
                if register.module_index == self.module.index
                and register.module_offset == self.module.register_base
            ),
            0,
        )


def _read_lines(source: Source, module: Module) -> list[_Line]:
    """The display lines, sorted by line id: level 0 lines ``Param1 - 1``, level 1 lines
    12 per page of the level 1 line they are nested in, from 4."""
    lines: list[_Line] = []
    for record in _members(source, module, T.DISPLAY_LEVEL_0_LINE):
        source.chain(record)
        lines.append(_Line(record, record.params[0] - 1, True))
    for record in _members(source, module, T.LINE):
        source.chain(record)
        menu = source.find(record.parent, _PARENT_TEXT)
        host = source.find(menu.parent, _PARENT_TEXT)
        page = host.params[0] if host.record_type == T.LINE else 0
        lines.append(
            _Line(record, _LINES_PER_PAGE * page + record.params[0] + 3, False)
        )
    return sorted(lines, key=lambda line: line.line_id)


def _line_code(function: int, selector: int, status: int) -> int:
    """The function code of a level 1 line with a data point."""
    if function == _VALUE_LINE:
        return _code(_EIS_CODES, selector, "TEnumEISTyp")
    if function == _FEEDBACK_LINE:
        return _code(_FEEDBACK_CODES, selector, "TEnumRueckmeldeArt")
    if function == _ACCESS_LINE:
        if selector == 0:
            return _ACCESS_TEXT_CODE
        if selector == 1:
            return _code(_ACCESS_STATUS_CODES, status, "TEnumStatusByte")
        raise CompilerError(
            f"An access control function has the unknown display {selector}",
            enum_text("TEnumAnzeigeArt", selector),
        )
    return _LEVEL1_CODES[function]


def _code(codes: Mapping[int, int], value: int, name: str) -> int:
    if value not in codes:
        raise CompilerError(
            f"A display line function has the unknown {name} {value}",
            enum_text(name, value),
        )
    return codes[value]


def _scene_function_slot(function: int) -> int | None:
    for first in _SCENE_FUNCTION_GROUPS:
        if first <= function < first + _SCENE_FUNCTIONS:
            return function - first
    return None


def _first(source: Source, record_type: int, vendor_text: str) -> list[Record]:
    """The first record of ``record_type`` and the records continuing it."""
    found = source.of_type(record_type)
    if not found:
        raise CompilerError(f"There is no record of type {record_type}", vendor_text)
    return source.chain(found[0])


def _members(source: Source, module: Module, record_type: int) -> list[Record]:
    return [r for r in source.of_type(record_type) if r.handle in module.members]


def _owned[E: (ComObject, Timer, Variable)](
    entries: Iterable[E], owners: Container[int], limit: int, vendor_text: str
) -> list[E]:
    """The entries whose record's parent is one of ``owners``, at most ``limit``."""
    found = [entry for entry in entries if entry.record.parent in owners]
    if len(found) > limit:
        raise CompilerError(f"More than {limit} entries for one function", vendor_text)
    return found


def _numbers[E: (Timer, Variable)](
    entries: Sequence[E], kinds: Sequence[tuple[int, str]], module_index: int
) -> list[int]:
    """The number of the last entry of each kind, which are claimed for ``module_index``.
    Every kind needs an entry; ``kinds`` pairs the kind with its name in the message."""
    numbers: dict[int, int] = {}
    for entry in entries:
        if any(entry.kind == kind for kind, _ in kinds):
            numbers[entry.kind] = entry.index
            entry.module_index = module_index
    for kind, name in kinds:
        if kind not in numbers:
            raise CompilerError(
                f"The display unit has no timer or variable of kind {kind:#x}",
                f"Keine Variable für {name} gefunden!",
            )
    return [numbers[kind] for kind, _ in kinds]


def _data_format(obj: ComObject, vendor_text: str) -> int:
    size = obj.record.params[7] & 0xFF
    if size not in _DATA_FORMATS:
        raise CompilerError(
            f"Object {obj.number} has the unknown size {size}", vendor_text
        )
    return _DATA_FORMATS[size]


def _invalid_object(obj: ComObject) -> CompilerError:
    return CompilerError(
        f"Object {obj.number} has the unknown function {obj.function}", _INVALID_OBJECT
    )


def _set_bit(bits: int, position: int, value: int) -> int:
    return bits & ~(1 << position) | int(value) << position


def _zero(value: int) -> int:
    return int(value & 0xFF == 0)


def _s8(value: int) -> int:
    value &= 0xFF
    return value - 0x100 if value & 0x80 else value


def _words(*values: int) -> bytes:
    return b"".join((value & 0xFFFF).to_bytes(2, "little") for value in values)
