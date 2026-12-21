"""Parts 12 and 13, the display controller: step ``rbge`` fills the ``UserParameterRBGe*`` and
``UserRBGe*`` blocks of a device with a display unit."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction

from xknxeditor.vendor.lkext.blob import DBStream
from xknxeditor.vendor.lkext.records import Record, RecordType
from xknxeditor.vendor.lkext.smartsensor.charset import CHARSET_SIZE
from xknxeditor.vendor.lkext.smartsensor.compiler.display_lines import (
    Line,
    Lines,
    LineWriter,
    has_datapoint,
    read_lines,
)
from xknxeditor.vendor.lkext.smartsensor.compiler.display_tables import (
    ONE,
    PERCENT,
    Datapoint,
    Texts,
    add_datapoint,
    choice,
    enum_error,
    float_bits,
    float_value,
    ftol,
    invalid_value,
    str_to_float,
    str_to_int,
    write_datapoints,
    write_register_table,
)
from xknxeditor.vendor.lkext.smartsensor.compiler.framework import (
    RBG,
    CompilerError,
    Context,
    Module,
    Source,
    Step,
)

__all__ = ["background_image", "display"]

T = RecordType

_LCD_FONT = b"LCDFont 1.0\0"
_LCD_IMAGE = b"LCD-Image 1.0"
_IMAGE_WIDTH = 133
_IMAGE_HEIGHT = 48
_IMAGE_SIZE = _IMAGE_WIDTH * _IMAGE_HEIGHT // 8
# Every bitmap row is read as 20 bytes, whatever the file's format.
_BITMAP_ROW = 20
# Only the pictures Image0 to Image9 are read from the data stream.
_PICTURES = 10
# First values of the 26 pairs of the converter table; the second ones run from -500 in steps of 200.
# fmt: off
_CURVE = (
    -1956, -1173, -391, 391, 1172, 1953, 2733, 3513, 4292, 5071, 5850, 6627, 7405,
    8182, 8959, 9735, 10510, 11286, 12060, 12835, 13608, 14382, 15155, 15927, 16699, 17470,
)
# fmt: on
_LIGHT = (1, 0, 2)  # LCD lighting of an alarm or a call: on, off, flashing
_ALARM_TIMES = {
    0x1B: 600,
    0x1E: 3000,
    0x1F: 6000,
    0x21: 18000,
    0x23: 36000,
    0x24: 54000,
}
_ALARM_FACTORS = (0x40233333, 0x3F355550)  # value formats 1 and 2, float32
_ACK_OBJECT = 0x18
_CALL_TEXT_OBJECT = 0x91
_CALL_TEXT_DATAPOINTS = 4
_CALL_MESSAGES = 5
_NO_CALL_TEXT = 0xFF
_SCENE_DATAPOINT = 0x95
_SCENE_SLOT = 0xA0
_SCENE_OUTPUT_SLOT = 0xAB
_OUTPUTS = 12
_SCENE_SIZE = 0x33
_PASSWORD = 1234
_SCENE_FACTOR = Fraction(2.55)
_VALUE_FACTORS = {1: PERCENT, 2: ONE}  # by value type: percent, raw byte


def display(ctx: Context) -> Mapping[str, Step]:
    """Reads the display controller's records; a device without display unit has none."""
    modules = ctx.modules_of(RBG)
    if not modules:
        return {}
    unit = _DisplayController.read(ctx, modules[0])
    return {"rbge": unit.build}


@dataclass(frozen=True)
class _Output:
    """An output of the scene function: its data type and value type, its name and its four
    value texts."""

    data_type: int = 0
    value_type: int = 0
    name: tuple[str, str] = ("", "")
    texts: tuple[str, ...] = ("", "", "", "")


@dataclass(frozen=True)
class _Alarm:
    record: Record
    condition: Record
    datapoint: int


