"""What the compiler parts share: the record source, the tables several parts read and write,
the compile context, the part interface and the order of the compile steps.

A part is a function ``part(context) -> {step name: function}``. ``compile_device`` calls every
part once after the context is built (the reading phase: a part reads its records and keeps
what it needs), then runs the returned functions in the order of ``STEPS`` (the building phase:
they append bytes to their blocks and set fields of the shared tables). Every name in ``STEPS``
is provided by one part at most; a step no part provides is skipped.

The shared tables are read before any part runs: ``objects``, ``registers``, ``timers``,
``variables``, ``modules`` and ``drivers``. The parts owning a module's functions set
``ComObject.module_index`` / ``value``, ``Timer.module_index``, ``Variable.module_index`` and
``Register.module_index`` / ``number`` / ``datapoint`` before the steps that write those
tables (``registers`` early, the others at the end of ``STEPS``).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from xknxeditor.vendor.lkext.asm import Assembler, Block
from xknxeditor.vendor.lkext.records import LkExtError, Record

__all__ = [
    "INTERNAL_GROUP",
    "MODULE_DRIVERS_5012",
    "RBG",
    "RTR",
    "STEPS",
    "TS",
    "VK",
    "ComObject",
    "CompilerError",
    "Context",
    "Descriptor",
    "Module",
    "ModuleDriver",
    "Part",
    "Register",
    "Source",
    "Step",
    "Timer",
    "Variable",
    "enum_text",
    "find_descriptor",
]

# Module types (driver descriptor word 0).
RTR = 0x0010
VK = 0x0011
RBG = 0x0043
TS = 0x800F

# Internal groups are numbered from here; they are no bus group addresses.
INTERNAL_GROUP = 0x80000

# The compile steps in the original order. Parts 9 to 13 provide the steps marked so.
STEPS: tuple[str, ...] = (
    "rtr",  # part 9: UserParameterRTR
    "rbg_lines",  # part 11: UserParameterRBGZeilen
    "rbg_alarm",  # part 11: UserParameterRBGAlarm
    "rbg_call_system",  # part 11: UserParameterRBGRufsystem
    "registers",  # part 8
    "rbg_general",  # part 11: UserParameterRBGAllgemein
    "rbg_light_scenes",  # part 11: UserParameterRBGLichtszenen
    "rbg_temperature",  # part 11: UserParameterRBGTemperatur
    "display_keys",  # part 10: UserParameterRBGTastenAllg / TastenFkt
    "vk",  # part 7
    "push_button_modules",  # part 10: UserParameterTSAllgemein / TSFunktionen
    "rbge",  # parts 12 and 13: the UserParameterRBGe* and UserRBGe* blocks
    "group_addresses",  # part 7
    "project_id",  # part 7
    "unique_id",  # part 7
    "objects",  # part 7
    "connections",  # part 7
    "konfig",  # part 8
    "timers",  # part 8
    "variables",  # part 8
    "module_drivers",  # part 8
    "modules",  # part 8
)

Step = Callable[[], None]


class CompilerError(LkExtError):
    """The configuration cannot be compiled. ``vendor_text`` is the plug-in's message (empty
    where the plug-in has none)."""

    def __init__(self, message: str, vendor_text: str = "") -> None:
        super().__init__(message)
        self.vendor_text = vendor_text


def enum_text(name: str, value: int) -> str:
    """The plug-in's message for a value its enumeration ``name`` does not have."""
    return f"Dieses enum '{name} = {value} wird nicht unterstützt!"


class Source:
    """The records of the device, looked up like the plug-in does."""

    def __init__(self, records: Sequence[Record]) -> None:
        self.records = tuple(records)
        self._handles: dict[int, Record] = {}
        for record in self.records:
            self._handles.setdefault(record.handle, record)

    def find(self, handle: int, vendor_text: str) -> Record:
        """The first record with ``handle``."""
        record = self._handles.get(handle)
        if record is None:
            raise CompilerError(f"Record {handle} does not exist", vendor_text)
        return record

    def of_type(self, record_type: int) -> list[Record]:
        return [r for r in self.records if r.record_type == record_type]

    def children(self, handle: int) -> list[Record]:
        return [r for r in self.records if r.parent == handle]

    def chain(self, record: Record) -> list[Record]:
        """The record and the records continuing it (``next``)."""
        chain = [record]
        while chain[-1].next:
            if any(r.handle == chain[-1].next for r in chain):
                raise CompilerError(f"The continuation of record {record.handle} loops")
            chain.append(
                self.find(
                    chain[-1].next, "Suchfehler: Src->Find<int>('Handle', Ds.Next, Ds)"
                )
            )
        return chain

    def descendants(self, handle: int) -> frozenset[int]:
        """The handles of all records below ``handle``."""
        found: set[int] = set()
        pending = [handle]
        while pending:
            for child in self.children(pending.pop()):
                if child.handle not in found:
                    found.add(child.handle)
                    pending.append(child.handle)
        return frozenset(found)


