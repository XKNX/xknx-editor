"""Part 8: the configuration table of the main controller and its register, timer, variable,
module driver and module tables."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from xknxeditor.vendor.lkext.records import Record, RecordType
from xknxeditor.vendor.lkext.smartsensor.compiler.framework import (
    INTERNAL_GROUP,
    RBG,
    RTR,
    TS,
    VK,
    CompilerError,
    Context,
    Descriptor,
    Module,
    ModuleDriver,
    Register,
    Source,
    Step,
    Timer,
    Variable,
    enum_text,
    find_descriptor,
)

__all__ = [
    "KONFIG",
    "driver_range",
    "read_drivers",
    "read_modules",
    "read_registers",
    "read_timers",
    "read_variables",
    "system",
]

# Start and end address of the tables in the main controller's flash, in the order the
# configuration table lists them.
KONFIG: dict[str, tuple[int, int]] = {
    "UserObjectTabelle": (0x6034, 0x63F5),
    "UserVerbindungsTabelle": (0x63F6, 0x6BF7),
    "UserRegisterTabelle": (0x6BF8, 0x75F3),
    "UserVariablenTabelle": (0x75F4, 0x78C5),
    "UserTimerTabelle": (0x78C6, 0x7AA7),
    "UserModulTreiberTabelle": (0x7AA8, 0x7AE5),
    "UserModulTabelle": (0x7AE6, 0x7B05),
}
_EEPROM_USER_START = 0x0006
_RAM_TOP = 0x10FF
_KONFIG_HEAD = 0x800
_KONFIG_LAST = 0x14

# The module records of each module type, in the order of the driver table.
_MODULE_RECORDS = {
    RTR: RecordType.CONTROLLER_FUNCTION,
    RBG: RecordType.ROOM_CONTROL_UNIT,
    VK: RecordType.LOGIC_FOLDER,
    TS: RecordType.MODULE_ROCKERS,
}
# Flash byte range of each module type's driver.
_DRIVER_FLASH = {
    RTR: (0x16000, 0x1DBFF),
    RBG: (0x11900, 0x15FFF),
    VK: (0x1DC00, 0x1DFFF),
    TS: (0x0E900, 0x118FF),
}
# Parameter memory start and register module offset of the module types with one fixed place.
_MODULE_MEMORY = {RBG: (0x7B06, 0x10), RTR: (0x8206, 0), VK: (0x8306, 0)}
_TS_BASE, _TS_LENGTH, _TS_REGISTER_BASE, _TS_REGISTER_STEP = 0x8406, 0x84, 0x20, 0x10

_REGISTER_SIZES = frozenset((*range(15), 22, 23, 24, 33))
_VARIABLE_SIZES = frozenset((*range(15), 22, 33))
_TIME_CODES = {4: 0, 12: 1, 19: 2}
_REGISTER_TARGETS = (1, 2, 3)
_SKIPPED_REGISTER_TARGET = 2


def read_drivers(
    source: Source, descriptors: Sequence[Descriptor]
) -> list[ModuleDriver]:
    """The module driver table: every controller, display unit and link controller, and the
    first push-button module."""
    records: list[Record] = []
    for module_type, record_type in _MODULE_RECORDS.items():
        found = source.of_type(record_type)
        records += found[:1] if module_type == TS else found
    drivers: list[ModuleDriver] = []
    for record in records:
        source.chain(record)
        descriptor = find_descriptor(descriptors, _module_type(record))
        start, end = _DRIVER_FLASH[descriptor.module_type]
        drivers.append(ModuleDriver(descriptor, start, end))
    return drivers


def read_modules(source: Source, descriptors: Sequence[Descriptor]) -> list[Module]:
    """The module table: display units, controllers and link controllers in record order, then
    the push-button modules by ``Param1``."""
    records = [
        record
        for module_type in (RBG, RTR, VK)
        for record in source.of_type(_MODULE_RECORDS[module_type])
    ]
    records += sorted(source.of_type(_MODULE_RECORDS[TS]), key=lambda r: r.params[0])
    modules: list[Module] = []
    ts_base, ts_register_base = _TS_BASE, _TS_REGISTER_BASE
    for index, record in enumerate(records):
        module_type = _module_type(record)
        if module_type == TS:
            base, register_base = ts_base, ts_register_base
            ts_base += _TS_LENGTH
            ts_register_base += _TS_REGISTER_STEP
        else:
            base, register_base = _MODULE_MEMORY[module_type]
        descriptor = find_descriptor(descriptors, module_type)
        members = source.descendants(record.handle)
        modules.append(Module(record, index, descriptor, base, register_base, members))
    return modules


def driver_range(drivers: Sequence[ModuleDriver], module_type: int) -> tuple[int, int]:
    """Start and length of the flash of the last driver of ``module_type``."""
    found = [
        d
        for d in drivers
        if d.descriptor.module_type == module_type and d.descriptor.byte2 == 0
    ]
    if not found:
        raise CompilerError(
            f"The driver table has no code address for module type {module_type:04X}",
            "Keine CodeAdresse zum Modul gefunden!",
        )
    return found[-1].start, found[-1].end - found[-1].start + 1


def read_registers(source: Source, modules: list[Module]) -> list[Register]:
    registers: list[Register] = []
    for record in source.of_type(RecordType.REGISTER):
        offset = 0
        for module in modules:
            if record.handle in module.members:
                offset = module.register_base
        number = record.params[3]
        registers.append(Register(record, offset, number & 0xFF, number))
    return registers


def read_timers(source: Source) -> list[Timer]:
    return [Timer(r, i) for i, r in enumerate(source.of_type(RecordType.MEMORY_TIMER))]


def read_variables(source: Source) -> list[Variable]:
    records = source.of_type(RecordType.VARIABLE)
    for record in records:
        source.chain(record)
    return [Variable(r, i) for i, r in enumerate(records)]


def system(ctx: Context) -> Mapping[str, Step]:
    return {
        "registers": lambda: _registers(ctx),
        "konfig": lambda: _konfig(ctx),
        "timers": lambda: _timers(ctx),
        "variables": lambda: _variables(ctx),
        "module_drivers": lambda: _module_drivers(ctx),
        "modules": lambda: _modules(ctx),
    }


def _konfig(ctx: Context) -> None:
    """The start addresses of the tables, the start of the register and object flags in RAM
    (below ``_RAM_TOP``, sized from the records as the plug-in does) and the group address
    table's entry count."""
    block = ctx.blocks["UserKonfigTabelle"]
    objects = ctx.source.of_type(RecordType.COM_OBJECT)
    object_flags = (max((r.params[3] for r in objects), default=-1) + 2) // 2
    register_flags = (len(ctx.source.of_type(RecordType.REGISTER)) + 1) // 2
    register_area = _RAM_TOP - register_flags
    block.add_dword(_KONFIG_HEAD)
    block.add_dword(_EEPROM_USER_START)
    for start, _ in KONFIG.values():
        block.add_dword(start)
    block.add_dword(register_area)
    block.add_dword(register_area - 1 - object_flags)
    for _ in range(3):
        block.add_word(0)
    bus = sum(1 for value in ctx.group_addresses if value < INTERNAL_GROUP)
    block.add_byte(bus + 1)
    block.add_byte(_KONFIG_LAST)


