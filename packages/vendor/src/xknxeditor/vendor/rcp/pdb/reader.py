"""Extract definitions, compile recipes and localized text from product assemblies."""

from __future__ import annotations

import contextlib
from dataclasses import replace
from pathlib import Path

from .il import IlError, decode_il
from .interpreter import Interpreter, instance_fields
from .metadata import Assembly, Attribute, MethodInfo, read_file
from .model import (
    CONTRACTS,
    Database,
    Definition,
    DefinitionKind,
    Diagnostic,
    Expression,
    Instruction,
    Method,
    PdbError,
    Recipe,
    Value,
)
from .resources import Reader, read_resources, serialized_string

_KINDS: dict[str, DefinitionKind] = {
    "Product": "product",
    "Channel": "channel",
    "Application": "application",
    "Parameter": "parameter",
    "Timer": "parameter",
    "ProdObject": "object",
    "Variable_Enum": "variable",
    "Variable_UnSigned": "variable",
    "Variable_Signed": "variable",
    "Variable_Float": "variable",
    "Variable_String": "variable",
    "Variable_Timer": "variable",
    "Variable_Bitmap": "variable",
}


def _attribute(attribute: Attribute) -> dict[str, Value]:
    reader = Reader(attribute.data)
    if reader.u16() != 1:
        raise PdbError("Invalid custom attribute header")
    owner = attribute.constructor.owner
    expected = "BJE.pp.ProductData."
    if not owner.startswith(expected) or owner[len(expected) :] not in {
        "ProductAttribute",
        "ChannelAttribute",
        "ApplicationAttribute",
        "ParameterAttribute",
        "ObjectAttribute",
        "VariableAttribute",
    }:
        raise PdbError("attribute " + owner)
    values: list[Value] = []
    for kind in attribute.constructor.signature.parameters:
        if kind != "string":
            raise PdbError("Unsupported attribute argument type " + kind)
        values.append(serialized_string(reader))
    result: dict[str, Value] = {"AttributeType": owner, "Arguments": tuple(values)}
    count = reader.u16()
    if count > 64:
        raise PdbError("Attribute field count limit exceeded")
    for _ in range(count):
        if reader.u8() not in (0x53, 0x54):
            raise PdbError("Unsupported attribute field kind")
        kind = reader.u8()
        name = serialized_string(reader)
        if name is None:
            raise PdbError("Missing attribute field name")
        if kind == 2:
            value: Value = reader.u8()
            if value not in (0, 1):
                raise PdbError("Invalid attribute boolean")
            value = bool(value)
        elif kind == 14:
            value = serialized_string(reader)
        else:
            raise PdbError("Unsupported attribute field type")
        result[name] = value
    if reader.position != len(attribute.data):
        raise PdbError("Trailing attribute data")
    return result


def _recipe(method: Method) -> Recipe:
    sizes: list[int] = []
    codes: list[int] = []
    offsets: list[int] = []
    for case in method.cases:
        for effect in case.effects:
            args = effect.arguments
            if (
                effect.target.endswith(("::CreateStdParameters", "::AllocParameters"))
                and len(args) > 1
                and isinstance(args[1], int)
            ):
                sizes.append(args[1])
            if (
                effect.target.endswith("::CreateStdFunctionTabEntry")
                and len(args) > 2
                and isinstance(args[2], int)
            ):
                codes.append(args[2])
            if (
                effect.target.endswith("::ObjectIndexParameterOffset")
                and len(args) == 2
                and isinstance(args[1], int)
            ):
                offsets.append(args[1])
    return Recipe(
        method,
        tuple(dict.fromkeys(sizes)),
        tuple(dict.fromkeys(codes)),
        tuple(dict.fromkeys(offsets)),
    )


