"""Part 10: the push buttons and rockers of the display unit and of the push-button modules,
their general parameters (UserParameterRBGTastenAllg, UserParameterTSAllgemein) and their eight
key function descriptors (UserParameterRBGTastenFkt, UserParameterTSFunktionen)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from xknxeditor.vendor.lkext.asm import Block
from xknxeditor.vendor.lkext.records import Record, RecordType
from xknxeditor.vendor.lkext.smartsensor.compiler.framework import (
    RBG,
    TS,
    ComObject,
    CompilerError,
    Context,
    Module,
    Source,
    Step,
    enum_text,
)

__all__ = ["push_buttons"]

T = RecordType
_UNUSED = 0xFFFF
_KEYS = 8
_MAX_TIMERS = 12
_MAX_VARIABLES = 21
_STATUS = 0x20
_ZERO = Record(0, "", 0)
_NEXT = "Suchfehler: Src->Find<int>('Handle', pDs->Next, Ds)"
_TOO_MANY_TIMERS = "Zu viele Timer für Raumbediengerät "
_TOO_MANY_VARIABLES = "Zu viele Variablen für Raumbediengerät"
_KEY_COUNTS = {2: 0x18, 4: 0x19, 6: 0x1A, 8: 0x1B}
_LOCK_MODES = {0: 2, 1: 3, 2: 0, 3: 1}
_LIKE_ROCKER = {0: 1, 1: 2, 2: 4, 3: 8}
_BOOL = {0: 0, 1: 1}
_DIM_FUNCTION = {0: 3, 1: 1, 2: 2}
_TIME_BASE = {0: 0, 1: 1, 4: 2}
# Status LED of a rocker half by the status record's display mode (Param3).
_ROCKER_LED = {
    0: (2, 2),
    1: (2, 0),
    2: (0, 2),
    3: (3, 3),
    4: (3, 0),
    5: (0, 3),
    6: (1, 1),
    7: (0, 0),
}


def push_buttons(ctx: Context) -> Mapping[str, Step]:
    """Reads the keys of the first display unit and of every push-button module. Step
    ``display_keys`` fills the display unit's two key blocks, ``push_button_modules`` the
    blocks of each push-button module; both claim the objects, timers and variables the
    general parameters and the key functions use."""
    steps: dict[str, Step] = {}
    if displays := ctx.modules_of(RBG):
        general, keys = _General.read(ctx, displays[0]), _Keys.read(ctx, displays[0])

        def display_keys() -> None:
            general.build(ctx.blocks["UserParameterRBGTastenAllg"])
            keys.build(ctx.blocks["UserParameterRBGTastenFkt"])

        steps["display_keys"] = display_keys
    modules = [
        (m, _General.read(ctx, m), _Keys.read(ctx, m)) for m in ctx.modules_of(TS)
    ]
    if modules:

        def push_button_modules() -> None:
            for module, general, keys in modules:
                general.build(module.blocks["UserParameterTSAllgemein"])
                keys.build(module.blocks["UserParameterTSFunktionen"])

        steps["push_button_modules"] = push_button_modules
    return steps


@dataclass(eq=False)
class _General:
    """The general push-button parameters of a module: its push-button record, its last
    lock record (all zero without one) and the device's system record."""

    ctx: Context
    module: Module
    function: Record
    lock: Record
    system: Record

    @classmethod
    def read(cls, ctx: Context, module: Module) -> _General:
        source = ctx.source
        lock = _ZERO
        for record in source.of_type(T.PUSH_BUTTON_DISABLE):
            if record.handle in module.members:
                lock = record
        if module.module_type == TS:
            function = module.record
        else:
            rockers = source.of_type(T.DEVICE_ROCKERS)
            function = next((r for r in rockers if r.handle in module.members), _ZERO)
        _follow(source, function)
        systems = source.of_type(T.SYSTEM)
        if not systems:
            raise CompilerError(
                "The device has no system record",
                "Suchfehler: Src->Find<int>(typ, ncIopSystem)",
            )
        source.chain(systems[0])
        actuations = [
            r
            for r in source.of_type(T.PUSH_BUTTON_ACTUATION)
            if r.handle in module.members
        ]
        if actuations:
            _follow(source, actuations[0])
        return cls(ctx, module, function, lock, systems[0])

    def build(self, block: Block) -> None:
        ctx, ts = self.ctx, self.module.module_type == TS
        index = self.module.index
        system = self.system.bools
        owners = {self.lock.handle, self.module.handle if ts else self.system.handle}
        owned = [o for o in ctx.objects if o.record.parent in owners]
        if len(owned) > 2:
            raise CompilerError(
                f"Module {self.module.handle} has more than 2 general key objects",
                "Zu viele Objekte für allg. TastsensorParameter"
                + ("" if ts else " RBG"),
            )
        lock_object = alarm_object = _UNUSED
        for obj in owned:
            if obj.function == 0x19:
                alarm_object = obj.number
                obj.module_index, obj.value = index, 0x301
            elif obj.function == 0x1E:
                lock_object = obj.number
                obj.module_index = index
                if ts:
                    obj.value = 0x300
            else:
                raise _object_type_error(obj)
        timer = _claim_timer(ctx, self.module.handle, 8, index, _TOO_MANY_TIMERS)
        variable = _claim_variable(ctx, self.module.handle, 0x108, index)
        if ts:
            descriptor = ctx.descriptor(TS)
            block.add_word(descriptor.module_type)
            block.add_byte(descriptor.byte2)
            block.add_byte(descriptor.byte3)
            block.add_word(self._start_register())
        f = self.function.params
        if f[5] not in _KEY_COUNTS:
            raise CompilerError(
                f"Module {self.module.handle} has {f[5]} keys", "Ungültige Tastenanzahl"
            )
        block.add_byte(_KEY_COUNTS[f[5]])
        if ts:
            bit6, bit5 = self.function.bools[4], self.function.bools[2]
        else:
            bit6, bit5 = system[5], system[2]
        light = _general_enum(
            "TEnumBetaetigungsanzeigeLeuchtdauer", f[4], {0: 6, 1: 7, 2: 8}
        )
        block.add_byte(self.function.bools[5] << 7 | bit6 << 6 | bit5 << 5 | light)
        alarm_format = f[2] if ts else system[3]
        alarm = _general_enum("TEnumAlarmDatenformat", alarm_format, _BOOL)
        block.add_byte(alarm << 7 | self._lock_bits())
        if alarm:
            block.add_byte(f[3] if ts else self.system.params[6])
        else:
            block.add_byte(self.function.bools[3] if ts else system[4])
        for number in (lock_object, alarm_object, variable, timer):
            block.add_word(number)

    def _lock_bits(self) -> int:
        """Bits 6 to 0 of the second flag byte: lock mode, polarity and the rockers locked
        (a set bit is a rocker that stays usable)."""
        lock = self.lock.params
        bits = _general_enum("TEnumSperrverhalten", lock[2], _LOCK_MODES) << 5
        bits |= (not self.lock.bools[2]) << 4
        mode = _s8(lock[2])
        if mode == 0:
            rockers = self.lock.bools[3:7]
            return bits | sum((not locked) << i for i, locked in enumerate(rockers))
        if mode == 2:
            return bits | 0x0F
        if mode == 3:
            return bits | _general_enum("TEnumVerhaltenWieWippe", lock[3], _LIKE_ROCKER)
        return bits

    def _start_register(self) -> int:
        """The position of the module's first register in the sorted register table."""
        ordered = sorted(self.ctx.registers, key=lambda r: (r.module_offset, r.number))
        for position, register in enumerate(ordered):
            if register.module_index == self.module.index:
                return position
        raise CompilerError(
            f"Push-button module {self.module.handle} has no register",
            f"Kein Startregister für Modul {self.module.index} (UP-Ba) gefunden",
        )


