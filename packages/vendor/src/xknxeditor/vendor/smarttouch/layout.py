"""The static layout of a SmartTouch application program, found by the names of its parameters.

Application parameters are named ``P-{channel:X4}[-{sub:X4}]-{special}``; a module parameter is
found by the end of its parameter's name. A channel's ``ModuleExists{n}`` refs switch its modules
on: the n-th ref in order gates the n-th ``Module`` of the channel in document order.

The layout is the same in every language and kept per application; the texts of a program in its
language are read by :class:`Texts`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from functools import cached_property

from xknxeditor.namespaces.intermediate import (
    Access,
    ApplicationProgram,
    ApplicationProgramChannel,
    ApplicationProgramStaticParametersUnion,
    ChannelChoose,
    ChannelIndependentBlock,
    ComObjectParameterBlock,
    ComObjectParameterChoose,
    ComObjectRefRef,
    DependentChannelChoose,
    Module,
    ModuleDefStaticParametersUnion,
    ModuleNumericArg,
    ParameterBase,
    ParameterRef,
    ParameterRefRef,
    ParameterTypeTypeFloat,
    ParameterTypeTypeNumber,
    ParameterTypeTypeRestriction,
    ParameterTypeTypeRestrictionEnumeration,
    ParameterTypeTypeText,
    ParameterTypeTypeTime,
    Repeat,
)

from .profile import ControlType, profile_of

# A choose a parameter or group object is under: the ref it tests and the test of the branch
# (None: default).
Condition = tuple[str, str | None]
Chain = tuple[Condition, ...]

# Parameters the configuration never writes: fixed per type, or computed by the application.
_NEVER_WRITTEN = re.compile(
    r"-(ControlType|NumberDatapoint|SizeOfConfigBlock|ApplicationId|ApplicationVersion"
    r"|DeviceConfigSize)$|-DpCfg_|-oPtr_"
)
_INSTANCE = re.compile(r"(.*_MD-\d+_M-\d+_MI-1)_")
_OPERATORS = ("!=", ">=", "<=", ">", "<", "=")
_CONTROL_SIZES = "Ext-PT-CtrlDefaultSize"
_CONTROL_NAMES = "Ext-PT-CtrlFunctionCode"


def satisfies(test: str | None, value: str | None) -> bool:
    """Whether ``value`` takes the branch with ``test``: one of its space separated tokens is the
    value or a comparison (``!=0``, ``<5``) it passes; operands are compared as integers."""
    if test is None or value is None:
        return False
    for token in test.split():
        op = next((op for op in _OPERATORS if token.startswith(op)), None)
        if op is None:
            try:
                if float(token) == float(value):
                    return True
            except ValueError:
                if token == value:
                    return True
            continue
        try:
            left, right = int(value), int(token[len(op) :])
        except ValueError:
            continue
        if {
            "!=": left != right,
            ">=": left >= right,
            "<=": left <= right,
            ">": left > right,
            "<": left < right,
            "=": left == right,
        }[op]:
            return True
    return False


@dataclass(frozen=True)
class Ref:
    """A parameter ref of the application or of a module definition."""

    id: str
    name: str
    parameter_name: str
    parameter_id: str
    default: str
    access: Access
    type_name: str
    text_bytes: int | None
    enum_values: tuple[int, ...]
    tag: str | None = None
    enum_texts: tuple[str, ...] = ()
    """The texts of ``enum_values``, in the same order."""
    kind: str = ""
    """``restriction``, ``number``, ``float``, ``time`` or ``text``; empty for other types."""
    calculated: bool = False
    """The application computes it (its text is ``CalcParam`` in every language)."""

    @property
    def writable(self) -> bool:
        """False for the parameters the configuration never writes."""
        return (
            not self.calculated and _NEVER_WRITTEN.search(self.parameter_name) is None
        )


@dataclass(frozen=True)
class Slot:
    """A ``Module`` of a channel, switched on by its ``ModuleExists`` ref."""

    module: str
    definition: str
    module_exists: str
    chain: Chain
    arguments: tuple[tuple[str, int], ...] = ()
    """The numeric arguments of the module: (argument id, value)."""

    @property
    def instance(self) -> str:
        return f"{self.module}_MI-1"

    def qualify(self, ref_id: str) -> str:
        """The id of a ref of the module definition in this module's instance."""
        prefix = f"{self.definition}_"
        if ref_id.startswith(prefix):
            return f"{self.instance}_{ref_id[len(prefix) :]}"
        return ref_id