@dataclass(eq=False)
class _DisplayController:
    ctx: Context
    unit: Record
    display: Record
    settings: Record
    lines: Lines
    texts: Texts
    level_0_flag: bool
    scene_value: int
    outputs: list[_Output]
    scenes: list[list[Record]]
    alarms: list[_Alarm]
    call_system: Record
    call_texts: list[tuple[list[str], list[str]]]
    call_base: int
    charset: bytes

    @classmethod
    def read(cls, ctx: Context, module: Module) -> _DisplayController:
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
        names = display[3].strings[2:4] if len(display) > 3 else ("NN", "nn")
        texts = Texts(*names)
        if ctx.charset is None or len(ctx.charset) < CHARSET_SIZE:
            raise CompilerError("The display needs the device's character set")
        level_0 = _members(source, module, T.DISPLAY_LEVEL_0)
        if not level_0:
            raise CompilerError("The display unit has no display level 0 record")
        source.chain(level_0[0])  # the records continuing it must exist
        lines = read_lines(source, module, display, texts)
        functions = _members(source, module, T.SCENE_FUNCTION)
        scene_function = source.chain(functions[0]) if functions else []
        alarms = [
            source.chain(record) for record in _members(source, module, T.ALARM_MESSAGE)
        ]
        call_system = _first(
            source, T.CALL_SYSTEM, "dmParent->Find<int>(ncIOPRufsystem)"
        )[0]
        alarm_datapoints, call_base = _number_datapoints(
            ctx, lines.lines, [a[0] for a in alarms], call_system
        )
        return cls(
            ctx=ctx,
            unit=unit,
            display=display[0],
            settings=display[1],
            lines=lines,
            texts=texts,
            level_0_flag=level_0[0].bools[3],
            scene_value=scene_function[0].params[2] if scene_function else 0,
            outputs=_outputs(scene_function),
            scenes=_scenes(source, module),
            alarms=[
                _Alarm(chain[0], _continuation(chain), number)
                for chain, number in zip(alarms, alarm_datapoints, strict=True)
            ],
            call_system=call_system,
            call_texts=_call_texts(source, call_system),
            call_base=call_base,
            charset=ctx.charset[:CHARSET_SIZE],
        )

    def build(self) -> None:
        blocks = self.ctx.blocks
        datapoints: list[Datapoint] = []
        unit, settings = self.unit.params, self.settings
        blocks["UserParameterRBGeDrehgeber"].add(
            bytes(
                (
                    0x1E,
                    0x05,
                    settings.params[6] & 0xFF,
                    settings.params[7] & 0xFF,
                    choice(
                        "TEnumEmpfindlichkeitDrehknopf", settings.params[8], (3, 2, 1)
                    ),
                    0x0A,
                    0x05,
                    0x0A,
                )
            )
        )
        block = blocks["UserParameterRBGePiezoSummer"]
        # Four tones, the last a repetition of the third ending in 0.
        for first, last in zip(
            (5, 9, 13, 13), (unit[8], unit[12], unit[16], 0), strict=True
        ):
            block.add_word(choice("TEnumTonhoehe", unit[first], (1000, 2000, 3000)))
            block.add_byte(choice("TEnumLautstaerke", unit[first + 1], (1, 1, 2, 3)))
            block.add_byte(unit[first + 2])
            block.add_byte(last)
        block = blocks["UserParameterRBGeADWandler"]
        block.add(b"\0\0\x0a\0\x70\x17\x04")
        for index, value in enumerate(_CURVE):
            block.add_word(value & 0xFFFF)
            block.add_word(-500 + 200 * index & 0xFFFF)
        self._display_block()
        blocks["UserParameterRBGeImage"].add(_image_block(self.ctx.image))
        self._indication_block()
        LineWriter(
            self.lines,
            self.texts,
            datapoints,
            frozenset(scene[0].params[0] for scene in self.scenes),
            self.level_0_flag,
        ).write(blocks["UserParameterRBGeZeilen"])
        self._scene_blocks(datapoints)
        for index, alarm in enumerate(self.alarms):
            self._alarm(index, alarm, datapoints)
        for index in range(_CALL_MESSAGES + 1):
            self._call(index, datapoints)
        blocks["UserParameterRBGePasswort"].add_byte(0)
        password = str_to_int(settings.strings[2])
        blocks["UserParameterRBGePasswortEEPROM"].add_word(
            (_PASSWORD if password is None else password) & 0xFFFF
        )
        blocks["UserParameterRBGeHeizungsUhrEEPROM"].add_byte(0xFF)
        write_datapoints(blocks["UserParameterRBGeDatenpunkt"], datapoints)
        self.texts.write(self.ctx)
        write_register_table(self.ctx)

    def _display_block(self) -> None:
        display, settings = self.display.params, self.settings
        standby = choice("TEnumStandbyModus", display[3], (0, 1, 1))
        if standby:
            standby = choice(
                "TEnumAutomatischZurDisplayEbene0", display[5], (2, 5, 10, 30, 60)
            )
        flags = settings.bools[4] | settings.bools[3] << 1
        block = self.ctx.blocks["UserParameterRBGeDisplay"]
        block.add(
            bytes(
                (
                    0x00,
                    0x05,
                    choice("TEnumSprachenVorgabe", settings.params[9], (0, 1)),
                    choice("TEnumKontrast", display[14], (20, 40, 60)),
                    choice(
                        "TEnumAutomatischZurDisplayEbene0",
                        settings.params[3],
                        (0, 2, 5, 10, 30, 60),
                    ),
                    standby,
                    0x64,
                    flags,
                )
            )
        )
        block.add(_LCD_FONT + b"\x00\x01\x08\x06\x0a" + self.charset)

    def _indication_block(self) -> None:
        display, unit = self.display.params, self.unit
        lighting = any(
            o.record.parent == self.display.handle and o.function == 0x2D
            for o in self.ctx.objects
        )
        date_format, date_order = choice(
            "TEnumDatumFormat", unit.params[3], ((1, 0), (1, 1), (2, 0), (2, 1))
        )
        time = choice("TEnumUhrzeitFormat", unit.params[4], (0, 1))
        time |= 1 << 1 | unit.bools[3] << 2
        block = self.ctx.blocks["UserParameterRBGeAnzeige"]
        block.add(
            bytes(
                (
                    0x08,
                    0x00,
                    choice(
                        "TEnumHintergrundBeleuchtung",
                        display[6],
                        (0, 1, 5 if lighting else 2, 3),
                    ),
                    choice(
                        "TEnumDauerLcdBeleuchtung", display[7], (1, 3, 5, 10, 30, 60)
                    ),
                    choice(
                        "TEnumBeleuchtungsstaerkeVorgabe", display[10], (0x80, 0xA0)
                    ),
                )
            )
        )
        block.add_word(1000)
        block.add_word(1000)
        block.add(bytes((date_format | 1 << 3 | date_order << 5, time)))

    def _scene_blocks(self, datapoints: list[Datapoint]) -> None:
        blocks = self.ctx.blocks
        blocks["UserParameterRBGeSzenen"].add_byte(self.scene_value)
        block = blocks["UserParameterRBGeSzenenEEPROM"]
        written = 0
        for scene in self.scenes:
            record = scene[0]
            gap = (record.params[0] - 1 - written) & 0xFFFF
            block.fill(0xFF, gap * _SCENE_SIZE & 0xFFFF)
            written += gap + 1
            self.texts.set_line(
                _SCENE_SLOT + record.params[0], record.strings[3], record.strings[4]
            )
            block.add(self._scene(scene))
        for index, output in enumerate(self.outputs):
            if output.data_type not in (1, 2, 3):
                raise enum_error("TEnumDatentypAusgang", output.data_type)
            value_output = output.data_type == 2
            value, factor = 0, ONE
            if value_output:
                if output.value_type not in _VALUE_FACTORS:
                    raise enum_error("TEnumWerteTyp", output.value_type)
                factor = _VALUE_FACTORS[output.value_type]
            else:
                value = self.texts.add_enums(*output.texts)
            for datapoint in datapoints:
                if datapoint.number == _SCENE_DATAPOINT + index:
                    datapoint.kind, datapoint.aux = (
                        int(value_output),
                        int(not value_output),
                    )
                    datapoint.value = value
                    datapoint.words = [0, 0xFF, 0, factor, ONE, ONE]
            self.texts.set_line(_SCENE_OUTPUT_SLOT + index, *output.name)

    def _scene(self, scene: Sequence[Record]) -> bytes:
        """A scene entry: its 12 output values and the mask of the outputs it sets."""
        entry = bytearray((1,))
        mask = 0
        for index, output in enumerate(self.outputs):
            step = scene[index + 1] if index + 1 < len(scene) else None
            percent, raw, position = step.params[2:5] if step else (0, 0, 0)
            used, switch = (step.bools[2], step.bools[3]) if step else (False, False)
            if output.data_type == 1:
                value = int(switch)
            elif output.data_type == 2:
                if output.value_type == 1:
                    value = ftol((percent & 0xFF) * _SCENE_FACTOR)
                elif output.value_type == 2:
                    value = raw & 0xFF
                else:
                    raise enum_error("TEnumWerteTyp", output.value_type)
            elif output.data_type == 3:
                value = choice("TEnumJalousiePosition", position, (0, 1))
            else:
                raise enum_error("TEnumDatentypAusgang", output.data_type)
            entry += value.to_bytes(4, "little")
            mask |= used << index
        return bytes(entry + mask.to_bytes(2, "little"))

    def _alarm(self, index: int, alarm: _Alarm, datapoints: list[Datapoint]) -> None:
        record = alarm.record
        line = _alarm_line(self.lines.lines, record)
        value = _alarm_value(record, line)
        add_datapoint(
            datapoints, Datapoint(alarm.datapoint, 0, 1, 0, [0, 0xFF, 0, 1, 0, 0])
        )
        priority = record.params[9]
        if not 1 <= priority <= 12:
            raise CompilerError(
                f"Alarm {record.handle} has the priority {priority}",
                "Ungültige Priorität",
            )
        if line.data_type == 0:
            condition = choice("TEnumBool", record.params[14], (4, 5))
        elif line.data_type in (1, 2, 4, 5, 6, 7, 8, 0xFF):
            condition = choice("TEnumAlarmbedingung", alarm.condition.params[6], (5, 4))
        else:
            raise enum_error("TEnumDatentyp", line.data_type)
        flags = choice("TEnumAktustischerAlarm", record.params[11], (0, 1, 2, 3))
        flags |= choice("TEnumLcdBeleuchtung", record.params[10], _LIGHT) << 5
        flags |= choice("TEnumBool", record.params[12], (0, 1)) << 7
        time = record.params[13] & 0xFF
        if time not in _ALARM_TIMES:
            raise enum_error("TEnumTime", time)
        self.ctx.blocks["UserParameterRBGeAlarm"].add(
            bytes((12 - priority, line.datapoint & 0xFF))
            + bytes(4)
            + value.to_bytes(4, "little")
            + bytes((0x02 | condition << 2,))
            + bytes(6)
            + bytes((flags, 0x03))
            + _ALARM_TIMES[time].to_bytes(2, "little")
            + bytes((alarm.datapoint & 0xFF,))
        )
        self.texts.set_alarm(index, record.strings[2], record.strings[3])

    def _call(self, index: int, datapoints: list[Datapoint]) -> None:
        params = self.call_system.params
        if index < _CALL_MESSAGES:
            first, second = self.call_texts[index]
            for text in range(4):
                self.texts.set_call(4 * index + text, first[text], second[text])
        entry = bytes(
            (
                choice("TEnumCAkustischesSignal", params[4], (0, 1, 2, 3))
                | choice("TEnumCLcdBeleuchtung", params[3], _LIGHT) << 5,
                0x01,
            )
        )
        if index < _CALL_MESSAGES or self.call_base == _NO_CALL_TEXT:
            entry += b"\xff" * 4
        else:
            for text in range(_CALL_TEXT_DATAPOINTS):
                number = self.call_base + text & 0xFF
                add_datapoint(
                    datapoints, Datapoint(number, 8, 0, 0, [0, 0xFF, 0, 1, 0, 0])
                )
                entry += bytes((number,))
        self.ctx.blocks["UserParameterRBGeRufsystem"].add(entry)


