"""Evaluate the bounded image recipes against explicit compiler data."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field, replace

from .blob import MAX_PROJECT_SIZE, RcpError
from .compile_model import Device, Object, Parameter
from .parameters import apply_parameter
from .pdb.evaluation import Values
from .pdb.model import Case, Effect, Expression, Method, Value
from .tables import Address, Association
from .tables import Object as TableObject

type Runtime = (
    bool
    | int
    | float
    | str
    | bytes
    | Parameter
    | Object
    | Context
    | dict[str, Runtime]
    | list[Runtime]
    | tuple[Runtime, ...]
    | None
)


class _Pending(Exception):
    pass


def integer(value: Runtime) -> int:
    if not isinstance(value, int):
        raise RcpError("Recipe requires an integer")
    return int(value)


def _sequence(value: Runtime) -> list[Runtime] | tuple[Runtime, ...]:
    if not isinstance(value, list | tuple):
        raise RcpError("Recipe requires an array")
    return value


def _mapping(value: Runtime) -> dict[str, Runtime]:
    if not isinstance(value, dict):
        raise RcpError("Recipe requires a field map")
    return value


def _truth(value: Runtime) -> bool:
    return value != 0 if isinstance(value, int) else value is not None


@dataclass
class Context:
    parameters: bytearray = field(default_factory=bytearray)
    addresses: list[Address] = field(default_factory=list[Address])
    associations: list[Association] = field(default_factory=list[Association])
    objects: list[TableObject] = field(default_factory=list[TableObject])
    functions: list[Runtime] = field(default_factory=list[Runtime])
    properties: dict[tuple[int, int], bytes] = field(
        default_factory=dict[tuple[int, int], bytes]
    )
    additional: dict[str, Runtime] | None = None
    short: bool = False
    # Single-byte code page of text parameters; None stores them as UTF-8.
    encoding: str | None = None
    parameter_map: list[tuple[int, Parameter]] = field(
        default_factory=list[tuple[int, Parameter]]
    )

    def allocate(self, count: int) -> int:
        start = len(self.parameters)
        if not 0 <= count <= MAX_PROJECT_SIZE - start:
            raise RcpError("Recipe parameter allocation exceeds capacity")
        self.parameters.extend(bytes(count))
        return start

    def allocate_objects(self, count: int) -> int:
        start = len(self.objects)
        if not 0 <= count <= 65535 - start:
            raise RcpError("Recipe object allocation exceeds capacity")
        self.objects.extend(TableObject(0, 0) for _ in range(count))
        return start

    def create_objects(self, items: Runtime, *, rcp_flags: bool) -> int:
        start = len(self.objects)
        for item in _sequence(items):
            if not isinstance(item, Object) or item.position < 0:
                raise RcpError("Invalid recipe communication object")
            index = start + item.position
            if index >= len(self.objects):
                self.allocate_objects(index + 1 - len(self.objects))
            flags = 3
            if item.links:
                flags |= 4 | (16 if item.receive else 0) | (64 if item.send else 0)
            connections: list[int] = []
            for i, link in enumerate(item.links):
                connection = next(
                    (n for n, a in enumerate(self.addresses) if a.key == link.key),
                    len(self.addresses),
                )
                if connection == len(self.addresses):
                    self.addresses.append(link)
                if item.senders and item.senders[i]:
                    connections.insert(0, connection)
                else:
                    connections.append(connection)
                if self.addresses[connection].speaker:
                    flags |= 72
            self.associations.extend(
                Association(c, index, i == 0) for i, c in enumerate(connections)
            )
            if rcp_flags:
                if not item.communication:
                    flags &= ~4
                flags |= (
                    (8 if item.read else 0)
                    | (128 if item.update else 0)
                    | (32 if item.request else 0)
                )
            self.objects[index] = TableObject(flags, item.size)
        return start


class _Evaluation:
    def __init__(
        self, context: Context, data: dict[str, Runtime], channel: int, values: Values
    ) -> None:
        self.context = context
        self.data = data
        self.channel = channel
        self.values = values
        self.results: dict[int, Runtime] = {}
        self.initial_additional = copy.deepcopy(context.additional)

    def value(self, value: Value, *, guard: bool = False, depth: int = 0) -> Runtime:
        if depth > 128:
            raise RcpError("Recipe expression depth exceeded")
        if isinstance(value, tuple):
            return tuple(self.value(v, guard=guard, depth=depth + 1) for v in value)
        if not isinstance(value, Expression):
            return value
        op, raw = value.operation, value.arguments
        if op == "parameter":
            resolved = self.values.evaluate(value)
            if not isinstance(resolved, int):
                raise RcpError("Invalid recipe condition parameter")
            return resolved
        args = tuple(self.value(v, guard=guard, depth=depth + 1) for v in raw)
        match op:
            case "argument" | "argument-address":
                index = integer(args[0])
                arguments: tuple[Runtime, ...] = (
                    None,
                    self.context,
                    self.data,
                    self.channel,
                    None,
                )
                if not 0 <= index < len(arguments):
                    raise RcpError("Invalid recipe argument")
                return arguments[index]
            case "result":
                index = integer(args[0])
                if index not in self.results:
                    if guard:
                        raise _Pending
                    raise RcpError("Recipe references an unavailable result")
                return self.results[index]
            case "field" | "field-address":
                name, owner = args
                if not isinstance(name, str):
                    raise RcpError("Invalid recipe field")
                if isinstance(owner, Context):
                    if name == "BJE.pp.ProductData.CreateImageContext::FunctionTable":
                        return owner.functions
                    if name == "BJE.pp.ProductData.CreateImageContext::AdditionalData":
                        return self.initial_additional if guard else owner.additional
                    raise RcpError(f"Unsupported recipe field {name}")
                if (
                    isinstance(owner, Parameter)
                    and name
                    == "BJE.pp.ProductData.CreateImageData+ParameterData::Value"
                ):
                    return owner.value
                key = name.rsplit("::", 1)[-1]
                mapping = _mapping(owner)
                if key not in mapping:
                    raise RcpError(f"Missing recipe field {key}")
                return mapping[key]
            case "element" | "element-address":
                sequence, index = _sequence(args[0]), integer(args[1])
                if not 0 <= index < len(sequence):
                    raise RcpError("Recipe array index is outside its input")
                return sequence[index]
            case "box" | "unbox.any" | "castclass":
                return args[1]
            case "isinst":
                if args[0] != "System.Collections.Hashtable":
                    raise RcpError("Unsupported recipe type test")
                return args[1] if isinstance(args[1], dict) else None
            case "truth":
                return _truth(args[0])
            case "not":
                return not _truth(args[0])
            case "all":
                return all(_truth(a) for a in args)
            case "conv.u" | "conv.u1" | "conv.u2" | "conv.u4" | "conv.u8":
                bits = {
                    "conv.u": 32,
                    "conv.u1": 8,
                    "conv.u2": 16,
                    "conv.u4": 32,
                    "conv.u8": 64,
                }[op]
                return integer(args[0]) & ((1 << bits) - 1)
            case "add":
                return integer(args[0]) + integer(args[1])
            case "and":
                return integer(args[0]) & integer(args[1])
            case "or":
                return integer(args[0]) | integer(args[1])
            case "shl":
                return (integer(args[0]) << (integer(args[1]) & 63)) & ((1 << 64) - 1)
            case "shr.un":
                return (integer(args[0]) & ((1 << 64) - 1)) >> (integer(args[1]) & 63)
            case "bne.un":
                return args[0] != args[1]
            case "beq" | "ceq":
                return args[0] == args[1]
            case _:
                raise RcpError(f"Unsupported recipe operation {op}")

    def effect(self, effect: Effect) -> Runtime:
        args = tuple(self.value(v) for v in effect.arguments)
        target = effect.target
        if effect.operation == "new" and target == "System.Collections.Hashtable":
            return {}
        if effect.operation == "store":
            owner, value = args
            if isinstance(owner, Context):
                if target == "BJE.pp.ProductData.CreateImageContext::AdditionalData":
                    owner.additional = _mapping(value)
                elif (
                    target
                    == "BJE.pp.ProductData.CreateImageContext::UseShortAssociationTableFormat"
                ):
                    owner.short = _truth(value)
                else:
                    raise RcpError(f"Unsupported recipe store {target}")
            elif (
                target
                == "BJE.pp.ProductData.CreateImageContext+FunctionTabEntry::ObjectIndexParameterOffset"
            ):
                _mapping(owner)["ObjectIndexParameterOffset"] = integer(value)
            else:
                raise RcpError(f"Unsupported recipe store {target}")
            return None
        if effect.operation != "call":
            raise RcpError(f"Unsupported recipe effect {effect.operation}: {target}")
        owner, *parameters = args
        if target.startswith("System.Collections.Hashtable::"):
            mapping = _mapping(owner)
            key = parameters[0]
            if not isinstance(key, str):
                raise RcpError("Recipe table key must be text")
            if target.endswith("::Contains"):
                return key in mapping
            if target.endswith("::Add"):
                if key in mapping:
                    raise RcpError("Duplicate recipe table key")
                mapping[key] = parameters[1]
                return None
        prefix = "BJE.pp.ProductData.CreateImageContext::"
        if not target.startswith(prefix):
            raise RcpError(f"Unsupported recipe call {target}")
        method = target.removeprefix(prefix)
        context = self.context
        if owner is not context and method != "GetTotalParameterSize":
            raise RcpError("Invalid recipe context")
        match method:
            case "GetTotalParameterSize":
                sizes: list[int] = [0]
                for item in _sequence(parameters[0]):
                    if not isinstance(item, Parameter):
                        raise RcpError("Invalid recipe parameter")
                    if item.spec.kind in (8, 9, 10, 11, 18, 20, 21, 22, 24, 26):
                        sizes.append(item.spec.offset + item.spec.size)
                return max(sizes)
            case "CreateStdParameters":
                size = integer(parameters[0])
                start = context.allocate(size)
                for item in _sequence(parameters[1]):
                    if not isinstance(item, Parameter):
                        raise RcpError("Invalid recipe parameter")
                    if item.spec.offset + item.spec.size > size:
                        raise RcpError(
                            f"Parameter exceeds recipe allocation: {item.key}"
                        )
                    apply_parameter(
                        context.parameters,
                        item.spec,
                        item.value,
                        base=start,
                        utf8=context.encoding is None,
                        encoding=context.encoding,
                    )
                    context.parameter_map.append((start, item))
                return start
            case "CreateRcpCommunicationObjects" | "CreateStdCommunicationObjects":
                return context.create_objects(
                    parameters[0], rcp_flags=method.startswith("CreateRcp")
                )
            case "AllocCommObjTabEntries":
                return context.allocate_objects(integer(parameters[0]))
            case "AllocParameters":
                return context.allocate(integer(parameters[0]))
            case "CreateStdFunctionTabEntry":
                start = len(context.functions)
                context.functions.append(
                    {
                        "ParamOffset": integer(parameters[0]),
                        "FunctionCode": integer(parameters[1]),
                        "ObjectIndexParameterOffset": -1,
                    }
                )
                return start
            case "ApplyWordParameter" | "ApplyByteParameter":
                offset, number = integer(parameters[0]), integer(parameters[1])
                width = 2 if method == "ApplyWordParameter" else 1
                if not 0 <= offset <= len(context.parameters) - width:
                    raise RcpError("Recipe write is outside its parameter allocation")
                endian = "big" if width == 1 or _truth(parameters[-1]) else "little"
                mask = (1 << (8 * width)) - 1
                if len(parameters) == (4 if width == 2 else 3):
                    mask = integer(parameters[2]) & mask
                previous = int.from_bytes(
                    context.parameters[offset : offset + width], endian
                )
                number = (previous & ~mask) | (number & mask)
                context.parameters[offset : offset + width] = number.to_bytes(
                    width, endian
                )
                return None
            case "SetPropertyValue":
                obj, pid, value = (
                    integer(parameters[0]),
                    integer(parameters[1]),
                    parameters[2],
                )
                if isinstance(value, int):
                    value = (value,)
                data = bytes(integer(v) for v in _sequence(value))
                context.properties[obj, pid] = data
                return None
            case _:
                raise RcpError(f"Unsupported recipe call {method}")

    def run(self, case: Case) -> bool:
        def possible(*, complete: bool = False) -> bool:
            for guard in case.guards:
                try:
                    if not _truth(self.value(guard, guard=True)):
                        return False
                except _Pending:
                    if complete:
                        raise RcpError(
                            "Recipe guard has an unavailable result"
                        ) from None
            return True

        if not possible():
            return False
        for effect in case.effects:
            self.results[effect.offset] = self.effect(effect)
            if not possible():
                return False
        return possible(complete=True)


def apply_recipe(
    context: Context,
    method: Method,
    data: dict[str, Runtime],
    channel: int,
    values: Values,
) -> Context:
    """Apply one fully extracted return path, with no mutation from rejected paths."""
    if not method.understood:
        raise RcpError(f"Incomplete image recipe {method.name}: {method.diagnostics}")
    if len(method.cases) == 1 and not method.cases[0].guards:
        _Evaluation(context, data, channel, values).run(method.cases[0])
        return context
    matches: list[Context] = []
    for case in method.cases:
        candidate = copy.deepcopy(context)
        evaluation = _Evaluation(candidate, data, channel, values)
        if evaluation.run(case):
            matches.append(candidate)
    if len(matches) != 1:
        raise RcpError(
            f"Expected one image recipe path, got {len(matches)}: {method.name}"
        )
    return matches[0]


def compile_device(device: Device, *, encoding: str | None = None) -> Context:
    """Compile one logical device before panel-wide index relocation; ``encoding`` is the
    single-byte code page of its texts, None for UTF-8."""
    channels: list[Runtime] = []
    for channel in device.channels:
        fields: dict[str, Runtime] = {
            "ChannelNumber": channel.number,
            "ParameterData": tuple(channel.parameters),
            "CommunicationObjectData": tuple(channel.objects),
        }
        channels.append(fields)
    data: dict[str, Runtime] = {
        "GlobalParameters": tuple(device.parameters),
        "Channels": channels,
    }
    context = Context(encoding=encoding)
    address_indices: dict[tuple[int, bool], int] = {}
    for channel in device.channels:
        for obj in channel.objects:
            for address in obj.links:
                if address.key not in address_indices:
                    address_indices[address.key] = len(context.addresses)
                    context.addresses.append(address)
                elif address.speaker:
                    index = address_indices[address.key]
                    context.addresses[index] = replace(
                        context.addresses[index], speaker=True
                    )
    before = device.definition.methods.get("PreCompileImage")
    if before is not None:
        context = apply_recipe(context, before, data, 0, device.values)
    for index, channel in enumerate(device.channels):
        method = channel.definition.methods.get("CompileImage")
        if method is None:
            raise RcpError(f"Missing image recipe: {channel.definition.type_name}")
        context = apply_recipe(context, method, data, index, channel.values)
    after = device.definition.methods.get("PostCompileImage")
    if after is not None:
        context = apply_recipe(context, after, data, 0, device.values)
    return context