@dataclass(eq=False)
class _Function:
    """The function of one key slot: its record (``None`` in an empty slot), the slot as the
    plug-in keeps it (0 in an empty slot), the rocker half (``None`` for a key), the handle of
    the module record above it (0 in an empty slot) and a rocker's status record."""

    record: Record | None
    slot: int
    half: int | None = None
    module: int = 0
    status: Record | None = None

    @property
    def params(self) -> tuple[int, ...]:
        return (self.record or _ZERO).params

    @property
    def bools(self) -> tuple[bool, ...]:
        return (self.record or _ZERO).bools

    def key_led(self, column: int) -> int:
        led = self.params[column - 1] & 0xFF
        if led > 6:
            raise CompilerError(
                f"Key function {self.handle} has the unknown status LED {led}",
                "unbekannte 'TEnumFktStatusLed'",
            )
        return led

    def rocker_led(self) -> int:
        mode = self.status.params[2] & 0xFF if self.status else 0
        if mode not in _ROCKER_LED:
            raise CompilerError(
                f"Rocker status {self.handle} has the unknown display mode {mode}",
                "Dieses enum 'TEnumStatusObjektAnzeigenUeber' wird nicht unterstuetzt!",
            )
        assert self.half is not None
        return _ROCKER_LED[mode][self.half]

    @property
    def handle(self) -> int:
        return self.record.handle if self.record else 0


