"""Synthetic factories, conditions, mutable arrays and compiler recipes."""

import struct
from itertools import product

import pytest

from xknxeditor.vendor.rcp.pdb import Expression, PdbError, Value
from xknxeditor.vendor.rcp.pdb.il import ExceptionRegion
from xknxeditor.vendor.rcp.pdb.interpreter import Interpreter, instance_fields
from xknxeditor.vendor.rcp.pdb.metadata import Member, MethodInfo, Signature, TypeInfo
from xknxeditor.vendor.rcp.pdb.model import Case, Effect
from xknxeditor.vendor.rcp.pdb.reader import _recipe


class Metadata:
    def __init__(self) -> None:
        self.types = {
            "Example": TypeInfo(
                0x02000001, "Example", "BJE.pp.ProductData.Parameter", None, ()
            )
        }
        self.members: dict[int, Member] = {}
        self.strings: dict[int, str] = {}

    def member(self, token: int) -> Member:
        if token not in self.members:
            raise PdbError("Unresolved test member")
        return self.members[token]

    def type_name(self, token: int) -> str:
        return "System.Byte" if token == 1 else "System.String"

    def string(self, token: int) -> str:
        return self.strings[token]

    def field_data(self, token: int, size: int) -> bytes:
        assert token == 0x04000001
        assert size == 3
        return b"\x04\x05\x06"

    def call(
        self,
        owner: str,
        name: str,
        parameters: tuple[str, ...] = (),
        result: str = "void",
        *,
        instance: bool = True,
        opcode: int = 0x6F,
    ) -> bytes:
        token = 0x0A000001 + len(self.members)
        self.members[token] = Member(
            owner, name, Signature(instance, parameters, result)
        )
        return bytes([opcode]) + struct.pack("<I", token)

    def text(self, value: str) -> bytes:
        token = 0x70000001 + len(self.strings)
        self.strings[token] = value
        return b"\x72" + struct.pack("<I", token)


def _info(
    name: str = "Create", result: str = "object", parameters: tuple[str, ...] = ()
) -> MethodInfo:
    return MethodInfo(
        0x06000001, Member("Example", name, Signature(False, parameters, result)), 0
    )


def _i4(value: int) -> bytes:
    return b"\x20" + struct.pack("<i", value)


def test_simple_helper_substitution_retains_global_registration() -> None:
    metadata = Metadata()
    machine = Interpreter(metadata)
    call = metadata.call(
        "Helpers", "Identity", ("i8",), "i8", instance=False, opcode=0x28
    )
    member = next(iter(metadata.members.values()))
    argument = Expression("argument", (0,))
    machine.helpers[member] = Case(
        (), argument, (Effect(4, "register-global", "", (argument,)),)
    )
    method = machine.interpret(_info("Example"), _i4(23) + call + b"\x2a")
    assert method.understood
    assert method.cases[0].value == 23
    assert method.cases[0].effects[0].arguments == (23,)


def test_shared_parameter_type_handle_is_data() -> None:
    metadata = Metadata()
    machine = Interpreter(metadata)
    code = metadata.call(
        "BJE.pp.ProductData.SuperGlobalParameterList",
        "get_Instance",
        (),
        "object",
        instance=False,
        opcode=0x28,
    )
    code += b"\xd0" + struct.pack("<I", 2)
    code += metadata.call(
        "System.Type",
        "GetTypeFromHandle",
        ("object",),
        "object",
        instance=False,
        opcode=0x28,
    )
    code += metadata.call(
        "BJE.pp.ProductData.SuperGlobalParameterList", "get_Item", ("object",), "object"
    )
    code += metadata.call(
        "System.Convert", "ToInt64", ("object",), "i8", instance=False, opcode=0x28
    )
    method = machine.interpret(_info("Value", "i8"), code + b"\x2a")
    assert method.understood
    assert method.cases[0].value == Expression(
        "conv.i8",
        (Expression("super-global", (Expression("type", ("System.String",)),)),),
    )


