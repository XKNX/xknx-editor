"""Declarative product definitions and the provenance of their extracted values."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from xknxeditor.vendor.rcp.blob import RcpError


class PdbError(RcpError):
    """Invalid or unsupported product database input."""


# ProductData/PDBEnums versions the product databases are built against: 4.0.337.0 for the first
# panel generation, 4.5.470.0 for -101 and -102.
CONTRACTS = frozenset(("4.0.337.0", "4.5.470.0"))


type Scalar = bool | int | float | str | bytes | None
type Value = Scalar | Expression | tuple[Value, ...]
type DefinitionKind = Literal[
    "product", "channel", "application", "parameter", "object", "variable", "other"
]


@dataclass(frozen=True, slots=True)
class Expression:
    """An unevaluated operation, resource key, parameter read or runtime reference."""

    operation: str
    arguments: tuple[Value, ...] = ()
    _depth: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        pending: list[tuple[Value, int]] = [(self.arguments, 1)]
        depth = 1
        cells = 0
        while pending:
            value, level = pending.pop()
            cells += 1
            if isinstance(value, Expression):
                depth = max(depth, level + value._depth)
            elif isinstance(value, tuple):
                pending.extend((item, level + 1) for item in value)
            depth = max(depth, level)
            if depth > 128 or cells > 65536:
                raise PdbError("Expression size limit exceeded")
        object.__setattr__(self, "_depth", depth)

    def __deepcopy__(self, memo: dict[int, object]) -> Expression:
        return self


@dataclass(frozen=True, slots=True)
class Diagnostic:
    type_name: str
    method: str
    offset: int
    construct: str


@dataclass(frozen=True, slots=True)
class Instruction:
    offset: int
    opcode: str
    operand: int | float | tuple[int, ...] | None = None


@dataclass(frozen=True, slots=True)
class Effect:
    offset: int
    operation: str
    target: str
    arguments: tuple[Value, ...]


@dataclass(frozen=True, slots=True)
class Case:
    """One return path; all guards must hold, effects retain their original order."""

    guards: tuple[Value, ...]
    value: Value
    effects: tuple[Effect, ...] = ()


@dataclass(frozen=True, slots=True)
class Method:
    name: str
    token: int
    instructions: tuple[Instruction, ...]
    cases: tuple[Case, ...]
    diagnostics: tuple[Diagnostic, ...]
    parameter_types: tuple[str, ...] = ()
    return_type: str | None = None
    instance: bool | None = None

    @property
    def understood(self) -> bool:
        return not self.diagnostics


@dataclass(frozen=True, slots=True)
class Recipe:
    """Ordered symbolic calls and writes, with convenient constant projections.

    Projections alone are not a compiler: guards, arguments and write order in
    ``method.cases`` remain authoritative. A partial recipe must not be compiled.
    """

    method: Method
    parameter_byte_counts: tuple[int, ...]
    function_codes: tuple[int, ...]
    object_index_offsets: tuple[int, ...]


@dataclass(slots=True)
class Definition:
    """A type's initialized fields, nested definitions and conditional overrides.

    Field names follow the public product model (Addr, Size, Mask, Init, Type,
    Variable, StringValue, FloatValue, Applications, AppType, Num, Visible, ...).
    Texts use Expression("resource", (key,)); null and absent fields are distinct.
    Parameter value lists and bounds live on the referenced variable definition.
    Only a fully understood Create method supplies ``fields``.
    """

    type_name: str
    base_type: str
    kind: DefinitionKind
    parent: str | None
    children: tuple[str, ...] = ()
    fields: dict[str, Value] = field(default_factory=dict[str, Value])
    attributes: dict[str, Value] = field(default_factory=dict[str, Value])
    methods: dict[str, Method] = field(default_factory=dict[str, Method])
    recipes: tuple[Recipe, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()

    @property
    def complete(self) -> bool:
        """Coverage of this type; child and variable dependencies are separate."""
        return not self.diagnostics and all(
            method.understood for method in self.methods.values()
        )


@dataclass(slots=True)
class Database:
    assembly_name: str
    assembly_version: str
    sha256: str
    definitions: dict[str, Definition]
    texts: dict[str, dict[str, str]]
    methods: tuple[Method, ...]
    diagnostics: tuple[Diagnostic, ...]
    source_hashes: dict[str, str] = field(default_factory=dict[str, str])
    extractor_version: int = 2
    assembly_references: dict[str, str] = field(default_factory=dict[str, str])

    def of_kind(self, kind: DefinitionKind) -> tuple[Definition, ...]:
        return tuple(d for d in self.definitions.values() if d.kind == kind)

    @property
    def products(self) -> tuple[Definition, ...]:
        return self.of_kind("product")

    @property
    def applications(self) -> tuple[Definition, ...]:
        return self.of_kind("application")

    def descendants(
        self, type_name: str, kind: DefinitionKind
    ) -> tuple[Definition, ...]:
        prefix = type_name + "+"
        return tuple(
            d
            for name, d in self.definitions.items()
            if name.startswith(prefix) and d.kind == kind
        )

    def variable_for(self, parameter: Definition) -> Definition | None:
        """Resolve a variable from the innermost enclosing type to the namespace."""
        name = parameter.fields.get("Variable")
        if not isinstance(name, str):
            return None
        parent = parameter.parent
        while parent is not None:
            candidate = self.definitions.get(parent + "+" + name)
            if candidate is not None and candidate.kind == "variable":
                return candidate
            parent = self.definitions[parent].parent
        namespace = parameter.type_name.rsplit(".", 1)[0]
        candidate = self.definitions.get(namespace + "." + name)
        return (
            candidate
            if candidate is not None and candidate.kind == "variable"
            else None
        )