def _first(source: Source, record_type: int, vendor_text: str) -> list[Record]:
    """The first record of a type over the whole device and the records continuing it."""
    records = source.of_type(record_type)
    if not records:
        raise CompilerError(
            f"The device has no record of type {record_type}", vendor_text
        )
    return source.chain(records[0])


def _members(source: Source, module: Module, record_type: int) -> list[Record]:
    return [r for r in source.of_type(record_type) if r.handle in module.members]


def _continuation(chain: Sequence[Record]) -> Record:
    if len(chain) < 2:
        raise CompilerError(f"Record {chain[0].handle} has no continuation")
    return chain[1]


def _number_datapoints(
    ctx: Context, lines: Sequence[Line], alarms: Sequence[Record], call_system: Record
) -> tuple[list[int], int]:
    """Numbers the datapoints of the lines (in slot order), of the alarms' acknowledge
    objects and of the call system's text from one counter starting at 1; returns the
    alarms' numbers (0xFFFF without acknowledge object) and the call text's first number
    (0xFF without text object)."""
    counter = 1
    for line in lines:
        if has_datapoint(line):
            line.datapoint = counter
            counter = counter + 1 & 0xFFFF
    numbers: list[int] = []
    for alarm in alarms:
        number = 0xFFFF
        for obj in ctx.objects:
            if obj.record.parent == alarm.parent and obj.function == _ACK_OBJECT:
                number = counter
                counter = counter + 1 & 0xFFFF
        numbers.append(number)
    call_base = _NO_CALL_TEXT
    for obj in ctx.objects:
        if (
            obj.record.parent == call_system.handle
            and obj.function == _CALL_TEXT_OBJECT
        ):
            call_base = counter & 0xFF
            counter = counter + _CALL_TEXT_DATAPOINTS & 0xFFFF
    return numbers, call_base