def test_only_a_non_mutating_registration_catch_is_supported() -> None:
    class CatchMetadata(Metadata):
        def type_name(self, token: int) -> str:
            return "System.Exception" if token == 3 else super().type_name(token)

    metadata = CatchMetadata()
    machine = Interpreter(metadata)
    prefix = _i4(42) + b"\x0a"
    body = metadata.call(
        "BJE.pp.ProductData.SuperGlobalParameterList",
        "get_Instance",
        (),
        "object",
        instance=False,
        opcode=0x28,
    )
    body += b"\xd0" + struct.pack("<I", 2)
    body += metadata.call(
        "System.Type",
        "GetTypeFromHandle",
        ("object",),
        "object",
        instance=False,
        opcode=0x28,
    )
    body += b"\x06\x06"
    body += metadata.call(
        "BJE.pp.ProductData.SuperGlobalParameterList", "Add", ("object", "object", "i4")
    )
    start = len(prefix)
    handler = start + len(body) + 2
    code = prefix + body + b"\xde\x03\x26\xde\x00\x06\x2a"
    region = ExceptionRegion(0, start, handler - start, handler, 3, 3)
    method = machine.interpret(
        _info("Example"), code, has_sections=True, regions=(region,)
    )
    assert method.understood
    assert method.cases[0].value == 42
    assert method.cases[0].effects[0].operation == "define-global"
    changed = bytearray(code)
    changed[handler] = 0x0A
    refused = machine.interpret(
        _info("Example"), bytes(changed), has_sections=True, regions=(region,)
    )
    assert not refused.understood
    assert any(
        d.construct == "exception handling sections" for d in refused.diagnostics
    )


@pytest.mark.parametrize("mask,expected", [(0xFF00, 0xFF00), (-1, (1 << 64) - 1)])
def test_parameter_factory_preserves_mask_resource_key_and_string_default(
    mask: int, expected: int
) -> None:
    metadata = Metadata()
    machine = Interpreter(metadata)
    machine.constructors["Example"] = {"FloatValue": 0.0}
    code = metadata.call("Example", ".ctor", opcode=0x73) + b"\x0a\x06"
    for number in (3, 1, 2):
        code += _i4(number)
    code += b"\x21" + struct.pack("<q", mask)
    code += _i4(8) + b"\x21" + struct.pack("<q", 0x1200) + _i4(8)
    code += metadata.call(
        "BJE.RCP.ProductDatabase.ResourceFactory",
        "get_RManager",
        result="object",
        instance=False,
        opcode=0x28,
    )
    code += metadata.text("ExampleLabel") + metadata.call(
        "System.Resources.ResourceManager", "GetString", ("string",), "string"
    )
    code += metadata.text("ExampleRange") + _i4(2) + _i4(0) + _i4(1)
    code += metadata.text("00000000-0000-0000-0000-000000000001") + metadata.call(
        "System.Guid", ".ctor", ("string",), opcode=0x73
    )
    code += metadata.call(
        "BJE.pp.ProductData.Parameter",
        "Initialize",
        (
            "u4",
            "i2",
            "u4",
            "u8",
            "u1",
            "i8",
            "i4",
            "string",
            "string",
            "i4",
            "u4",
            "bool",
            "guid",
        ),
    )
    code += (
        b"\x06"
        + metadata.text("Example default")
        + metadata.call("BJE.pp.ProductData.Parameter", "set_StringValue", ("string",))
        + b"\x06\x2a"
    )
    result = machine.interpret(_info(), code)
    assert result.understood, result.diagnostics
    values = instance_fields(result.cases[0].value)
    assert values is not None
    assert {key: values[key] for key in ("Addr", "Size", "Mask", "Shift", "Init")} == {
        "Addr": 3,
        "Size": 2,
        "Mask": expected,
        "Shift": 8,
        "Init": 0x1200,
    }
    assert values["Text"] == Expression("resource", ("ExampleLabel",))
    assert values["StringValue"] == "Example default"
    assert values["FloatValue"] == 0.0


def test_enum_options_and_unsigned_64_bit_bound() -> None:
    metadata = Metadata()
    machine = Interpreter(metadata)
    machine.constructors["Example"] = {}
    code = metadata.call("Example", ".ctor", opcode=0x73) + b"\x0a"
    code += (
        metadata.call("BJE.pp.PDBEnums.OptionStruct", ".ctor", opcode=0x73)
        + b"\x0b\x07"
    )
    code += b"\x15\x6a\x6e" + metadata.text("Option A")
    code += metadata.call("BJE.pp.PDBEnums.OptionStruct", "set_Item", ("i8", "string"))
    code += b"\x06\x07" + metadata.text("00000000-0000-0000-0000-000000000002")
    code += metadata.call("System.Guid", ".ctor", ("string",), opcode=0x73)
    code += (
        metadata.call(
            "BJE.pp.ProductData.Variable_Enum", "Initialize", ("object", "guid")
        )
        + b"\x06\x2a"
    )
    result = machine.interpret(_info(), code)
    assert result.understood
    fields = instance_fields(result.cases[0].value)
    assert fields is not None
    assert fields["Options"] == (((1 << 64) - 1, "Option A"),)