def _constructor_defaults(
    definition: Definition, method: Method
) -> dict[str, Value] | None:
    if not method.understood or len(method.cases) != 1 or method.cases[0].guards:
        return None
    short = definition.base_type.rsplit(".", 1)[-1]
    values: dict[str, Value] = {}
    base_calls = [
        effect
        for effect in method.cases[0].effects
        if effect.operation == "base-constructor"
    ]
    if (
        len(base_calls) != 1
        or base_calls[0].target != definition.base_type + "::.ctor"
        or base_calls[0].arguments
    ):
        return None
    if short == "ProdObject":
        values.update(Communication=True, Read=True, Receive=True, StateRequest=False)
    if short in ("Parameter", "Timer"):
        values.update(StringValue=None, FloatValue=0.0, SubType=0)
    if short == "Channel":
        values["AppType"] = 0
    for effect in method.cases[0].effects:
        if effect.operation == "set" and len(effect.arguments) == 2:
            if effect.arguments[0] != Expression("argument", (0,)):
                return None
            values[effect.target] = effect.arguments[1]
        elif effect.operation == "reference" and len(effect.arguments) == 3:
            if effect.arguments[0] != Expression(
                "references", (Expression("argument", (0,)),)
            ):
                return None
            previous = values.get("Referenced", ())
            if not isinstance(previous, tuple):
                return None
            values["Referenced"] = (
                *previous,
                (effect.arguments[1], effect.arguments[2]),
            )
        elif effect.operation != "base-constructor":
            return None
    return values


_PROLOGUE = (
    ("ldarg.0", ""),
    ("ldfld", ""),
    ("brfalse", ""),
    ("ldarg.0", ""),
    ("ldfld", ""),
    ("ret", ""),
    ("ldarg.0", ""),
    ("newobj", "System.Collections.ArrayList::.ctor"),
    ("stfld", ""),
    ("ldc.i4.m1", ""),
    ("stloc.0", ""),
    ("call", "System.Reflection.Assembly::GetExecutingAssembly"),
    ("stloc.1", ""),
)
# One symbol: add the image, then map its list position (++n) to the stored index.
_ENTRY = (
    ("ldarg.0", ""),
    ("ldfld", ""),
    ("ldloc.1", ""),
    ("ldstr", ""),
    ("callvirt", "System.Reflection.Assembly::GetManifestResourceStream"),
    ("newobj", "System.Drawing.Bitmap::.ctor"),
    ("callvirt", "System.Collections.ArrayList::Add"),
    ("pop", ""),
    ("ldarg.0", ""),
    ("call", "BJE.pp.ProductData.Variable_Bitmap::get_IndexMap"),
    ("ldloc.0", ""),
    ("ldc.i4", ""),
    ("add", ""),
    ("dup", ""),
    ("stloc.0", ""),
    ("box", ""),
    ("ldc.i4", ""),
    ("box", ""),
    ("callvirt", "System.Collections.Hashtable::Add"),
)
_EPILOGUE = (("ldarg.0", ""), ("ldfld", ""), ("ret", ""))


def _image_list(assembly: Assembly, info: MethodInfo) -> tuple[tuple[int, str], ...]:
    """The built-in symbols an image list getter adds, as (stored index, resource name) in
    list order."""
    try:
        code = decode_il(assembly.body(info).code)
    except IlError as exc:
        raise PdbError(str(exc)) from exc

    def operand(ins: Instruction) -> int:
        if type(ins.operand) is not int:
            raise PdbError("Unsupported image list getter")
        return ins.operand

    def value(ins: Instruction) -> int:
        suffix = ins.opcode.removeprefix("ldc.i4.")
        return int(suffix) if suffix.isdigit() else operand(ins)

    def shape(ins: Instruction) -> tuple[str, str]:
        opcode = ins.opcode.removesuffix(".s")
        if opcode.startswith("ldc.i4.") and opcode[7:].isdigit():
            opcode = "ldc.i4"
        member = (
            assembly.member(operand(ins)).full_name
            if opcode in ("call", "callvirt", "newobj")
            else ""
        )
        return opcode, member

    def matches(start: int, expected: tuple[tuple[str, str], ...]) -> bool:
        return tuple(shape(i) for i in code[start : start + len(expected)]) == expected

    if not matches(0, _PROLOGUE):
        raise PdbError("Unsupported image list getter")
    result: list[tuple[int, str]] = []
    position = len(_PROLOGUE)
    while matches(position, _ENTRY) and value(code[position + 11]) == 1:
        name = assembly.string(operand(code[position + 3]))
        result.append((value(code[position + 16]), name))
        position += len(_ENTRY)
    if (
        not result
        or position + len(_EPILOGUE) != len(code)
        or not matches(position, _EPILOGUE)
    ):
        raise PdbError("Unsupported image list getter")
    return tuple(result)