def _outputs(chain: Sequence[Record]) -> list[_Output]:
    """The 12 outputs of the scene function: pairs of the records continuing it."""
    outputs = [_Output()] * _OUTPUTS
    for index, first in enumerate(range(1, len(chain), 2)):
        if first + 1 >= len(chain) or index >= _OUTPUTS:
            raise CompilerError(
                f"The scene function {chain[0].handle} has an unexpected number of records"
            )
        name, texts = chain[first], chain[first + 1]
        outputs[index] = _Output(
            name.params[3] & 0xFF,
            name.params[4] & 0xFF,
            (name.strings[1], name.strings[2]),
            tuple(texts.strings[1:5]),
        )
    return outputs


def _scenes(source: Source, module: Module) -> list[list[Record]]:
    scenes = [source.chain(record) for record in _members(source, module, T.SCENE)]
    for scene in scenes:
        if len(scene) > _OUTPUTS + 1:
            raise CompilerError(
                f"Scene {scene[0].handle} has more than {_OUTPUTS} steps"
            )
    return sorted(scenes, key=lambda scene: scene[0].params[0])


def _call_texts(
    source: Source, call_system: Record
) -> list[tuple[list[str], list[str]]]:
    """The four texts of each call message, in both languages, by message number."""
    texts = [([""] * 4, [""] * 4) for _ in range(_CALL_MESSAGES)]
    messages = [
        r
        for r in source.children(call_system.handle)
        if r.record_type == T.CALL_SYSTEM_MESSAGE
    ]
    if not messages:
        return texts
    if len(messages) < _CALL_MESSAGES:
        raise CompilerError(f"The call system has fewer than {_CALL_MESSAGES} messages")
    second: tuple[str, ...] = ("",) * 4
    for message in messages[:_CALL_MESSAGES]:
        if message.next:
            continuation = source.find(
                message.next, "Suchfehler: Src->Find<int>('Handle', Ds.Next, Ds2)"
            )
            second = continuation.strings[1:5]
        number = message.params[0] - 1
        if not 0 <= number < _CALL_MESSAGES:
            raise CompilerError(
                f"Call message {message.handle} has the number {number + 1}"
            )
        texts[number] = (list(message.strings[1:5]), list(second))
    return texts