@dataclass(eq=False)
class _Keys:
    """The eight key slots of a module."""

    ctx: Context
    slots: list[_Function]

    @classmethod
    def read(cls, ctx: Context, module: Module) -> _Keys:
        source = ctx.source
        slots: list[_Function | None] = [None] * _KEYS
        for key in source.of_type(T.BUTTON):
            if key.handle not in module.members:
                continue
            number = key.params[4]
            if number < 1:
                raise _number_error(key, "TTS2TASTE_DS0_TastenNummer < 1")
            if number > _KEYS:
                raise _number_error(
                    key, "TTS2TASTE_DS0_TastenNummer > MAX_TASTEN_FUNKTIONEN"
                )
            if record := _function_record(source, key, _KEY_FUNCTIONS):
                slots[number - 1] = _read_key(source, record, number - 1)
        for rocker in source.of_type(T.ROCKER):
            if rocker.handle not in module.members:
                continue
            number = rocker.params[4]
            if number < 1:
                raise _number_error(rocker, "TTS2WIPPE_DS0_WippenNummer < 1")
            if number > _KEYS // 2:
                raise _number_error(
                    rocker, "TTS2WIPPE_DS0_WippenNummer > (MAX_TASTEN_FUNKTIONEN/2)"
                )
            if record := _function_record(source, rocker, _ROCKER_FUNCTIONS):
                for half in (0, 1):
                    slot = 2 * (number - 1) + half
                    slots[slot] = _read_rocker(source, record, slot, half)
        return cls(ctx, [s or _Function(None, 0) for s in slots])

    def build(self, block: Block) -> None:
        for function in self.slots:
            record_type = function.record.record_type if function.record else 0
            block.add(_ENCODERS.get(record_type, _key_none)(self.ctx, function))


def _follow(source: Source, record: Record) -> None:
    """Looks up the records continuing ``record`` (their content is not used)."""
    seen = {record.handle}
    handle = record.next
    while handle:
        if handle in seen:
            raise CompilerError(f"The continuation of record {record.handle} loops")
        seen.add(handle)
        handle = source.find(handle, _NEXT).next


def _function_record(
    source: Source, parent: Record, types: Mapping[int, object]
) -> Record | None:
    return next(
        (c for c in source.children(parent.handle) if c.record_type in types), None
    )


def _number_error(record: Record, check: str) -> CompilerError:
    return CompilerError(
        f"Key or rocker {record.handle} has the number {record.params[4]}",
        f"DsTaste->{check}",
    )


def _read_key(source: Source, record: Record, slot: int) -> _Function:
    function = _Function(record, slot, module=_module_of(source, record))
    if record.record_type == T.BUTTON_SCENE_EXTENSION:
        scene = record.params[4]
        if not 1 <= scene <= 64:
            raise CompilerError(
                f"Scene extension {record.handle} has the scene {scene}",
                "nSzenenNummer < 1" if scene < 1 else "nSzenenNummer > 64",
            )
    return function


def _read_rocker(source: Source, record: Record, slot: int, half: int) -> _Function:
    module = _module_of(source, record)
    status = None
    if record.record_type != T.ROCKER_CONTROLLER:
        found = [
            r
            for r in source.children(record.parent)
            if r.record_type == T.ROCKER_STATUS
        ]
        if not found:
            raise CompilerError(
                f"Rocker {record.parent} has no status record",
                'Suchfehler: Find<int>("Typ", ncTs2WippeStatus)',
            )
        status = found[0]
    return _Function(record, slot, half, module, status)