def extract_database(data: bytes, *, satellites: tuple[bytes, ...] = ()) -> Database:
    """Read caller-supplied bytes. No files are written and no managed code is loaded.

    Unknown constructs remain in ``diagnostics`` and the corresponding method.
    Callers must check method coverage before using a definition for editing or
    compilation. All nested types are retained, including conditional alternatives.
    Satellite assembly name, version and culture must match the main assembly.
    """
    if len(satellites) > 32 or len(data) + sum(len(s) for s in satellites) > 128 << 20:
        raise PdbError("Product database bundle size limit exceeded")
    assembly = Assembly(data)
    try:
        return _extract(assembly, satellites)
    finally:
        assembly.close()


def _extract(assembly: Assembly, satellites: tuple[bytes, ...]) -> Database:
    for contract in ("ProductData", "PDBEnums"):
        if assembly.dependencies.get(contract) not in CONTRACTS:
            raise PdbError(
                f"Unsupported {contract} contract version: {assembly.dependencies.get(contract)!r}"
            )
    definitions: dict[str, Definition] = {}
    children: dict[str, list[str]] = {}
    for info in assembly.types.values():
        short = info.base.rsplit(".", 1)[-1]
        kind = (
            _KINDS.get(short, "other")
            if info.base.startswith("BJE.pp.ProductData.")
            else "other"
        )
        definitions[info.name] = Definition(info.name, info.base, kind, info.parent)
        if info.parent is not None:
            children.setdefault(info.parent, []).append(info.name)
    for name, nested in children.items():
        definitions[name].children = tuple(nested)
    diagnostics: list[Diagnostic] = []
    for attribute in assembly.attributes:
        try:
            definitions[attribute.owner].attributes.update(_attribute(attribute))
        except PdbError as exc:
            diagnostic = Diagnostic(attribute.owner, "<attribute>", 0, str(exc))
            diagnostics.append(diagnostic)
            definitions[attribute.owner].diagnostics += (diagnostic,)
    interpreter = Interpreter(assembly)
    for info in assembly.methods.values():
        definition = definitions[info.member.owner]
        if definition.kind == "variable" and info.member.name == "get_ImageList":
            # Another getter shape leaves the factory unresolved, which reports it.
            with contextlib.suppress(PdbError):
                interpreter.image_lists[definition.type_name] = _image_list(
                    assembly, info
                )
    methods: dict[int, Method] = {}
    method_bytes = 0
    ordered = sorted(
        assembly.methods.values(),
        key=lambda m: (
            0
            if m.member.name == ".cctor"
            else 1
            if m.member.name == ".ctor"
            else 2
            if definitions[m.member.owner].kind == "other"
            else 3
        ),
    )
    for info in ordered:
        if method_bytes > 32 << 20:
            raise PdbError("Total method body size limit exceeded")
        try:
            body = assembly.body(info)
            method_bytes += len(body.code)
            if method_bytes > 32 << 20:
                raise PdbError("Total method body size limit exceeded")
            method = interpreter.interpret(
                info, body.code, has_sections=body.has_sections, regions=body.regions
            )
        except PdbError as exc:
            method = Method(
                info.member.name,
                info.token,
                (),
                (),
                (Diagnostic(info.member.owner, info.member.name, 0, str(exc)),),
            )
        definition = definitions[info.member.owner]
        name = info.member.name
        if (
            definition.kind == "other"
            and method.understood
            and len(method.cases) == 1
            and not method.cases[0].guards
            and name not in (".ctor", ".cctor")
            and all(e.operation == "register-global" for e in method.cases[0].effects)
        ):
            interpreter.helpers[info.member] = method.cases[0]
        if (
            method.understood
            and name == ".cctor"
            and len(method.cases) == 1
            and not method.cases[0].guards
        ):
            for effect in method.cases[0].effects:
                if effect.operation == "store" and effect.arguments[0] is None:
                    interpreter.static_fields[effect.target] = effect.arguments[1]
        if name == ".ctor" and not info.member.signature.parameters:
            values = _constructor_defaults(definition, method)
            if values is not None:
                interpreter.constructors[definition.type_name] = values
            elif method.understood:
                method = replace(
                    method,
                    diagnostics=(
                        Diagnostic(
                            definition.type_name,
                            name,
                            0,
                            "unsupported constructor effects",
                        ),
                    ),
                )
        if name == "Create" and method.understood:
            alternatives = [instance_fields(case.value) for case in method.cases]
            if not alternatives or any(
                values is None or "ItemID" not in values for values in alternatives
            ):
                method = replace(
                    method,
                    diagnostics=(
                        Diagnostic(
                            definition.type_name,
                            name,
                            0,
                            "uninitialized or non-instance factory result",
                        ),
                    ),
                )
            elif len(method.cases) == 1 and not method.cases[0].guards:
                assert alternatives[0] is not None
                definition.fields.update(alternatives[0])
        if (
            name.startswith("get_")
            and method.understood
            and len(method.cases) == 1
            and not method.cases[0].guards
        ):
            definition.fields[name[4:]] = method.cases[0].value
        methods[info.token] = method
        key = name if name not in definition.methods else f"{name}#{info.token:08x}"
        definition.methods[key] = method
        diagnostics.extend(method.diagnostics)
    for definition in definitions.values():
        definition.recipes = tuple(
            _recipe(m)
            for m in definition.methods.values()
            if m.name in {"PreCompileImage", "CompileImage", "PostCompileImage"}
        )
    texts: dict[str, dict[str, str]] = {}
    hashes = {assembly.name: assembly.sha256}

    def add_texts(source: Assembly) -> None:
        localized: dict[str, str] = {}
        for name, blob in source.resources.items():
            if not name.endswith(".resources"):
                continue
            resources = read_resources(blob)
            if localized.keys() & resources.strings.keys():
                raise PdbError("Duplicate localized resource key")
            localized.update(resources.strings)
            for key, kind in resources.other_types.items():
                diagnostics.append(
                    Diagnostic(
                        name, "<resource>", 0, f"non-text resource {key}: {kind}"
                    )
                )
        texts[source.culture] = localized

    add_texts(assembly)
    if len(satellites) > 32:
        raise PdbError("Satellite assembly count limit exceeded")
    for data in satellites:
        source = Assembly(data)
        try:
            if (
                source.name != assembly.name + ".resources"
                or source.version != assembly.version
                or not source.culture
            ):
                raise PdbError(
                    "Satellite assembly identity does not match product database"
                )
            if source.culture in texts:
                raise PdbError("Duplicate satellite culture")
            add_texts(source)
            hashes[source.name + "/" + source.culture] = source.sha256
        finally:
            source.close()
    return Database(
        assembly.name,
        assembly.version,
        assembly.sha256,
        definitions,
        texts,
        tuple(methods.values()),
        tuple(diagnostics),
        hashes,
        assembly_references=assembly.dependencies,
    )


def read_database(path: str | Path, *, satellites: tuple[Path, ...] = ()) -> Database:
    """Read a user's database and explicitly supplied satellite files.

    When no satellites are supplied, also read the adjacent matching
    ``<assembly>.resources.dll`` if present. Culture subdirectories can be
    passed explicitly; unrelated directories and dependencies are never scanned.
    """
    path = Path(path)
    if not satellites:
        adjacent = path.with_name(path.stem + ".resources.dll")
        if adjacent.is_file():
            satellites = (adjacent,)
    if len(satellites) > 32:
        raise PdbError("Satellite assembly count limit exceeded")
    data = read_file(path)
    payloads: list[bytes] = []
    size = len(data)
    for source in satellites:
        payload = read_file(source)
        size += len(payload)
        if size > 128 << 20:
            raise PdbError("Product database bundle size limit exceeded")
        payloads.append(payload)
    return extract_database(data, satellites=tuple(payloads))