def _alarm_line(lines: Sequence[Line], alarm: Record) -> Line:
    found = [
        line for line in lines if line.chain and line.chain[0].handle == alarm.parent
    ]
    if not found:
        raise CompilerError(f"Alarm {alarm.handle} belongs to no display line")
    return found[-1]


def _alarm_value(alarm: Record, line: Line) -> int:
    """The value of the alarm's line that raises the alarm."""
    data_type, text = line.data_type, alarm.strings[4]
    if data_type == 0:
        return choice("TEnumBool", alarm.params[14], (1, 1))
    if data_type in (8, 0xFF):
        return 0
    if data_type == 7:
        number = str_to_float(text)
        if number is None:
            raise invalid_value(alarm.handle, "pA->sWert", text)
        return float_bits(number)
    if not 1 <= data_type <= 6:
        raise enum_error("TEnumDatentyp", data_type)
    value = str_to_int(text)
    if value is None:
        raise invalid_value(alarm.handle, "pA->sWert", text)
    if data_type > 2 or line.value_format == 0:
        return value & 0xFFFFFFFF
    if line.value_format > 2:
        raise enum_error(
            "T_DB_EnumFunktionWert::TEnumEis6AnzeigeFormat", line.value_format
        )
    factor = Fraction(float_value(_ALARM_FACTORS[line.value_format - 1]))
    return ftol((value & 0xFFFFFFFF) * factor)


