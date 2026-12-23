"""The Carel Modbus-KNX gateway's configuration in its application parameters, read and changed
the way its configuration tool does.

Parameters are addressed by key: their name (``GEN_slaveAddress``, ``objParam_knxType_0``),
except the byte order of a one-register value, whose parameter has the same name as the one
of two registers and the key ``<name>@1Reg``. Object numbers count from 1, the parameter names
from 0.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from decimal import Decimal

from xknxeditor.vendor.carel import rules
from xknxeditor.vendor.carel.blob import Languages, Variable
from xknxeditor.vendor.carel.files import (
    CROSSTABLES,
    VariableFile,
    apply_crosstable,
    referenced_only,
)

Values = Callable[[str], str | None]
Edits = list[tuple[str, str]]

ONE_REGISTER = "@1Reg"
ONE_REGISTER_TYPE = "en_endianType_1Reg"

NOTE, TIMESTAMP = "d_enableNote", "d_enableTimestamp"
SLAVE_ADDRESS = "GEN_slaveAddress"
BAUD = "GEN_uartBaud"
MAX_COILS = "GEN_maxMultipleCoils"
MAX_REGISTERS = "GEN_maxMultipleRegs"
TRANSMISSION_DELAY = "GEN_transmissionDelay"
TELEGRAMS_PER_SECOND = "GEN_maxNumOfTelegramsPerSecond"
CROSSTABLE = "GEN_mapChoiceInGeneral"
LAST_OBJECT = "GEN_numOfLastObjectFilledByEts"

# The general settings the user edits, with their limits.
GENERAL_LIMITS: dict[str, tuple[int, int]] = {
    SLAVE_ADDRESS: (1, 247),
    MAX_COILS: (1, 2000),
    MAX_REGISTERS: (1, 125),
    TRANSMISSION_DELAY: (1, 60),
    TELEGRAMS_PER_SECOND: (0, 50),
}
BAUD_RATES: tuple[int, ...] = (3, 6, 12, 24, 48, 96, 192, 384, 576, 768, 1152)

# The parameters of each object, by field name (``objParam_<field>_<i>``).
FIELDS: tuple[str, ...] = (
    "enable",
    "varname",
    "name",
    "description",
    "modBusType",
    "modBusValueType",
    "addressRead",
    "addressWrite",
    "accessType",
    "accessTypeDisable",
    "numOfRegs",
    "numOfRegsDiscr",
    "endiannType",
    "endiannType" + ONE_REGISTER,
    "bitPosition",
    "numOfbits",
    "dimension",
    "knxType",
    "a",
    "b",
    "c",
    "rounding",
    "boolMatchValue",
    "boolMatchInvert",
    "sendCond",
    "sendingDifference",
    "enableCyclicSend",
    "intervalCyclicSend",
    "intervalCyclicSendDis",
    "stringTableIndex",
    "skipForReading",
    "nextConnectedObj",
    "dummy",
)
TEXT_BYTES = 64
ENTRY_TEXT_BYTES = 14
TABLE_NAME_BYTES = 32
MAX_INTERVAL = 65535


def key(field: str, number: int) -> str:
    """The key of an object's parameter: ``objParam_<field>_<number - 1>``."""
    name, _, suffix = field.partition("@")
    return f"objParam_{name}_{number - 1}" + (f"@{suffix}" if suffix else "")


def parameter_key(name: str, type_name: str | None) -> str:
    """The key of a parameter of the application by its name and its type's name."""
    return name + ONE_REGISTER if type_name == ONE_REGISTER_TYPE else name


def entry_value_key(table: int, entry: int) -> str:
    return f"stringTableValue_{table}_{entry}"


def entry_text_key(table: int, entry: int) -> str:
    return f"stringTableTxt_{table}_{entry}"


def table_name_key(table: int) -> str:
    return f"stringTableName_{table}"


def fit(text: str, size: int, encoding: str) -> str:
    """``text`` cut to at most ``size`` bytes in ``encoding``."""
    while len(text.encode(encoding, errors="replace")) > size:
        text = text[:-1]
    return text