@dataclass(frozen=True)
class Channel:
    number: int
    refs: tuple[str, ...]
    slots: tuple[Slot, ...]


@dataclass(frozen=True)
class Definition:
    """A module definition: its refs in order and the chooses each of its parameter and group
    object refs is under."""

    id: str
    refs: tuple[str, ...]
    chains: dict[str, tuple[Chain, ...]]


@dataclass
class _Scope:
    """What a walk of a dynamic section finds: refs with their chains, and per channel its refs
    and modules."""

    chains: dict[str, list[Chain]] = field(default_factory=dict[str, list[Chain]])
    channels: dict[int, tuple[list[str], list[tuple[Module, Chain]]]] = field(
        default_factory=dict[int, tuple[list[str], list[tuple[Module, Chain]]]]
    )

    def walk(self, nodes: Sequence[object], chain: Chain, channel: int | None) -> None:
        for node in nodes:
            if isinstance(node, ComObjectRefRef):
                self.chains.setdefault(node.ref_id, []).append(chain)
            elif isinstance(node, ParameterRefRef):
                self.chains.setdefault(node.ref_id, []).append(chain)
                if channel is not None:
                    refs = self.channels[channel][0]
                    if node.ref_id not in refs:
                        refs.append(node.ref_id)
            elif isinstance(node, Module):
                if channel is not None:
                    self.channels[channel][1].append((node, chain))
            elif isinstance(node, ApplicationProgramChannel):
                number = int(node.number)
                self.channels.setdefault(number, ([], []))
                self.walk(node.choice, chain, number)
            elif isinstance(
                node, (ChannelChoose, ComObjectParameterChoose, DependentChannelChoose)
            ):
                for when in node.when:
                    test = None if when.default else when.test
                    self.walk(when.choice, (*chain, (node.param_ref_id, test)), channel)
            elif isinstance(
                node, (ComObjectParameterBlock, ChannelIndependentBlock, Repeat)
            ):
                self.walk(node.choice, chain, channel)