def _registers(ctx: Context) -> None:
    """Register count (every register), then the descriptors by module and number; registers of
    target 2 have none."""
    block = ctx.blocks["UserRegisterTabelle"]
    block.add_word(len(ctx.registers))
    for register in sorted(ctx.registers, key=lambda r: (r.module_offset, r.number)):
        target = register.record.params[15]
        if target not in _REGISTER_TARGETS:
            raise CompilerError(
                f"Register {register.record.handle} has the unknown target {target}",
                "Dieser Wert für TDbIOPRegister:nZielsystem wird nicht unterstuetzt!",
            )
        if target == _SKIPPED_REGISTER_TARGET:
            continue
        for module in ctx.modules:
            if module.handle == register.record.parent:
                register.module_index = module.index
        block.add(_register_descriptor(register))


def _register_descriptor(register: Register) -> bytes:
    record = register.record
    direction = record.params[9] & 0xFF
    address = _address(record, direction, (0, 3, 4))
    flags = 0x03 | _bool_flags(record) | (direction in (3, 4)) << 5
    size = _size(record, _REGISTER_SIZES)
    return (
        bytes((register.module_offset, register.number & 0xFF))
        + _words(address, register.module_index, register.datapoint)
        + bytes((flags, size))
    )


def _timers(ctx: Context) -> None:
    block = ctx.blocks["UserTimerTabelle"]
    block.add_word(len(ctx.timers))
    for timer in ctx.timers:
        record = timer.record
        address = _address(record, record.params[9] & 0xFF, (0, 3, 4))
        time = record.params[14] & 0xFF
        if time not in _TIME_CODES:
            raise CompilerError(
                f"Timer {record.handle} has the unknown time base {time}",
                "Dieses enum 'TEnumTime' wird nicht unterstuetzt!",
            )
        flags = _TIME_CODES[time] | (timer.kind >> 8 & 0x0F) << 3
        block.add(
            _words(address, timer.module_index) + bytes((flags, timer.kind & 0xFF))
        )