def _module_of(source: Source, record: Record) -> int:
    """The handle of the display unit or push-button module record found by looking up
    ``record``'s handle and then the parents."""
    seen: set[int] = set()
    handle = record.handle
    while handle and handle not in seen:
        seen.add(handle)
        found = source.find(handle, "Suchfehler: Src->Find<int>(Handle, iParent)")
        if found.record_type in (T.ROOM_CONTROL_UNIT, T.MODULE_ROCKERS):
            return found.handle
        handle = found.parent
    raise CompilerError(
        f"Record {record.handle} belongs to no module",
        "" if handle else "Kein Modul für Datensatz gefunden",
    )


def _module_index(ctx: Context, handle: int) -> int:
    return next((m.index for m in ctx.modules if m.handle == handle), _UNUSED)


def _claim_objects(
    ctx: Context, function: _Function, kinds: Mapping[int, int], text: str
) -> list[int]:
    """Claims the function's objects (``kinds``: sub index by object function; at most
    ``len(kinds)`` objects, the last of a function wins); returns the object numbers by sub
    index."""
    owners = {function.record.parent if function.record else 0}
    slot = function.slot
    if function.half is not None:
        slot &= ~1
        if function.status:
            owners.add(function.status.handle)
    owned = [o for o in ctx.objects if o.record.parent in owners]
    if len(owned) > len(kinds):
        raise CompilerError(
            f"Key function {function.handle} has more than {len(kinds)} objects", text
        )
    numbers = [_UNUSED] * len(kinds)
    index = _module_index(ctx, function.module)
    for obj in owned:
        if obj.function not in kinds:
            raise _object_type_error(obj)
        sub = kinds[obj.function]
        numbers[sub] = obj.number
        obj.module_index = index
        obj.value = 0x300 + 0x10 * (slot + 1) + sub
    return numbers


def _object_type_error(obj: ComObject) -> CompilerError:
    return CompilerError(
        f"Object {obj.number} has the unknown function {obj.function}",
        "Ungültiger Objekttyp!",
    )


def _claim_timer(
    ctx: Context, owner: int, kind: int, index: int, too_many: str, missing: str = ""
) -> int:
    """The number of the last timer of ``owner`` with ``kind``, which joins module ``index``;
    without one 0xFFFF, or the error ``missing``."""
    owned = [t for t in ctx.timers if t.record.parent == owner]
    if len(owned) > _MAX_TIMERS:
        raise CompilerError(
            f"Record {owner} has more than {_MAX_TIMERS} timers", too_many
        )
    number = _UNUSED
    for timer in owned:
        if timer.kind == kind:
            number = timer.index
            timer.module_index = index
    if number == _UNUSED and missing:
        raise CompilerError(f"Record {owner} has no timer {kind}", missing)
    return number


def _claim_variable(
    ctx: Context, owner: int, kind: int, index: int, missing: str = ""
) -> int:
    """Like ``_claim_timer`` for variables."""
    owned = [v for v in ctx.variables if v.record.parent == owner]
    if len(owned) > _MAX_VARIABLES:
        raise CompilerError(
            f"Record {owner} has more than {_MAX_VARIABLES} variables",
            _TOO_MANY_VARIABLES,
        )
    number = _UNUSED
    for variable in owned:
        if variable.kind == kind:
            number = variable.index
            variable.module_index = index
    if number == _UNUSED and missing:
        raise CompilerError(f"Record {owner} has no variable {kind:#x}", missing)
    return number


def _timer(ctx: Context, function: _Function, too_many: str, missing: str) -> int:
    index = _module_index(ctx, function.module)
    return _claim_timer(ctx, function.module, function.slot, index, too_many, missing)


def _variable(ctx: Context, function: _Function, missing: str) -> int:
    index = _module_index(ctx, function.module)
    kind = function.slot + 0x100
    return _claim_variable(ctx, function.module, kind, index, missing)


def _s8(value: int) -> int:
    value &= 0xFF
    return value - 0x100 if value & 0x80 else value


def _general_enum(name: str, value: int, mapping: Mapping[int, int]) -> int:
    value = _s8(value)
    if value not in mapping:
        raise CompilerError(
            f"Push-button setting {name} has the unsupported value {value}",
            enum_text(name, value),
        )
    return mapping[value]