@dataclass(frozen=True)
class DataPoint:
    number: int
    enabled: bool
    varname: str
    name: str
    description: str
    modbus: int
    access: int
    value_kind: int
    address_read: int
    address_write: int
    registers: int
    dimension: int
    endianness: int
    bit_position: int
    num_bits: int
    knx_type: int
    a: int
    b: int
    c: int
    rounding: int
    truth_raw: int
    invert: bool
    send_condition: int
    difference_raw: int
    cyclic: bool
    interval: int
    string_table: int
    skip: int
    next_object: int

    @property
    def factor(self) -> str:
        return rules.scaled(self.a, self.c)

    @property
    def offset(self) -> str:
        return rules.scaled(self.b, self.c)

    @property
    def truth_value(self) -> int:
        return rules.decode_truth(self.truth_raw, self.value_kind)

    @property
    def difference(self) -> Decimal:
        return rules.decode_difference(self.knx_type, self.difference_raw)

    @property
    def endianness_choices(self) -> tuple[int, ...]:
        if not rules.is_register(self.modbus):
            return ()
        return rules.endianness_choices(self.dimension, self.registers)

    @property
    def editable_settings(self) -> frozenset[str]:
        """The settings the datapoint's detail view lets the user change."""
        found = {"name", "description", "send_condition", "cyclic"}
        register = rules.is_register(self.modbus)
        if self.endianness_choices:
            found.add("endianness")
        if register:
            found |= {"bit_position", "num_bits"}
        if self.knx_type == 1:
            found.add("invert")
            if register:
                found.add("truth_value")
        else:
            found |= {"factor", "offset", "rounding"}
        if self.knx_type == 16:
            found.add("string_table")
        if self.send_condition == rules.ON_DIFFERENCE:
            found.add("difference")
        if self.cyclic:
            found.add("interval")
        return frozenset(found)


@dataclass(frozen=True)
class StringTable:
    index: int
    name: str
    values: tuple[int, ...]
    texts: tuple[str, ...]

    @property
    def count(self) -> int:
        return rules.entry_count(self.values)


@dataclass(frozen=True)
class General:
    slave_address: int
    baud: int
    max_coils: int
    max_registers: int
    transmission_delay: int
    telegrams_per_second: int
    crosstable: int
    last_object: int


class Plan:
    """Parameter values with the changes planned so far on top."""

    def __init__(self, values: Values, encoding: str = "latin-1") -> None:
        self._values = values
        self.encoding = encoding
        self.changes: dict[str, str] = {}

    def get(self, k: str) -> str:
        if k in self.changes:
            return self.changes[k]
        return self._values(k) or ""

    def int(self, k: str, default: int = 0) -> int:
        try:
            return int(self.get(k))
        except ValueError:
            return default

    def set(self, k: str, value: str | int) -> None:
        self.changes[k] = str(value)

    def field(self, f: str, number: int, default: int = 0) -> int:
        return self.int(key(f, number), default)

    def text(self, f: str, number: int) -> str:
        return self.get(key(f, number))

    def set_field(self, f: str, number: int, value: str | int) -> None:
        self.set(key(f, number), value)

    def edits(self) -> Edits:
        """The planned values that differ from the parameters."""
        return [(k, v) for k, v in self.changes.items() if (self._values(k) or "") != v]


def object_count(names: Iterable[str]) -> int:
    """The number of objects the application has (one ``objParam_enable_<i>`` each)."""
    return sum(1 for n in names if n.startswith("objParam_enable_"))


def datapoint(plan: Plan, number: int) -> DataPoint:
    f = plan.field
    registers = f("numOfRegs", number)
    modbus = f("modBusType", number)
    endianness_field = (
        "endiannType" + ONE_REGISTER
        if rules.is_register(modbus) and registers == 1
        else "endiannType"
    )
    return DataPoint(
        number=number,
        enabled=f("enable", number) == 1,
        varname=plan.text("varname", number),
        name=plan.text("name", number),
        description=plan.text("description", number),
        modbus=modbus,
        access=f("accessType", number),
        value_kind=f("modBusValueType", number),
        address_read=f("addressRead", number),
        address_write=f("addressWrite", number),
        registers=registers
        if rules.is_register(modbus)
        else f("numOfRegsDiscr", number, 1),
        dimension=f("dimension", number, 1),
        endianness=f(endianness_field, number),
        bit_position=f("bitPosition", number),
        num_bits=f("numOfbits", number),
        knx_type=f("knxType", number),
        a=f("a", number, 1),
        b=f("b", number),
        c=f("c", number, 1),
        rounding=f("rounding", number),
        truth_raw=f("boolMatchValue", number, 1),
        invert=f("boolMatchInvert", number) == 1,
        send_condition=f("sendCond", number),
        difference_raw=f("sendingDifference", number, 1),
        cyclic=f("enableCyclicSend", number) == 1,
        interval=f("intervalCyclicSend", number, 1),
        string_table=f("stringTableIndex", number, rules.NO_STRING_TABLE),
        skip=f("skipForReading", number),
        next_object=f("nextConnectedObj", number),
    )