@pytest.mark.parametrize("scope", ["List", "GlobalList"])
def test_local_and_global_conditions_preserve_both_outcomes(scope: str) -> None:
    metadata = Metadata()
    code = metadata.call(
        "BJE.pp.ProductData.ParameterValueList",
        "get_" + scope,
        result="object",
        instance=False,
        opcode=0x28,
    )
    code += metadata.text("ExampleInput") + metadata.call(
        "BJE.pp.ProductData.ParameterValueList", "get_Item", ("string",), "i8"
    )
    code += _i4(7) + b"\x6a\x33\x02\x17\x2a\x16\x2a"
    result = Interpreter(metadata).interpret(_info("CanCreate", "bool"), code)
    assert result.understood
    assert {case.value for case in result.cases} == {0, 1}
    parameter = Expression(
        "parameter", (Expression("parameter-list", (scope,)), "ExampleInput")
    )
    comparison = Expression("bne.un", (parameter, 7))
    assert next(c for c in result.cases if c.value == 1).guards == (
        Expression("not", (comparison,)),
    )


def test_many_joining_branches_do_not_enumerate_exponential_paths() -> None:
    code = bytearray()
    for _ in range(10):
        code += b"\x02\x2c\x03\x02\x2d\x00"
    code += b"\x17\x2a"
    result = Interpreter(Metadata()).interpret(
        _info("CanCreate", "bool", ("bool",)), bytes(code)
    )
    assert result.understood, result.diagnostics
    assert len(result.cases) == 1
    assert result.cases[0].value == 1


def test_initialized_byte_array_and_static_store() -> None:
    metadata = Metadata()
    code = (
        b"\x19\x8d" + struct.pack("<I", 1) + b"\x25\xd0" + struct.pack("<I", 0x04000001)
    )
    code += metadata.call(
        "System.Runtime.CompilerServices.RuntimeHelpers",
        "InitializeArray",
        ("array", "handle"),
        instance=False,
        opcode=0x28,
    )
    metadata.members[0x04000002] = Member(
        "Example", "Values", Signature(False, (), "bytes")
    )
    code += b"\x80" + struct.pack("<I", 0x04000002) + b"\x2a"
    result = Interpreter(metadata).interpret(_info(".cctor", "void"), code)
    assert result.understood
    assert result.cases[0].effects[0].arguments == (None, (4, 5, 6))


def test_recipe_preserves_calls_offsets_and_constants_in_order() -> None:
    metadata = Metadata()
    context = "BJE.pp.ProductData.CreateImageContext"
    code = (
        b"\x02"
        + _i4(12)
        + metadata.call(context, "AllocParameters", ("u4",), "u4")
        + b"\x0a\x02\x06"
    )
    code += (
        _i4(3)
        + b"\x14"
        + metadata.call(
            context, "CreateStdFunctionTabEntry", ("u4", "u2", "object"), "u4"
        )
        + b"\x26\x02\x06"
    )
    code += _i4(2) + b"\x58" + _i4(9) + _i4(1)
    code += metadata.call(context, "ApplyWordParameter", ("u4", "u2", "bool")) + b"\x2a"
    method = Interpreter(metadata).interpret(
        _info("CompileImage", "void", ("object",)), code
    )
    assert method.understood
    recipe = _recipe(method)
    assert recipe.parameter_byte_counts == (12,)
    assert recipe.function_codes == (3,)
    effects = method.cases[0].effects
    assert [e.target.rsplit("::", 1)[-1] for e in effects] == [
        "AllocParameters",
        "CreateStdFunctionTabEntry",
        "ApplyWordParameter",
    ]
    assert effects[-1].arguments[1] == Expression(
        "add", (Expression("result", (6,)), 2)
    )