def _enum(name: str, value: int, mapping: Mapping[int, int]) -> int:
    """The field value of a key function setting (the low byte of its parameter)."""
    value = _s8(value)
    if value not in mapping:
        raise CompilerError(
            f"Key function setting {name} has the unsupported value {value}",
            f"Dieses enum '{name}' wird nicht unterstuetzt!",
        )
    return mapping[value]


def _identity(count: int) -> dict[int, int]:
    return {v: v for v in range(count)}


def _words(*values: int) -> bytes:
    return b"".join(v.to_bytes(2, "little") for v in values)


def _key_none(ctx: Context, f: _Function) -> bytes:
    (status,) = _claim_objects(
        ctx, f, {_STATUS: 0}, "Zu viele Objekte für Tastenfunktion keine Funktion"
    )
    return bytes((0xFF, f.key_led(3))) + bytes(10) + _words(status)


def _key_switch(ctx: Context, f: _Function) -> bytes:
    status, switch = _claim_objects(
        ctx, f, {_STATUS: 0, 0x03: 1}, "Zu viele Objekte für Tastenfunktion Schalten"
    )
    p = f.params
    byte1 = _enum("TEnumFktTasteGedrueckt", p[2], _identity(4)) << 6
    byte1 |= _enum("TEnumFktTasteLosgelassen", p[3], _identity(4)) << 4
    return (
        bytes((0x01, byte1 | f.key_led(5)))
        + bytes(4)
        + _words(switch)
        + bytes(4)
        + _words(status)
    )


def _dim_bytes(f: _Function, columns: tuple[int, ...], rocker: bool) -> bytes:
    """Bytes 2 and 3 of a dim function: brighter and darker steps, then the switch/dim base,
    telegram repetition and the time between dim telegrams (``columns``: their parameters)."""
    p = f.params
    brighter, darker, base, repetition, interval = (p[c - 1] for c in columns)
    steps = {v: v for v in range(7)}
    byte2 = 15 - _enum("TEnumHellerDimmen", brighter, steps) << 4
    byte2 |= 7 - _enum("TEnumDunklerDimmen", darker, steps)
    byte3 = f.bools[2] << 7 if rocker else 0
    byte3 |= _enum("TEnumSchaltenDimmenBasis", base, {0: 0, 1: int(rocker)}) << 4
    byte3 |= _enum("TEnumTelegrammWiederholung", repetition, _BOOL) << 3
    byte3 |= _enum("TEnumZeitZwischenDimmtelegrammen", interval, steps) + 1
    return bytes((byte2, byte3))


def _dim_objects(ctx: Context, f: _Function) -> list[int]:
    return _claim_objects(
        ctx,
        f,
        {_STATUS: 0, 0x1F: 1, 0x08: 2},
        "Zu viele Objekte für Tastenfunktion Dimmen",
    )


def _dim_timer(ctx: Context, f: _Function) -> int:
    return _timer(
        ctx,
        f,
        "Zu viele Timer für Tastenfunktion Dimmen",
        "Keinen Timer für Tastenfunktion Dimmen gefunden!",
    )


def _key_dim(ctx: Context, f: _Function) -> bytes:
    status, switch, dim = _dim_objects(ctx, f)
    timer = _dim_timer(ctx, f)
    p = f.params
    byte1 = _enum("TEnumBool", p[3], _BOOL) << 6
    byte1 |= _enum("TEnumDimmenTastenFunktion", p[4], _DIM_FUNCTION) << 4
    return (
        bytes((0x02, byte1 | f.key_led(6)))
        + _dim_bytes(f, (7, 8, 9, 3, 11), rocker=False)
        + bytes((p[9] & 0xFF, 0xFF))
        + _words(switch, dim, timer, status)
    )


def _blind_objects(ctx: Context, f: _Function) -> list[int]:
    return _claim_objects(
        ctx,
        f,
        {_STATUS: 0, 0x0B: 1, 0x0C: 2},
        "Zu viele Objekte für Tastenfunktion Jalousie",
    )


def _blind_variable(ctx: Context, f: _Function) -> int:
    return _variable(ctx, f, "Keine Variable für Tastenfunktion Jalousie gefunden!")


def _blind_byte2(slats: int, step: int) -> int:
    return _enum("TEnumLamellenverstellzeitBasis", slats, _TIME_BASE) << 4 | _enum(
        "TEnumStepMoveZeitBasis", step, _TIME_BASE
    )