def background_image(stream: DBStream) -> bytes | None:
    """The bitmap file of the picture the first display level 0 record names (its String 3)
    in the ``Image`` section, None when the section has no picture of that name."""
    level_0 = next(
        (r for r in stream.records if r.record_type == T.DISPLAY_LEVEL_0), None
    )
    section = stream.section("Image")
    if level_0 is None or section is None:
        return None
    pictures = section.sections()
    for index in range(_PICTURES):
        picture = next((s for s in pictures if s.tag == f"Image{index}"), None)
        if picture is None:
            continue
        pairs = picture.pairs()
        if _value(pairs, "Name") != level_0.strings[2]:
            continue
        try:
            return bytes.fromhex(_value(pairs, "Value"))
        except ValueError as exc:
            raise CompilerError(
                f"The background picture {level_0.strings[2]!r} is no bitmap"
            ) from exc
    return None


def _value(pairs: Sequence[tuple[str, str]], key: str) -> str:
    return next((value for name, value in pairs if name == key), "")


def _image_block(bitmap: bytes | None) -> bytes:
    """The picture block: flags, format name, size and the pixels in 6 pages of 8 rows, one
    byte per column with the top row in the high bit. A set bit of the bitmap is a pixel
    off; its rows run bottom-up from the offset the file header gives."""
    pixels = bytearray(_IMAGE_SIZE)
    if bitmap is None:
        return b"\0" + _LCD_IMAGE + bytes(3) + pixels
    if len(bitmap) < 14:
        raise CompilerError("The background picture has no bitmap file header")
    offset = int.from_bytes(bitmap[10:14], "little")
    raw = bitmap[offset : offset + _BITMAP_ROW * _IMAGE_HEIGHT]
    if len(raw) < _BITMAP_ROW * _IMAGE_HEIGHT:
        raise CompilerError("The background picture is smaller than the display")
    for y in range(_IMAGE_HEIGHT):
        row = raw[(_IMAGE_HEIGHT - 1 - y) * _BITMAP_ROW :]
        for x in range(_IMAGE_WIDTH):
            if not row[x >> 3] & 0x80 >> (x & 7):
                pixels[(y >> 3) * _IMAGE_WIDTH + x] |= 0x80 >> (y & 7)
    return b"\0" + _LCD_IMAGE + bytes((_IMAGE_WIDTH, _IMAGE_HEIGHT, 6)) + pixels