def general(plan: Plan) -> General:
    return General(
        slave_address=plan.int(SLAVE_ADDRESS, 1),
        baud=plan.int(BAUD, 96),
        max_coils=plan.int(MAX_COILS, 2000),
        max_registers=plan.int(MAX_REGISTERS, 125),
        transmission_delay=plan.int(TRANSMISSION_DELAY, 2),
        telegrams_per_second=plan.int(TELEGRAMS_PER_SECOND),
        crosstable=plan.int(CROSSTABLE),
        last_object=plan.int(LAST_OBJECT, -1),
    )


def string_table(plan: Plan, index: int) -> StringTable:
    return StringTable(
        index=index,
        name=plan.get(table_name_key(index)),
        values=tuple(
            plan.int(entry_value_key(index, e), rules.UNUSED_ENTRY)
            for e in range(rules.STRING_ENTRIES)
        ),
        texts=tuple(
            plan.get(entry_text_key(index, e)) for e in range(rules.STRING_ENTRIES)
        ),
    )


def enabled_numbers(plan: Plan, count: int) -> list[int]:
    return [n for n in range(1, count + 1) if plan.field("enable", n) == 1]


# -- operations ------------------------------------------------------------------------------


def open_page(plan: Plan) -> None:
    """What opening the configuration does: the parameter page's hint to use the tool and the
    build stamp are hidden."""
    plan.set(NOTE, 0)
    plan.set(TIMESTAMP, 0)


def rechain(plan: Plan, count: int) -> None:
    members = [
        rules.ChainMember(n, plan.field("modBusType", n), plan.field("addressRead", n))
        for n in enabled_numbers(plan, count)
    ]
    for number, (skip, nxt) in rules.chaining(
        members, plan.int(MAX_COILS, 2000), plan.int(MAX_REGISTERS, 125)
    ).items():
        plan.set_field("skipForReading", number, skip)
        plan.set_field("nextConnectedObj", number, nxt)


def _last_object(plan: Plan, count: int) -> None:
    numbers = enabled_numbers(plan, count)
    plan.set(LAST_OBJECT, numbers[-1] - 1 if numbers else -1)


def reset_all(plan: Plan, count: int) -> list[int]:
    """Disable every datapoint, as importing a new variable file does; the numbers disabled."""
    numbers = enabled_numbers(plan, count)
    for number in numbers:
        plan.set_field("knxType", number, rules.NOT_USED)
        plan.set_field("enable", number, 0)
    plan.set(LAST_OBJECT, -1)
    return numbers


def import_file(
    plan: Plan,
    count: int,
    file: VariableFile,
    languages: Languages,
    crosstable: int | None,
) -> tuple[tuple[Variable, ...], Languages]:
    """Import a variable file: every datapoint is disabled, the crosstable (1..5; None: none
    chosen, the setting stays) moves the addresses of a file that asks for one. The variables
    and the languages to store."""
    reset_all(plan, count)
    variables = file.variables
    if not file.asks_crosstable:
        plan.set(CROSSTABLE, 0)
    elif crosstable is not None:
        if not 1 <= crosstable <= len(CROSSTABLES):
            raise ValueError(f"The crosstable must be from 1 to {len(CROSSTABLES)}")
        plan.set(CROSSTABLE, crosstable)
        variables = apply_crosstable(variables, crosstable)
    return variables, referenced_only(languages, variables)


def free_number(plan: Plan, count: int) -> int | None:
    return next((n for n in range(1, count + 1) if plan.field("enable", n) != 1), None)