def test_unknown_calls_after_first_failure_are_all_reported() -> None:
    metadata = Metadata()
    code = metadata.call("Example.Unknown", "First", instance=False, opcode=0x28)
    code += (
        metadata.call("Example.Unknown", "Second", instance=False, opcode=0x28)
        + b"\x2a"
    )
    result = Interpreter(metadata).interpret(_info("Create", "void"), code)
    assert [(d.offset, d.construct) for d in result.diagnostics] == [
        (0, "call Example.Unknown::First"),
        (5, "call Example.Unknown::Second"),
    ]
    assert result.cases == ()


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        (b"\x26\x2a", "underflow"),
        (b"\x06\x2a", "uninitialized local"),
        (b"\x2b\xfe", "backward branch"),
        (_i4(1 << 30) + b"\x8d\x01\x00\x00\x00\x2a", "Array size limit"),
        (b"\x17\x2a", "Nonempty evaluation stack"),
    ],
)
def test_invalid_patterns_are_not_given_defaults(code: bytes, reason: str) -> None:
    result = Interpreter(Metadata()).interpret(_info("Create", "void"), code)
    assert not result.understood
    assert any(reason in d.construct for d in result.diagnostics)


def test_unknown_constructor_never_creates_empty_default_definition() -> None:
    metadata = Metadata()
    code = metadata.call("Example", ".ctor", opcode=0x73) + b"\x2a"
    result = Interpreter(metadata).interpret(_info(), code)
    assert not result.understood
    assert result.cases == ()


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (b"\x15\x6e", (1 << 32) - 1),
        (b"\x15\x6a\x6e", (1 << 64) - 1),
        (b"\x15\x6d\x6a", -1),
        (b"\x15\xd2\x6a", 255),
        (b"\x15\x67\x6a", -1),
        (b"\x15\x6a\x15\x6e\x5f\x6a", (1 << 32) - 1),
    ],
)
def test_integer_widening_keeps_source_width(code: bytes, expected: int) -> None:
    result = Interpreter(Metadata()).interpret(_info(result="i8"), code + b"\x2a")
    assert result.understood
    assert result.cases[0].value == expected


def test_expression_budget_is_a_diagnostic() -> None:
    code = b"\x02\x2c\x03\x02\x2d\x00" * 30 + b"\x17\x2a"
    result = Interpreter(Metadata()).interpret(
        _info("CanCreate", "bool", ("bool",)), code
    )
    assert not result.understood
    assert any("Expression size limit" in d.construct for d in result.diagnostics)


def test_cyclic_array_is_rejected_without_recursing_indefinitely() -> None:
    code = b"\x17\x8d\x02\x00\x00\x00\x0a\x06\x16\x06\xa2\x06\x2a"
    result = Interpreter(Metadata()).interpret(_info(), code)
    assert not result.understood
    assert any("nesting limit" in d.construct for d in result.diagnostics)


def test_every_unsupported_opcode_is_located() -> None:
    result = Interpreter(Metadata()).interpret(_info(), b"\x01\x00\xdf\x2a")
    assert [(d.offset, d.construct) for d in result.diagnostics] == [
        (0, "opcode break"),
        (2, "opcode stind.i"),
    ]


def test_joined_conditions_keep_short_circuit_truth_table() -> None:
    code = b"\x02\x17\x33\x04\x03\x18\x2e\x04\x04\x19\x33\x02\x17\x2a\x16\x2a"
    result = Interpreter(Metadata()).interpret(
        _info("CanCreate", "bool", ("i4", "i4", "i4")), code
    )
    assert result.understood

    def evaluate(value: Value, arguments: tuple[int, ...]) -> int | bool:
        if not isinstance(value, Expression):
            assert isinstance(value, int)
            return value
        op = value.operation
        if op == "argument":
            index = value.arguments[0]
            assert isinstance(index, int)
            return arguments[index]
        operands = [evaluate(a, arguments) for a in value.arguments]
        if op == "all":
            return all(operands)
        if op == "or":
            return any(operands)
        if op == "not":
            return not operands[0]
        if op == "beq":
            return operands[0] == operands[1]
        if op == "bne.un":
            return operands[0] != operands[1]
        raise AssertionError(op)

    for arguments in product(range(4), repeat=3):
        matched = [
            c.value
            for c in result.cases
            if all(evaluate(g, arguments) for g in c.guards)
        ]
        assert matched == [
            int((arguments[0] == 1 and arguments[1] == 2) or arguments[2] == 3)
        ]


def test_unbox_keeps_the_type_and_value_symbolic() -> None:
    metadata = Metadata()
    machine = Interpreter(metadata)
    code = _i4(42) + b"\xa5" + struct.pack("<I", 1) + b"\x2a"
    result = machine.interpret(_info(result="object"), code)
    assert result.understood
    assert result.cases[0].value == Expression("unbox.any", ("System.Byte", 42))