def _key_blind(ctx: Context, f: _Function) -> bytes:
    status, move, step = _blind_objects(ctx, f)
    variable = _blind_variable(ctx, f)
    p = f.params
    byte1 = _enum("TEnumBedienKonzept", p[2], {0: 1, 1: 0}) << 6
    byte1 |= _enum("TEnumJalousieTastenFunktion", p[3], {0: 1, 1: 0}) << 4
    return (
        bytes((0x03, byte1 | f.key_led(5), _blind_byte2(p[5], p[7]), 0))
        + bytes((p[8] & 0xFF, p[6] & 0xFF))
        + _words(move, step, variable, status)
    )


def _key_analog_value(ctx: Context, f: _Function) -> bytes:
    status, value_object = _claim_objects(
        ctx,
        f,
        {_STATUS: 0, 0x13: 1},
        "Zu viele Objekte für Tastenfunktion Wert EIS5 oder EIS10",
    )
    timer = _timer(
        ctx,
        f,
        _TOO_MANY_TIMERS,
        "Keinen Timer für Tastenfunktion Analogwertgeber EIS5 / EIS10 gefunden!",
    )
    p = f.params
    kind = _s8(p[3])
    byte1 = _enum("TEnumWerteVerstellungLang", p[2], _BOOL) << 7
    byte1 |= _enum("TEnumAnalogWertgeberFunktion", kind, {0: 3, 1: 2, 2: 5}) << 4
    byte1 |= f.key_led(5)
    interval = _enum("TEnumZeitZwTelegrammen", p[5], {0: 4, 1: 6, 2: 7, 3: 8})
    step = 1
    if kind == 2:
        step = _enum("eSchrittweiteWertgeberEis10", p[10], _identity(12))
    value = p[(9, 7, 11)[kind]] & 0xFFFF
    return (
        bytes((0x06, byte1, (interval & 0x03) << 4 | step))
        + value.to_bytes(2, "big")
        + _words(timer, value_object, _UNUSED, status)
        + b"\x00"
    )


def _key_scene_extension(ctx: Context, f: _Function) -> bytes:
    status, scene = _claim_objects(
        ctx,
        f,
        {_STATUS: 0, 0x14: 1},
        "Zu viele Objekte für Tastenfunktion Lichtszenennebenstelle",
    )
    byte1 = f.bools[2] << 4 | f.key_led(4)
    return (
        bytes((0x04, byte1, 0, f.params[4] - 1 & 0xFF, 0, 0))
        + _words(scene)
        + bytes(4)
        + _words(status)
    )


def _key_value(ctx: Context, f: _Function) -> bytes:
    status, value_object = _claim_objects(
        ctx, f, {_STATUS: 0, 0x09: 1}, "Zu viele Objekte für Tastenfunktion Wert EIS6"
    )
    timer = _timer(
        ctx,
        f,
        _TOO_MANY_TIMERS,
        "Keinen Timer für Tastenfunktion Wertgeber EIS6 gefunden!",
    )
    variable = _variable(
        ctx, f, "Keine Variable für Tastenfunktion Wertgeber gefunden!"
    )
    p = f.params
    byte1 = _enum("TEnumWerteVerstellungLang", p[2], _BOOL) << 7 | 4 << 4 | f.key_led(5)
    byte2 = _enum("TEnumZeitZwTelegrammen", p[5], _identity(4)) << 4 | p[6] & 0x0F
    return bytes((0x05, byte1, byte2, p[7] & 0xFF, 0, 0)) + _words(
        value_object, variable, timer, status
    )


def _key_controller(ctx: Context, f: _Function) -> bytes:
    status, mode = _claim_objects(
        ctx,
        f,
        {_STATUS: 0, 0x4E: 1},
        "Zu viele Objekte für Tastenfunktion Reglerbedienung",
    )
    byte1 = _enum("TEnumBetriebsmodus", f.params[4], {0: 2, 1: 3, 2: 4, 3: 5}) << 4
    return (
        bytes((0x08, byte1 | f.key_led(3)))
        + bytes(4)
        + _words(mode)
        + bytes(4)
        + _words(status)
    )


