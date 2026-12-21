"""The resource use of a SmartSensor configuration as the plug-in's status bar shows it: per
resource the amount used and the maximum. The plug-in shows the objects and timers only when
an option is set."""

from __future__ import annotations

from dataclasses import dataclass

from xknxeditor.vendor.lkext import RecordType
from xknxeditor.vendor.lkext.smartsensor.model import Device, Text

__all__ = ["LABELS", "Resource", "resources"]

RAM = Text("Memory status RAM", "Speicherauslastung RAM")
EEPROM = Text("Memory status EEPROM", "Speicherauslastung EEPROM")
GROUP_ADDRESSES = Text("Parametered group addresses", "Parametrierte Gruppenadressen")
CONNECTIONS = Text("Parametered connections", "Parametrierte Verbindungen")
OBJECTS = Text("Objects", "Objekte")
TIMERS = Text("Timer", "Timer")
LABELS = (RAM, EEPROM, GROUP_ADDRESSES, CONNECTIONS, OBJECTS, TIMERS)

_RAM_SIZE = 0x500
_EEPROM_SIZE = 0xE00
_GROUP_ADDRESSES = 112
_CONNECTIONS = 200
_OBJECTS = 102
_TIMERS = 80

# Memory areas: Param1 of an object's first continuation record, Param10 of a register,
# timer or variable. The plug-in rejects other areas, object types and sizes with an error;
# here they count nothing.
_RAM = 0
_EEPROM = 3
_EEPROM_DIRECT = 4
# Bits an object of each type takes (types 1 to 7 take that many bits).
_OBJECT_BITS = {
    **{object_type: object_type for object_type in range(1, 9)},
    9: 16,
    10: 24,
    11: 32,
    12: 48,
    13: 64,
    14: 80,
    15: 112,
}
# Param8 of a register, timer or variable: its size in bytes.
_DATA_SIZES = frozenset((*range(15), 22, 23, 24, 33))
_DATA_RECORDS = (RecordType.REGISTER, RecordType.MEMORY_TIMER, RecordType.VARIABLE)


@dataclass(frozen=True)
class Resource:
    label: Text
    used: int
    maximum: int


def resources(model: Device) -> tuple[Resource, ...]:
    """RAM and EEPROM in bytes (a partly used byte counts), the group addresses, the
    connections, the objects and the timers, in the order of the status bar."""
    records = model.records().values()
    objects = [r for r in records if r.record_type == RecordType.COM_OBJECT]
    bits: dict[int, int] = dict.fromkeys((_RAM, _EEPROM, _EEPROM_DIRECT), 0)
    group_ids: list[int] = []
    internal = 0
    for record in objects:
        parts = [record, *map(model.record, model.chain(record.handle))]
        area = parts[1].params[0] & 0xFF if len(parts) > 1 else _RAM
        if area in bits:
            bits[area] += _OBJECT_BITS.get(record.params[7] & 0xFF, 0)
        group_ids += [part.params[13] for part in parts if part.params[13] > 0]
        internal += sum(1 for part in parts if part.params[18] > 0)
    for record in records:
        area, size = record.params[9] & 0xFF, record.params[7] & 0xFF
        if record.record_type in _DATA_RECORDS and area in bits and size in _DATA_SIZES:
            bits[area] += 8 * size
    # A byte of RAM flags per two objects (up to the highest number) and per two registers.
    highest = max([-1, *(r.params[3] for r in objects)])
    registers = sum(1 for r in records if r.record_type == RecordType.REGISTER)
    ram = _whole_bytes(bits[_RAM]) + (highest + 2) // 2 + (registers + 1) // 2
    # The bits left over in the directly addressed EEPROM are dropped.
    eeprom = _whole_bytes(bits[_EEPROM]) + bits[_EEPROM_DIRECT] // 8
    timers = sum(1 for r in records if r.record_type == RecordType.MEMORY_TIMER)
    return (
        Resource(RAM, ram, _RAM_SIZE),
        Resource(EEPROM, eeprom, _EEPROM_SIZE),
        Resource(GROUP_ADDRESSES, len(set(group_ids)), _GROUP_ADDRESSES),
        Resource(CONNECTIONS, len(group_ids) + internal, _CONNECTIONS),
        Resource(OBJECTS, len(objects), _OBJECTS),
        Resource(TIMERS, timers, _TIMERS),
    )


def _whole_bytes(bits: int) -> int:
    return -(-bits // 8)