def test_array_elements_equal_to_zero_need_no_store() -> None:
    metadata = Metadata()
    # new byte[] { 0, 7 }: compilers leave out the store of the 0
    code = b"\x18\x8d" + struct.pack("<I", 1) + b"\x25\x17\x1d\x9c\x2a"
    result = Interpreter(metadata).interpret(_info(), code)
    assert result.understood
    assert result.cases[0].value == (0, 7)
    # new string[] { null, null }
    code = b"\x18\x8d" + struct.pack("<I", 2) + b"\x2a"
    assert Interpreter(metadata).interpret(_info(), code).cases[0].value == (None, None)


@pytest.mark.parametrize("kind", ["i8", "u8"])
@pytest.mark.parametrize("source", ["static field", "helper"])
def test_64_bit_values_keep_their_upper_half(source: str, kind: str) -> None:
    metadata = Metadata()
    machine = Interpreter(metadata)
    code = b""
    for name, value in (("Low", 1 << 40), ("High", 1 << 41)):
        if source == "helper":
            code += metadata.call(
                "Helpers", name, result=kind, instance=False, opcode=0x28
            )
            machine.helpers[list(metadata.members.values())[-1]] = Case((), value)
        else:
            token = 0x04000001 + len(metadata.members)
            metadata.members[token] = Member(
                "Example", name, Signature(False, (), kind)
            )
            machine.static_fields["Example::" + name] = value
            code += b"\x7e" + struct.pack("<I", token)
    result = machine.interpret(_info(result=kind), code + b"\x60\x2a")
    assert result.understood
    assert result.cases[0].value == 3 << 40


def test_references_of_constructor_and_factory_are_both_kept() -> None:
    metadata = Metadata()
    machine = Interpreter(metadata)
    machine.constructors["Example"] = {"Referenced": (("First", "Second"),)}
    code = metadata.call("Example", ".ctor", opcode=0x73) + b"\x25"
    code += metadata.call(
        "BJE.pp.ProductData.Application", "get_Referenced", result="object"
    )
    code += metadata.text("Third") + metadata.text("Fourth")
    code += metadata.call(
        "BJE.pp.ProductData.Referenced", "set_Item", ("string", "string")
    )
    result = machine.interpret(_info(), code + b"\x2a")
    assert result.understood
    fields = instance_fields(result.cases[0].value)
    assert fields == {"Referenced": (("First", "Second"), ("Third", "Fourth"))}


_CONTEXT = "BJE.pp.ProductData.CreateImageContext"


def _constructs(
    code: bytes, metadata: Metadata | None = None, result: str = "object"
) -> list[str]:
    info = _info(result=result, parameters=("object",))
    method = Interpreter(metadata or Metadata()).interpret(info, code)
    return [d.construct for d in method.diagnostics]


def test_branches_of_a_factory_change_separate_objects() -> None:
    metadata = Metadata()
    machine = Interpreter(metadata)
    machine.constructors["Example"] = {"Num": 1}
    set_type = metadata.call("BJE.pp.ProductData.Channel", "set_AppType", ("i4",))
    code = metadata.call("Example", ".ctor", opcode=0x73) + b"\x0a\x02\x2c\x07"
    code += b"\x06\x18" + set_type + b"\x06\x2a"
    method = machine.interpret(_info(parameters=("bool",)), code)
    assert method.understood
    truth = Expression("truth", (Expression("argument", (0,)),))
    skipped = Expression("not", (truth,))
    assert {case.guards: instance_fields(case.value) for case in method.cases} == {
        (skipped,): {"Num": 1},
        (Expression("not", (skipped,)),): {"Num": 1, "AppType": 2},
    }


def test_exception_is_a_path_of_its_own() -> None:
    metadata = Metadata()
    code = b"\x02\x2d\x0b" + metadata.text("Example message")
    code += metadata.call(
        "System.InvalidOperationException", ".ctor", ("string",), opcode=0x73
    )
    method = Interpreter(metadata).interpret(
        _info(result="i4", parameters=("bool",)), code + b"\x7a\x17\x2a"
    )
    assert method.understood
    thrown = next(case for case in method.cases if case.effects)
    assert (thrown.value, thrown.effects[0].operation) == (None, "throw")
    assert thrown.effects[0].arguments == (
        Expression(
            "exception", ("System.InvalidOperationException", "Example message")
        ),
    )
    assert [case.value for case in method.cases if not case.effects] == [1]