class Layout:
    """What the configuration needs of an application program, derived once per application."""

    def __init__(self, program: ApplicationProgram) -> None:
        self.app_id = program.id
        self._suffixed: dict[tuple[str, str], list[str]] = {}
        types = {
            t.id: t
            for t in (
                program.static.parameter_types.parameter_type
                if program.static.parameter_types is not None
                else ()
            )
        }
        self.refs: dict[str, Ref] = {}

        def add_refs(
            parameters: Iterable[object], refs: Iterable[ParameterRef]
        ) -> list[str]:
            by_id = {p.id: p for p in _parameters(parameters)}
            order: list[str] = []
            for ref in refs:
                parameter = by_id.get(ref.ref_id)
                if parameter is None:
                    continue
                kind = types.get(parameter.parameter_type)
                choice = kind.choice if kind is not None else None
                self.refs[ref.id] = Ref(
                    id=ref.id,
                    name=ref.name or parameter.name,
                    parameter_name=parameter.name,
                    parameter_id=parameter.id,
                    default=ref.value if ref.value is not None else parameter.value,
                    access=ref.access if ref.access is not None else parameter.access,
                    type_name=kind.name if kind is not None else "",
                    text_bytes=choice.size_in_bit // 8
                    if isinstance(choice, ParameterTypeTypeText)
                    else None,
                    enum_values=tuple(e.value for e in choice.enumeration)
                    if isinstance(choice, ParameterTypeTypeRestriction)
                    else (),
                    tag=ref.tag,
                    enum_texts=tuple(e.text or "" for e in choice.enumeration)
                    if isinstance(choice, ParameterTypeTypeRestriction)
                    else (),
                    kind=_kind(choice),
                    calculated=parameter.text == "CalcParam",
                )
                order.append(ref.id)
            return order

        static = program.static
        self.order = add_refs(
            _static_parameters(program),
            static.parameter_refs.parameter_ref
            if static.parameter_refs is not None
            else (),
        )
        self.definitions: dict[str, Definition] = {}
        for md in program.module_defs.module_def if program.module_defs else ():
            refs = add_refs(
                md.static.parameters.choice if md.static.parameters else (),
                md.static.parameter_refs.parameter_ref
                if md.static.parameter_refs
                else (),
            )
            scope = _Scope()
            scope.walk(md.dynamic.choice if md.dynamic else (), (), None)
            self.definitions[md.id] = Definition(
                md.id, tuple(refs), {r: tuple(c) for r, c in scope.chains.items()}
            )
        scope = _Scope()
        scope.walk(program.dynamic.choice if program.dynamic else (), (), None)
        self.chains: dict[str, tuple[Chain, ...]] = {
            r: tuple(c) for r, c in scope.chains.items()
        }
        self.by_name: dict[str, list[str]] = {}
        for ref_id in self.order:
            self.by_name.setdefault(self.refs[ref_id].name, []).append(ref_id)
        self.channels: dict[int, Channel] = {}
        for number, (refs, modules) in scope.channels.items():
            exists = self.module_exists(number)
            if modules and len(exists) != len(modules):
                raise ValueError(
                    f"Channel {number} has {len(modules)} modules but "
                    f"{len(exists)} ModuleExists parameters"
                )
            slots = tuple(
                Slot(
                    m.id,
                    m.ref_id,
                    gate,
                    chain,
                    tuple(
                        (a.ref_id, a.value)
                        for a in m.choice
                        if isinstance(a, ModuleNumericArg) and a.value is not None
                    ),
                )
                for (m, chain), gate in zip(modules, exists, strict=False)
            )
            self.channels[number] = Channel(number, tuple(refs), slots)
        self.slots: dict[str, tuple[Channel, int]] = {
            slot.instance: (channel, n)
            for channel in self.channels.values()
            for n, slot in enumerate(channel.slots)
        }
        profile = profile_of(program.id)
        self.controls: dict[int, ControlType] = {
            t.function_code: t for t in profile.controls
        }
        for e in () if profile.controls else _enumeration(program, _CONTROL_SIZES):
            data = e.binary_value or b"\0\0"
            if e.value == 0 or len(data) < 2:
                continue
            self.controls[e.value] = ControlType(
                e.value,
                data[1] & 0x0F,
                data[1] >> 4,
                data[0] & 0x0F if profile.color_schemes else 0,
                e.value in profile.row_setting,
            )

    def name(self, channel: int, special: str) -> str:
        return f"P-{channel:04X}-{special}"

    def named(self, channel: int, special: str) -> list[str]:
        """The application refs named ``P-{channel:X4}-{special}``, in order."""
        return self.by_name.get(self.name(channel, special), [])

    def module_exists(self, channel: int) -> list[str]:
        """The ``ModuleExists`` refs of a channel, in order."""
        pattern = re.compile(rf"P-{channel:04X}[\w\s+-_#@%\.]*-ModuleExists\d*")
        return [r for r in self.order if pattern.search(self.refs[r].name)]

    def slot_of(self, ref_id: str) -> tuple[Channel, int] | None:
        """The channel and the index of the module instance a ref belongs to."""
        match = _INSTANCE.match(ref_id)
        return None if match is None else self.slots.get(match[1])

    def ref_of(self, ref_id: str) -> Ref:
        """The ref of the application or of the module definition behind a ref."""
        found = self.slot_of(ref_id)
        if found is None:
            return self.refs[ref_id]
        return self.definition_ref(found[0].slots[found[1]], ref_id)

    def chains_of(self, ref_id: str) -> tuple[Chain, ...]:
        """The chooses a parameter or group object ref of the application or of a module
        instance is under."""
        found = self.slot_of(ref_id)
        if found is None:
            return self.chains.get(ref_id, ())
        return self.instance_chains(found[0].slots[found[1]], ref_id)

    def definition_ref(self, slot: Slot, ref_id: str) -> Ref:
        """The ref of the module definition behind a ref of a module instance."""
        prefix = f"{slot.instance}_"
        if ref_id.startswith(prefix):
            return self.refs[f"{slot.definition}_{ref_id[len(prefix) :]}"]
        return self.refs[ref_id]

    def instance_refs(self, slot: Slot) -> list[str]:
        """The refs of a module instance, in the order of its definition."""
        return [slot.qualify(r) for r in self.definitions[slot.definition].refs]

    def suffixed(self, slot: Slot, suffix: str) -> list[str]:
        """The writable refs of a module instance whose parameter name ends with ``suffix``, in
        the order of its definition."""
        key = (slot.definition, suffix)
        found = self._suffixed.get(key)
        if found is None:
            found = self._suffixed[key] = [
                r
                for r in self.definitions[slot.definition].refs
                if self.refs[r].parameter_name.endswith(suffix)
                and self.refs[r].writable
            ]
        return [slot.qualify(r) for r in found]

    def instance_chains(self, slot: Slot, ref_id: str) -> tuple[Chain, ...]:
        """The chooses a ref of a module instance is under, the module's own ones included."""
        definition = self.definitions[slot.definition]
        prefix = f"{slot.instance}_"
        local = (
            f"{slot.definition}_{ref_id[len(prefix) :]}"
            if ref_id.startswith(prefix)
            else ref_id
        )
        return tuple(
            (*slot.chain, *((slot.qualify(g), t) for g, t in chain))
            for chain in definition.chains.get(local, ())
        )