def add(plan: Plan, count: int, variable: Variable, description: str) -> int:
    """Add a datapoint for ``variable`` on the first free object; its number."""
    modbus = rules.modbus_type(variable)
    if modbus is None:
        raise ValueError(
            f"The variable {variable.mnemonic} has a type or access the gateway cannot use "
            f"(type {variable.var_type}, access {variable.rw})"
        )
    number = free_number(plan, count)
    if number is None:
        raise ValueError("Every object of the gateway is used")
    s = plan.set_field
    s("modBusType", number, modbus)
    s("modBusValueType", number, rules.value_type(variable))
    s("endiannType", number, 0)
    s("endiannType" + ONE_REGISTER, number, 0)
    s("rounding", number, 0)
    s("sendCond", number, rules.NO_SEND)
    s("sendingDifference", number, 1)
    s("intervalCyclicSend", number, 1)
    s("enableCyclicSend", number, 0)
    s("numOfRegs", number, rules.register_count(variable.dimension))
    s("bitPosition", number, variable.bit_position)
    s("numOfbits", number, variable.length)
    s("a", number, 1)
    s("b", number, 0)
    s("c", number, 1)
    s("addressRead", number, variable.index)
    s("addressWrite", number, variable.index_write)
    s("accessType", number, variable.rw & 3)
    s("dimension", number, variable.dimension)
    s("boolMatchValue", number, 1)
    s("boolMatchInvert", number, 0)
    s("stringTableIndex", number, rules.NO_STRING_TABLE)
    s("varname", number, fit(variable.mnemonic, TEXT_BYTES, plan.encoding))
    s("name", number, fit(variable.mnemonic[:64], TEXT_BYTES, plan.encoding))
    s("description", number, fit(description[:64], TEXT_BYTES, plan.encoding))
    s("enable", number, 1)
    s("skipForReading", number, 1)
    s("nextConnectedObj", number, 0)
    s("knxType", number, 1)
    rechain(plan, count)
    plan.set(LAST_OBJECT, number - 1)
    return number


def delete(plan: Plan, count: int, number: int) -> list[tuple[int, int]]:
    """Delete the datapoint ``number``: every later one moves down by one object. The moves
    ``(from, to)``, in order; the last enabled object is disabled."""
    numbers = enabled_numbers(plan, count)
    if number not in numbers:
        raise ValueError(f"Object {number} is no datapoint")
    p = numbers.index(number)
    moves = [(numbers[j + 1], numbers[j]) for j in range(p, len(numbers) - 1)]
    for source, target in moves:
        for f in FIELDS:
            plan.set_field(f, target, plan.text(f, source))
    last = numbers[-1]
    plan.set_field("knxType", last, rules.NOT_USED)
    plan.set_field("enable", last, 0)
    rechain(plan, count)
    _last_object(plan, count)
    return moves


def set_knx_type(plan: Plan, number: int, knx_type: int) -> None:
    """Set the KNX type: the sending difference starts at its least value, and a send condition
    the type does not offer becomes "no send"."""
    if knx_type not in rules.KNX_TYPES:
        raise ValueError(f"{knx_type} is no KNX type of the gateway")
    plan.set_field("knxType", number, knx_type)
    limits = rules.difference_limits(knx_type)
    plan.set_field(
        "sendingDifference", number, rules.encode_difference(knx_type, limits.minimum)
    )
    if plan.field("sendCond", number) not in rules.send_conditions(knx_type):
        plan.set_field("sendCond", number, rules.NO_SEND)


def set_scaling(plan: Plan, number: int, factor: str, offset: str) -> None:
    a, b, c = rules.scaling(factor, offset)
    plan.set_field("a", number, a)
    plan.set_field("b", number, b)
    plan.set_field("c", number, c)


def set_text(plan: Plan, number: int, f: str, text: str) -> None:
    if len(text.encode(plan.encoding, errors="replace")) > TEXT_BYTES:
        raise ValueError(f"The text is longer than {TEXT_BYTES} characters")
    plan.set_field(f, number, text)


def set_num_bits(plan: Plan, number: int, num_bits: int) -> None:
    point = datapoint(plan, number)
    if not rules.is_register(point.modbus):
        raise ValueError("Only a register has a number of bits")
    maximum = rules.max_bits(point.registers)
    if not 1 <= num_bits <= maximum:
        raise ValueError(f"The number of bits must be from 1 to {maximum}")
    plan.set_field("numOfbits", number, num_bits)
    position = rules.max_bit_position(point.registers, num_bits)
    if point.bit_position > position:
        plan.set_field("bitPosition", number, position)
    limits = rules.truth_limits(point.value_kind, num_bits)
    plan.set_field(
        "boolMatchValue",
        number,
        rules.encode_truth(rules.clamp(point.truth_value, limits)),
    )


