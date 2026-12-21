"""The record lines of the plug-in's configuration database.

A line holds the 41 columns of ``COLUMNS`` as one comma-separated text (``commatext``): six
key columns, Param1..Param19 (integers), Bool1..Bool10 (``true``/``false``), String1..String5
and the end mark ``Ende``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

from xknxeditor.vendor.lkext import commatext

__all__ = [
    "BOOL_COUNT",
    "COLUMNS",
    "COMPANY_LINE",
    "END_MARK",
    "HEADER_LINE",
    "MIN_ITEMS",
    "PARAM_COUNT",
    "STRING_COUNT",
    "LkExtError",
    "Record",
    "RecordType",
]

PARAM_COUNT = 19
BOOL_COUNT = 10
STRING_COUNT = 5

COLUMNS: tuple[str, ...] = (
    "Handle",
    "Name",
    "Typ",
    "Parent",
    "System",
    "Next",
    *(f"Param{n}" for n in range(1, PARAM_COUNT + 1)),
    *(f"Bool{n}" for n in range(1, BOOL_COUNT + 1)),
    *(f"String{n}" for n in range(1, STRING_COUNT + 1)),
    "Endekennung",
)
END_MARK = "Ende"
# Shorter lines are rejected; the columns after the 39th default to empty.
MIN_ITEMS = 39

HEADER_LINE = "#" + commatext.write(COLUMNS)
COMPANY_LINE = "#Elka Elektronik GmbH"

_PARAMS = slice(6, 6 + PARAM_COUNT)
_BOOLS = slice(_PARAMS.stop, _PARAMS.stop + BOOL_COUNT)
_STRINGS = slice(_BOOLS.stop, _BOOLS.stop + STRING_COUNT)
_EMPTY_NAME = '""'
_TRUE = ("true", "TRUE")
_INT32_MIN, _INT32_MAX = -(2**31), 2**31 - 1
_INT16_MIN, _INT16_MAX = -(2**15), 2**15 - 1


class LkExtError(ValueError):
    """The data is not a readable plug-in configuration."""


class RecordType(IntEnum):
    """The known values of the ``Typ`` column."""

    CONTINUATION = 2
    SYSTEM = 109
    GROUP_ADDRESS_FOLDER = 203
    INTERNAL_ADDRESS_FOLDER = 204
    COM_OBJECT = 806
    INTERNAL_OBJECT = 807
    REGISTER = 900
    MEMORY_TIMER = 901
    VARIABLE = 902
    LINK = 903
    MAIN_GROUP = 5001
    MIDDLE_GROUP = 5002
    SUB_GROUP = 5003
    INTERNAL_ADDRESS = 5006
    ROOM_CONTROL_UNIT = 6331
    DISPLAY = 6332
    DISPLAY_LEVEL_0 = 6333
    DISPLAY_LEVEL_0_LINE = 6334
    LINE = 6335
    ROOM_TEMPERATURE = 6336
    HEATING_CLOCK = 6339
    CALL_SYSTEM = 6340
    CALL_SYSTEM_MESSAGE = 6341
    CONTROLLER_FUNCTION = 6342
    CONTROLLER_SETPOINTS = 6343
    CONTROLLER_FUNCTIONALITY = 6344
    CONTROLLER_OUTPUT_STATUS = 6345
    LOGIC_FOLDER = 6346
    LOGIC_GATE = 6347
    LOGIC_GATE_INPUT = 6349
    LOGIC_GATE_OUTPUT = 6350
    DEVICE_ROCKERS = 6352
    MODULE_ROCKERS = 6353
    PUSH_BUTTON_DISABLE = 6354
    PUSH_BUTTON_ACTUATION = 6355
    BUTTON = 6356
    BUTTON_NONE = 6358
    BUTTON_SWITCH = 6359
    BUTTON_DIM = 6360
    BUTTON_BLIND = 6361
    BUTTON_SCENE_EXTENSION = 6362
    BUTTON_VALUE = 6363
    BUTTON_ANALOG_VALUE = 6364
    BUTTON_CONTROLLER = 6365
    ROCKER = 6366
    ROCKER_NONE = 6367
    ROCKER_SWITCH = 6368
    ROCKER_DIM = 6369
    ROCKER_BLIND = 6370
    ROCKER_CONTROLLER = 6371
    ROCKER_UNIVERSAL_VALUE = 6372
    ROCKER_STATUS = 6373
    DISPLAY_LEVEL_1 = 6374
    FUNCTION_DATE_TIME = 6375
    FUNCTION_BRIGHTNESS = 6376
    FUNCTION_SWITCH = 6377
    FUNCTION_BLIND = 6378
    FUNCTION_FORCED_CONTROL = 6379
    FUNCTION_ASCII = 6380
    FUNCTION_SCENE = 6381
    FUNCTION_ACCESS_CONTROL = 6382
    FUNCTION_MENU_ITEM = 6383
    DISPLAY_LEVEL_2 = 6384
    SCENE_FUNCTION = 6385
    SCENE = 6386
    FUNCTION_VALUE = 6387
    ALARM_MESSAGE = 6388
    SOFTWARE_MODULE_FOLDER = 6390
    HARDWARE_MODULE_FOLDER = 6391


@dataclass(frozen=True)
class Record:
    """One record line. ``params[n - 1]`` is the column ParamN, likewise ``bools`` and
    ``strings``. ``next`` is the handle of the record that continues this one (0 for none)."""

    handle: int
    name: str
    record_type: int
    parent: int = 0
    system: int = 0
    next: int = 0
    params: tuple[int, ...] = (0,) * PARAM_COUNT
    bools: tuple[bool, ...] = (False,) * BOOL_COUNT
    strings: tuple[str, ...] = ("",) * STRING_COUNT

    def __post_init__(self) -> None:
        if len(self.params) != PARAM_COUNT:
            raise ValueError(
                f"A record has {PARAM_COUNT} Param columns, not {len(self.params)}"
            )
        if len(self.bools) != BOOL_COUNT:
            raise ValueError(
                f"A record has {BOOL_COUNT} Bool columns, not {len(self.bools)}"
            )
        if len(self.strings) != STRING_COUNT:
            raise ValueError(
                f"A record has {STRING_COUNT} String columns, not {len(self.strings)}"
            )
        if not _INT16_MIN <= self.record_type <= _INT16_MAX:
            raise ValueError(f"Record type {self.record_type} is out of range")
        for value in (self.handle, self.parent, self.system, self.next, *self.params):
            if not _INT32_MIN <= value <= _INT32_MAX:
                raise ValueError(f"Record value {value} is out of range")

    def to_line(self) -> str:
        """The record as a line of text (without line break). The name and strings must not
        contain NUL, CR or LF, which a line cannot carry."""
        for text in (self.name, *self.strings):
            if any(char in text for char in "\0\r\n"):
                raise ValueError(f"Record text {text!r} contains NUL, CR or LF")
        numbers = (self.parent, self.system, self.next, *self.params)
        return commatext.write(
            [
                str(int(self.handle)),
                self.name or _EMPTY_NAME,
                str(int(self.record_type)),
                *(str(int(value)) for value in numbers),
                *("true" if value else "false" for value in self.bools),
                *self.strings,
                END_MARK,
            ]
        )

    @classmethod
    def from_line(cls, line: str) -> Record:
        """The record of a line of text. A number that does not parse reads as 0, a Bool column
        is true only for ``true`` or ``TRUE``, and the name is taken as written (an empty name
        written by ``to_line`` comes back as ``""``)."""
        items = commatext.read(line)
        if len(items) < MIN_ITEMS:
            handle = items[0] if items else ""
            name = items[1] if len(items) > 1 else ""
            raise LkExtError(
                f"Record {handle} {name!r} has {len(items)} columns, at least {MIN_ITEMS} expected"
            )
        items += [""] * (len(COLUMNS) - len(items))
        return cls(
            handle=_to_int(items[0]),
            name=items[1],
            record_type=_wrap16(_to_int(items[2])),
            parent=_to_int(items[3]),
            system=_to_int(items[4]),
            next=_to_int(items[5]),
            params=tuple(_to_int(item) for item in items[_PARAMS]),
            bools=tuple(item in _TRUE for item in items[_BOOLS]),
            strings=tuple(items[_STRINGS]),
        )


def _to_int(text: str) -> int:
    """A signed 32-bit decimal number, 0 for anything else."""
    digits = text[1:] if text.startswith(("+", "-")) else text
    if not (digits.isascii() and digits.isdigit()):
        return 0
    digits = digits.lstrip("0")
    if len(digits) > 10:
        return 0
    value = int(digits or "0") * (-1 if text.startswith("-") else 1)
    return value if _INT32_MIN <= value <= _INT32_MAX else 0


def _wrap16(value: int) -> int:
    """The value as the record type column holds it (16 bits, signed)."""
    return (value + 0x8000) % 0x10000 - 0x8000