def test_context_fields_tables_and_array_elements_stay_symbolic() -> None:
    metadata = Metadata()
    for token, name in ((0x04000001, "Functions"), (0x04000002, "Extra")):
        metadata.members[token] = Member(_CONTEXT, name, Signature(False, (), "object"))
    table = "System.Collections.Hashtable"
    code = metadata.call(table, ".ctor", opcode=0x73) + b"\x0a"
    code += b"\x06" + metadata.text("Key") + b"\x02\x7b" + struct.pack("<I", 0x04000001)
    code += b"\x17\x9a" + metadata.call(table, "Add", ("object", "object"))
    code += b"\x02\x06\x7d" + struct.pack("<I", 0x04000002)
    code += b"\x06" + metadata.text("Key")
    code += metadata.call(table, "Contains", ("object",), "bool") + b"\x2a"
    method = Interpreter(metadata).interpret(
        _info(result="bool", parameters=("object",)), code
    )
    assert method.understood, method.diagnostics
    argument, created = Expression("argument", (0,)), Expression("result", (0,))
    functions = Expression("field", (f"{_CONTEXT}::Functions", argument))
    effects = method.cases[0].effects
    assert [(e.operation, e.target, e.arguments) for e in effects] == [
        ("new", table, ()),
        (
            "call",
            f"{table}::Add",
            (created, "Key", Expression("element", (functions, 1))),
        ),
        ("store", f"{_CONTEXT}::Extra", (argument, created)),
        ("call", f"{table}::Contains", (created, "Key")),
    ]
    assert method.cases[0].value == Expression("result", (effects[-1].offset,))


def test_fields_of_a_new_object_can_be_read_back() -> None:
    metadata = Metadata()
    machine = Interpreter(metadata)
    machine.constructors["Example"] = {"SubType": 3}
    code = metadata.call("Example", ".ctor", opcode=0x73)
    code += metadata.call("BJE.pp.ProductData.Parameter", "get_SubType", result="i4")
    assert machine.interpret(_info(), code + b"\x2a").cases[0].value == 3
    code = metadata.call("Example", ".ctor", opcode=0x73)
    code += metadata.call("BJE.pp.ProductData.Element", "get_ItemID", result="object")
    refused = machine.interpret(_info(), code + b"\x2a")
    assert [d.construct for d in refused.diagnostics] == ["Uninitialized element field"]


def test_object_flags_follow_their_own_initializer() -> None:
    metadata = Metadata()
    machine = Interpreter(metadata)
    machine.constructors["Example"] = {"Communication": True, "Read": True}
    code = metadata.call("Example", ".ctor", opcode=0x73) + b"\x25\x17\x16\x17\x16"
    code += metadata.call(
        "BJE.pp.ProductData.ProdObject", "InitializeRCPFlags", ("bool",) * 4
    )
    method = machine.interpret(_info(), code + b"\x2a")
    assert instance_fields(method.cases[0].value) == {
        "Communication": 1,
        "Read": 0,
        "Receive": 1,
        "StateRequest": 0,
    }


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        (b"\x03\x2a", "Invalid argument index 1"),
        (b"\x17", "Method falls through without return"),
        (b"\x17\x14\x7a", "Nonempty evaluation stack at throw"),
        (b"\x14\x45\0\0\0\0\x2a", "opcode switch"),
        (b"\x02\x8d\1\0\0\0\x2a", "Expected a constant integer"),
        (b"\x15\x8d\1\0\0\0\x2a", "Array size limit exceeded"),
        (b"\x17\x8d\1\0\0\0\x17\x91\x2a", "Invalid array load"),
        (b"\x17\x8d\1\0\0\0\x15\x91\x2a", "Invalid array load"),
        (b"\x17\x8d\1\0\0\0\x17\x17\x9c\x14\x2a", "Invalid array store"),
        (b"\x02\x16\x17\x9c\x14\x2a", "Invalid array store"),
        (b"\x28\1\0\0\x06\x2a", "Unresolved test member"),
        (b"\x17" * 258 + b"\x2a", "Evaluation stack limit exceeded"),
        (b"\xfe\x0c\xff\xff\x2a", "Local index limit exceeded"),
    ],
)
def test_invalid_operands_are_reported(code: bytes, reason: str) -> None:
    assert reason in _constructs(code)