def set_bit_position(plan: Plan, number: int, position: int) -> None:
    point = datapoint(plan, number)
    if not rules.is_register(point.modbus):
        raise ValueError("Only a register has a bit position")
    maximum = rules.max_bit_position(point.registers, point.num_bits)
    if not 0 <= position <= maximum:
        raise ValueError(f"The bit position must be from 0 to {maximum}")
    plan.set_field("bitPosition", number, position)


def set_truth_value(plan: Plan, number: int, value: int) -> None:
    point = datapoint(plan, number)
    if point.knx_type != 1:
        raise ValueError("Only a DPT 1 datapoint has a truth value")
    if not rules.is_register(point.modbus):
        raise ValueError("A coil or discrete input has no truth value")
    low, high = rules.truth_limits(point.value_kind, point.num_bits)
    if not low <= value <= high:
        raise ValueError(f"The truth value must be from {low} to {high}")
    plan.set_field("boolMatchValue", number, rules.encode_truth(value))


def set_endianness(plan: Plan, number: int, value: int) -> None:
    point = datapoint(plan, number)
    if value not in point.endianness_choices:
        raise ValueError("The byte order is not offered for this datapoint")
    f = "endiannType" + ONE_REGISTER if point.registers == 1 else "endiannType"
    plan.set_field(f, number, value)


def set_send_condition(plan: Plan, number: int, condition: int) -> None:
    if condition not in rules.send_conditions(plan.field("knxType", number)):
        raise ValueError("The send condition is not offered for this KNX type")
    plan.set_field("sendCond", number, condition)


def set_difference(plan: Plan, number: int, text: str) -> None:
    knx_type = plan.field("knxType", number)
    plan.set_field(
        "sendingDifference",
        number,
        rules.encode_difference(knx_type, rules.parse_decimal(text)),
    )


def set_interval(plan: Plan, number: int, seconds: int) -> None:
    if not 1 <= seconds <= MAX_INTERVAL:
        raise ValueError(f"The interval must be from 1 to {MAX_INTERVAL} seconds")
    plan.set_field("intervalCyclicSend", number, seconds)


def set_choice(plan: Plan, number: int, f: str, value: int) -> None:
    """Set rounding (0..4), boolMatchInvert / enableCyclicSend (0, 1) or stringTableIndex
    (0..7, 255)."""
    allowed = {
        "rounding": range(5),
        "boolMatchInvert": range(2),
        "enableCyclicSend": range(2),
        "stringTableIndex": [*range(rules.STRING_TABLES), rules.NO_STRING_TABLE],
    }[f]
    if value not in allowed:
        raise ValueError(f"{value} is not a value of {f}")
    plan.set_field(f, number, value)


def set_general(plan: Plan, count: int, k: str, value: int) -> None:
    if k == BAUD:
        if value not in BAUD_RATES:
            raise ValueError(f"{value} is not a baud rate of the gateway")
    else:
        low, high = GENERAL_LIMITS[k]
        if not low <= value <= high:
            raise ValueError(f"The value must be from {low} to {high}")
    plan.set(k, value)
    if k in (MAX_COILS, MAX_REGISTERS):
        rechain(plan, count)


def set_table_name(plan: Plan, table: int, name: str) -> None:
    if len(name.encode(plan.encoding, errors="replace")) > TABLE_NAME_BYTES:
        raise ValueError(f"The name is longer than {TABLE_NAME_BYTES} characters")
    plan.set(table_name_key(table), name)


def set_entry_count(plan: Plan, table: int, count: int) -> None:
    if not 0 <= count <= rules.STRING_ENTRIES:
        raise ValueError(f"A table has 0 to {rules.STRING_ENTRIES} entries")
    values = string_table(plan, table).values
    for entry, value in enumerate(rules.with_entry_count(values, count)):
        plan.set(entry_value_key(table, entry), value)


def set_entry(
    plan: Plan, table: int, entry: int, value: int | None, text: str | None
) -> None:
    current = string_table(plan, table)
    if not 0 <= entry < current.count:
        raise ValueError(f"Table {table + 1} has no entry {entry + 1}")
    if value is not None:
        if not 0 <= value <= 32767:
            raise ValueError("The value must be from 0 to 32767")
        plan.set(entry_value_key(table, entry), value)
    if text is not None:
        if len(text.encode(plan.encoding, errors="replace")) > ENTRY_TEXT_BYTES:
            raise ValueError(f"The text is longer than {ENTRY_TEXT_BYTES} characters")
        plan.set(entry_text_key(table, entry), text)