def _parameters(nodes: Iterable[object]) -> Iterator[ParameterBase]:
    """The parameters of a static section, those of its unions included."""
    for p in nodes:
        if isinstance(
            p,
            (ApplicationProgramStaticParametersUnion, ModuleDefStaticParametersUnion),
        ):
            yield from p.parameter
        elif isinstance(p, ParameterBase):
            yield p


def _static_parameters(program: ApplicationProgram) -> Sequence[object]:
    parameters = program.static.parameters
    return parameters.choice if parameters is not None else ()


def _enumeration(
    program: ApplicationProgram, name: str
) -> Sequence[ParameterTypeTypeRestrictionEnumeration]:
    """The enumeration of the parameter type ``name``."""
    types = program.static.parameter_types
    for kind in types.parameter_type if types is not None else ():
        if kind.name == name and isinstance(kind.choice, ParameterTypeTypeRestriction):
            return kind.choice.enumeration
    return ()


class Texts:
    """The texts of an application program in the language it was read in: those of its
    channels, of its control types (by function code) and of its parameters. Each is read on
    first use."""

    def __init__(self, program: ApplicationProgram) -> None:
        self._program = program

    @cached_property
    def channels(self) -> dict[int, str]:
        found: dict[int, str] = {}

        def walk(nodes: Sequence[object]) -> None:
            for node in nodes:
                if isinstance(node, ApplicationProgramChannel):
                    found.setdefault(int(node.number), node.text or "")
                elif isinstance(node, ChannelChoose):
                    for when in node.when:
                        walk(when.choice)

        dynamic = self._program.dynamic
        walk(dynamic.choice if dynamic is not None else ())
        return found

    @cached_property
    def controls(self) -> dict[int, str]:
        """The names of the control types, by function code."""
        program = self._program
        names = {
            e.value: e.text or ""
            for e in _enumeration(program, _CONTROL_NAMES)
            or _enumeration(program, _CONTROL_SIZES)
        }
        labels = profile_of(program.id).labels
        return {fc: names.get(labels.get(fc, fc), "") for fc in names}

    @cached_property
    def _parameters(self) -> dict[str, str]:
        program = self._program
        sections = [
            _static_parameters(program),
            *(
                md.static.parameters.choice
                for md in (
                    program.module_defs.module_def if program.module_defs else ()
                )
                if md.static.parameters
            ),
        ]
        return {p.id: p.text for nodes in sections for p in _parameters(nodes)}

    def parameter(self, ref: Ref) -> str:
        """The text of the parameter behind ``ref``, else its name."""
        return self._parameters.get(ref.parameter_id) or ref.parameter_name


_KINDS: tuple[tuple[type, str], ...] = (
    (ParameterTypeTypeRestriction, "restriction"),
    (ParameterTypeTypeNumber, "number"),
    (ParameterTypeTypeFloat, "float"),
    (ParameterTypeTypeTime, "time"),
    (ParameterTypeTypeText, "text"),
)


def _kind(choice: object) -> str:
    return next((name for cls, name in _KINDS if isinstance(choice, cls)), "")


_LAYOUTS: dict[str, Layout] = {}


def layout(program: ApplicationProgram) -> Layout:
    """The layout of ``program``, derived on first use and kept per application id."""
    found = _LAYOUTS.get(program.id)
    if found is None:
        found = _LAYOUTS[program.id] = Layout(program)
    return found