@pytest.mark.parametrize(
    ("owner", "name", "parameters", "before", "reason"),
    [
        ("System.Guid", ".ctor", ("i4",), b"\x17", "Unsupported GUID constructor"),
        (
            "BJE.pp.ProductData.Channel",
            "Initialize",
            ("i4",),
            b"\x02\x17",
            "Initialize receiver is not a new definition",
        ),
        (
            "BJE.pp.PDBEnums.OptionStruct",
            "set_Item",
            ("i4", "i4"),
            b"\x02\x17\x17",
            "Invalid value list entry",
        ),
        (
            "System.Resources.ResourceManager",
            "GetString",
            ("object",),
            b"\x02\x02",
            "Unsupported resource lookup",
        ),
        (
            "BJE.pp.ProductData.SuperGlobalParameterList",
            "Add",
            ("i4",),
            b"\x02\x17",
            "Unsupported global parameter operation",
        ),
        ("System.Type", "GetTypeFromHandle", (), b"\x02", "Unsupported type handle"),
        (
            "System.Runtime.CompilerServices.RuntimeHelpers",
            "InitializeArray",
            ("object",),
            b"\x02\x02",
            "Unsupported static array initializer",
        ),
    ],
)
def test_known_calls_with_other_arguments_are_reported(
    owner: str, name: str, parameters: tuple[str, ...], before: bytes, reason: str
) -> None:
    metadata = Metadata()
    opcode = 0x73 if name == ".ctor" else 0x6F
    code = before + metadata.call(owner, name, parameters, opcode=opcode)
    assert _constructs(code + b"\x14\x2a", metadata) == [reason]


def test_malformed_guid_and_unresolved_static_field_are_reported() -> None:
    metadata = Metadata()
    code = metadata.text("no guid")
    code += metadata.call("System.Guid", ".ctor", ("string",), opcode=0x73)
    assert _constructs(code + b"\x2a", metadata) == [
        "badly formed hexadecimal UUID string"
    ]
    metadata.members[0x04000005] = Member("Other", "Value", Signature(False, (), "i4"))
    assert _constructs(b"\x7e" + struct.pack("<I", 0x04000005) + b"\x2a", metadata) == [
        "unresolved static field Other::Value"
    ]


def test_too_many_paths_and_steps_stop_with_a_diagnostic() -> None:
    # Independent conditions of a factory double the paths.
    code = b"\x02\x2c\x00" * 12 + b"\x14\x2a"
    assert set(_constructs(code)) == {"Symbolic interpretation budget exceeded"}
    assert _constructs(b"\x00" * 50_001 + b"\x14\x2a") == [
        "Symbolic interpretation budget exceeded"
    ]


@pytest.mark.parametrize(
    "change",
    ["filter", "type", "gap", "call", "store", "no registration", "second region"],
)
def test_other_exception_handlers_are_not_taken_for_a_registration(change: str) -> None:
    class CatchMetadata(Metadata):
        def type_name(self, token: int) -> str:
            return "System.Exception" if token == 3 else super().type_name(token)

    metadata = CatchMetadata()
    shared = "BJE.pp.ProductData.SuperGlobalParameterList"
    body = metadata.call(
        shared, "get_Instance", (), "object", instance=False, opcode=0x28
    )
    body += b"\x06\x06\x06"
    if change == "store":
        body += b"\x0b\x07"
    if change == "no registration":
        body = b"\x06"
    else:
        body += metadata.call(
            "Other" if change == "call" else shared, "Add", ("object",) * 3
        )
    start, handler = 2, 4 + len(body)
    code = b"\x17\x0a" + body + b"\xde\x03\x26\xde\x00\x06\x2a"
    region = ExceptionRegion(
        int(change == "filter"),
        start,
        handler - start - (2 if change == "gap" else 0),
        handler,
        3,
        1 if change == "type" else 3,
    )
    regions = (region,) * (2 if change == "second region" else 1)
    method = Interpreter(metadata).interpret(
        _info(result="i4"), code, has_sections=True, regions=regions
    )
    assert "exception handling sections" in [d.construct for d in method.diagnostics]


def test_instance_fields_need_a_created_instance() -> None:
    assert instance_fields(3) is None
    assert instance_fields(Expression("instance", ("Example", 3))) is None
    assert instance_fields(Expression("instance", ("Example", ((1, 2),)))) is None