def _rocker_none(ctx: Context, f: _Function) -> bytes:
    (status,) = _claim_objects(
        ctx, f, {_STATUS: 0}, "Zu viele Objekte für Tastenfunktion keine Funktion"
    )
    return bytes((0x00, 0x08 | f.rocker_led())) + bytes(10) + _words(status)


def _rocker_switch(ctx: Context, f: _Function) -> bytes:
    status, switch = _claim_objects(
        ctx, f, {_STATUS: 0, 0x03: 1}, "Zu viele Objekte für Wippenfunktion Schalten"
    )
    pressed = _half(
        f,
        f.params[2],
        {0: (0, 0), 1: (3, 1), 2: (1, 3), 3: (2, 2), 4: (3, 3), 5: (1, 1)},
    )
    return (
        bytes((0x01, pressed << 6 | 0x08 | f.rocker_led(), 0, f.bools[2] << 7, 0, 0))
        + _words(switch)
        + bytes(4)
        + _words(status)
    )


def _rocker_dim(ctx: Context, f: _Function) -> bytes:
    status, switch, dim = _dim_objects(ctx, f)
    timer = _dim_timer(ctx, f)
    p = f.params
    pressed = _half(f, p[4], {0: (1, 0), 1: (0, 1), 2: (2, 2)})
    byte1 = _enum("TEnumBool", p[3], _BOOL) << 6
    byte1 |= _DIM_FUNCTION[pressed] << 4 | 0x08 | f.rocker_led()
    return (
        bytes((0x02, byte1))
        + _dim_bytes(f, (6, 7, 8, 3, 10), rocker=True)
        + bytes((p[8] & 0xFF, 0))
        + _words(switch, dim, timer, status)
    )


def _rocker_blind(ctx: Context, f: _Function) -> bytes:
    status, move, step = _blind_objects(ctx, f)
    variable = _blind_variable(ctx, f)
    p = f.params
    pressed = _half(f, p[5], {0: (1, 0), 1: (0, 1)})
    byte1 = _enum("TEnumBedienKonzept", p[2], {0: 1, 1: 0}) << 6
    byte1 |= (1 - pressed) << 4 | 0x08 | f.rocker_led()
    return (
        bytes((0x03, byte1, _blind_byte2(p[6], p[3]), f.bools[2] << 7))
        + bytes((p[4] & 0xFF, p[7] & 0xFF))
        + _words(move, step, variable, status)
    )


def _rocker_controller(ctx: Context, f: _Function) -> bytes:
    command = _s8(f.params[2])
    if command != 0:
        raise CompilerError(
            f"Rocker function {f.handle} has the unsupported command {command}",
            enum_text("TEnumBefehlDrueckenWippe", command),
        )
    return bytes((0x08, 0xF8 | f.rocker_led(), 0, 0x02)) + bytes(10)


def _half(f: _Function, value: int, table: Mapping[int, tuple[int, int]]) -> int:
    """The value of a rocker setting for the function's half."""
    assert f.half is not None
    value = _s8(value)
    if value not in table:
        raise CompilerError(
            f"Rocker function {f.handle} has the unsupported command {value}",
            "Dieses enum 'TEnumBefehlDrueckenWippe' wird nicht unterstuetzt!",
        )
    return table[value][f.half]


_Encoder = Callable[[Context, _Function], bytes]
_KEY_FUNCTIONS: dict[int, _Encoder] = {
    T.BUTTON_NONE: _key_none,
    T.BUTTON_SWITCH: _key_switch,
    T.BUTTON_DIM: _key_dim,
    T.BUTTON_BLIND: _key_blind,
    T.BUTTON_SCENE_EXTENSION: _key_scene_extension,
    T.BUTTON_VALUE: _key_value,
    T.BUTTON_ANALOG_VALUE: _key_analog_value,
    T.BUTTON_CONTROLLER: _key_controller,
}
_ROCKER_FUNCTIONS: dict[int, _Encoder] = {
    T.ROCKER_NONE: _rocker_none,
    T.ROCKER_SWITCH: _rocker_switch,
    T.ROCKER_DIM: _rocker_dim,
    T.ROCKER_BLIND: _rocker_blind,
    T.ROCKER_CONTROLLER: _rocker_controller,
}
_ENCODERS = _KEY_FUNCTIONS | _ROCKER_FUNCTIONS