@dataclass(frozen=True)
class Descriptor:
    """A module driver descriptor of the plug-in profile: the module type and two bytes the
    driver table repeats."""

    module_type: int
    byte2: int
    byte3: int


# [SollModulTreiberDescriptor5012] of the plug-in profile (008_RBGB.ini), the descriptors
# the target system uses for application 5012. The fourth token of a profile line (the
# driver's word address) is left out: the tables compute it from the driver's flash range.
MODULE_DRIVERS_5012 = (
    Descriptor(RTR, 0x00, 0x09),
    Descriptor(RBG, 0x00, 0x08),
    Descriptor(VK, 0x00, 0x01),
    Descriptor(TS, 0x00, 0x01),
)


@dataclass(eq=False)
class ComObject:
    """A communication object. ``direction`` comes from the record continuing it (0 without
    one). ``module_index`` and ``value`` (12 bits) are set by the part owning the object."""

    record: Record
    direction: int
    module_index: int = 0
    value: int = 0

    @property
    def number(self) -> int:
        return self.record.params[3] & 0xFFFF

    @property
    def function(self) -> int:
        """The object's function code (``Param9``)."""
        return self.record.params[8] & 0xFF


@dataclass(eq=False)
class Register:
    """A register. ``number`` starts as the low byte of ``Param4`` and ``datapoint`` as
    ``Param4``; the display parts that give the register a datapoint set both (``number`` to
    the datapoint's low byte) and ``module_index``."""

    record: Record
    module_offset: int
    number: int
    datapoint: int
    module_index: int = 0


@dataclass(eq=False)
class Timer:
    """A timer; ``index`` is its number (its position among the timers), ``kind`` is
    ``Param4``. The part owning it sets ``module_index``."""

    record: Record
    index: int
    module_index: int = 0

    @property
    def kind(self) -> int:
        return self.record.params[3] & 0xFFFF


@dataclass(eq=False)
class Variable:
    """A variable; ``index`` is its number (its position among the variables), ``kind`` is
    ``Param4``. The part owning it sets ``module_index``."""

    record: Record
    index: int
    module_index: int = 0

    @property
    def kind(self) -> int:
        return self.record.params[3] & 0xFFFF


@dataclass(eq=False)
class ModuleDriver:
    """An entry of the module driver table: the descriptor of the module type and the flash
    range of the driver."""

    descriptor: Descriptor
    start: int
    end: int


@dataclass(eq=False)
class Module:
    """A module (display unit, controller, link controller, push-button module): its record,
    its position in the module table, the start of its parameter memory, the module offset
    its registers carry and the handles of the records below it. ``blocks`` holds the blocks
    created for this module, by name."""

    record: Record
    index: int
    descriptor: Descriptor
    base: int
    register_base: int
    members: frozenset[int]
    blocks: dict[str, Block] = field(default_factory=dict[str, Block])

    @property
    def module_type(self) -> int:
        return self.descriptor.module_type

    @property
    def handle(self) -> int:
        return self.record.handle


@dataclass(eq=False)
class Context:
    """One compile run. ``assemblers`` is keyed by the output section each one fills and
    ``blocks`` by block name (with several modules of one type, the last module's block).
    ``group_addresses`` is the sorted list of group addresses and internal groups (internal
    group numbers + 0x80000) once the step ``group_addresses`` ran. ``charset`` is the
    display's character set in the form the compiler reads (``smartsensor.charset``), None
    when not given. ``image`` is the bitmap file of the display's background picture (see
    ``display.background_image``), None for none."""

    source: Source
    physical_address: int
    unique_ids: bytes
    descriptors: tuple[Descriptor, ...]
    drivers: list[ModuleDriver]
    modules: list[Module]
    objects: list[ComObject]
    registers: list[Register]
    timers: list[Timer]
    variables: list[Variable]
    assemblers: dict[str, Assembler] = field(default_factory=dict[str, Assembler])
    blocks: dict[str, Block] = field(default_factory=dict[str, Block])
    group_addresses: list[int] = field(default_factory=list[int])
    charset: bytes | None = None
    image: bytes | None = None

    def descriptor(self, module_type: int) -> Descriptor:
        return find_descriptor(self.descriptors, module_type)

    def modules_of(self, module_type: int) -> list[Module]:
        return [m for m in self.modules if m.module_type == module_type]


def find_descriptor(descriptors: Sequence[Descriptor], module_type: int) -> Descriptor:
    """The profile's descriptor of ``module_type`` (the last one when several match)."""
    found = [d for d in descriptors if d.module_type == module_type]
    if not found:
        raise CompilerError(
            f"The profile has no module driver for module type {module_type:04X}",
            f"Keine Modulinformation für Modultyp {module_type:04X} gefunden",
        )
    return found[-1]


Part = Callable[[Context], Mapping[str, Step]]