def _variables(ctx: Context) -> None:
    block = ctx.blocks["UserVariablenTabelle"]
    block.add_word(max(len(ctx.variables), 1))
    for variable in ctx.variables:
        record = variable.record
        direction = record.params[9] & 0xFF
        address = _address(record, direction, (0, 3, 4))
        priority = record.params[13] & 0xFF
        if priority > 3:
            raise CompilerError(
                f"Variable {record.handle} has the unknown priority {priority}",
                enum_text("TEnumTransmissionPriority", priority),
            )
        if direction not in (0, 3):
            raise _direction_error(record, direction)
        flags = priority | _bool_flags(record) | (direction == 3) << 5
        size = _size(record, _VARIABLE_SIZES)
        block.add(_words(address, variable.kind) + bytes((flags, size)))


def _module_drivers(ctx: Context) -> None:
    block = ctx.blocks["UserModulTreiberTabelle"]
    block.add_word(len(ctx.drivers))
    for driver in ctx.drivers:
        block.add_word(driver.descriptor.module_type)
        block.add_byte(driver.descriptor.byte2)
        block.add_byte(driver.descriptor.byte3)
        block.add_word(driver.start >> 1)


def _modules(ctx: Context) -> None:
    block = ctx.blocks["UserModulTabelle"]
    block.add_word(len(ctx.modules))
    for module in ctx.modules:
        block.add_word(module.base >> 1)


def _module_type(record: Record) -> int:
    return next(t for t, r in _MODULE_RECORDS.items() if r == record.record_type)


def _address(record: Record, direction: int, accepted: tuple[int, ...]) -> int:
    """``Param11``, moved by 0x50 for memory direction 3."""
    if direction not in accepted:
        raise _direction_error(record, direction)
    return record.params[10] + (0x50 if direction == 3 else 0)


def _direction_error(record: Record, direction: int) -> CompilerError:
    return CompilerError(
        f"Record {record.handle} has the unknown memory direction {direction}",
        enum_text("TEnumMemoryDirection", direction),
    )


def _bool_flags(record: Record) -> int:
    bools = record.bools
    return bools[3] << 2 | bools[4] << 3 | bools[6] << 4 | bools[5] << 6 | bools[2] << 7


def _size(record: Record, accepted: frozenset[int]) -> int:
    size = record.params[7] & 0xFF
    signed = size - 0x100 if size & 0x80 else size
    if signed not in accepted:
        raise CompilerError(
            f"Record {record.handle} has the unknown size type {signed}",
            enum_text("TEnumSizeType", signed),
        )
    return size


def _words(*values: int) -> bytes:
    return b"".join((value & 0xFFFF).to_bytes(2, "little") for value in values)
