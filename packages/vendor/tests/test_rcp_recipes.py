"""Image recipes evaluated against constructed compiler data."""

import pytest

from packages.vendor.tests.rcp_compiler_support import CTX, DATA, call, recipe
from xknxeditor.vendor.rcp.blob import RcpError
from xknxeditor.vendor.rcp.compile_model import Channel, Device, Object, Parameter
from xknxeditor.vendor.rcp.parameters import ParameterSpec
from xknxeditor.vendor.rcp.pdb.evaluation import Values
from xknxeditor.vendor.rcp.pdb.model import (
    Case,
    Definition,
    Diagnostic,
    Effect,
    Expression,
    Method,
    Value,
)
from xknxeditor.vendor.rcp.recipes import (
    Context,
    Runtime,
    apply_recipe,
    compile_device,
)
from xknxeditor.vendor.rcp.tables import Address

_CONTEXT = "BJE.pp.ProductData.CreateImageContext"
_TABLE = "System.Collections.Hashtable"
_OFFSET = f"{_CONTEXT}+FunctionTabEntry::ObjectIndexParameterOffset"


def _run(*effects: Effect, data: dict[str, Runtime] | None = None) -> Context:
    return apply_recipe(Context(), recipe(*effects), data or {}, 2, Values())


def _written(value: Value, data: dict[str, Runtime] | None = None) -> int:
    """What a recipe stores when it writes ``value`` as a function code."""
    entry = call(9, "CreateStdFunctionTabEntry", 0, value, None)
    (function,) = _run(entry, data=data).functions
    assert isinstance(function, dict)
    code = function["FunctionCode"]
    assert isinstance(code, int)
    return code


def _field(name: str, owner: Value) -> Expression:
    return Expression("field", (name, owner))


def test_function_entry_gets_its_object_index_offset() -> None:
    entry = Expression(
        "element",
        (_field(f"{_CONTEXT}::FunctionTable", CTX), Expression("result", (2,))),
    )
    context = _run(
        call(1, "AllocParameters", 4),
        call(2, "CreateStdFunctionTabEntry", Expression("result", (1,)), 7, None),
        Effect(3, "store", _OFFSET, (entry, 2)),
    )
    assert context.functions == [
        {"ParamOffset": 0, "FunctionCode": 7, "ObjectIndexParameterOffset": 2}
    ]


def test_additional_data_is_created_once_and_shared_by_later_recipes() -> None:
    additional = _field(f"{_CONTEXT}::AdditionalData", CTX)
    missing = Expression("not", (Expression("truth", (additional,)),))
    table = Expression("result", (1,))
    create = (
        Effect(1, "new", _TABLE, ()),
        Effect(2, "call", f"{_TABLE}::Add", (table, "Start", 5)),
        Effect(3, "store", f"{_CONTEXT}::AdditionalData", (CTX, table)),
    )
    method = recipe(
        cases=(
            Case((missing,), None, create),
            Case(
                (Expression("not", (missing,)),),
                None,
                (Effect(4, "call", f"{_TABLE}::Add", (additional, "Next", 6)),),
            ),
        )
    )
    first = apply_recipe(Context(), method, {}, 0, Values())
    assert first.additional == {"Start": 5}
    second = apply_recipe(first, method, {}, 0, Values())
    assert second.additional == {"Start": 5, "Next": 6}
    assert first.additional == {"Start": 5}


def test_table_lookup_decides_between_paths() -> None:
    known = Expression("result", (1,))
    lookup = Effect(1, "call", f"{_TABLE}::Contains", (DATA, "Known"))
    method = recipe(
        cases=(
            Case((known,), None, (lookup, call(2, "AllocParameters", 1))),
            Case(
                (Expression("not", (known,)),),
                None,
                (lookup, call(2, "AllocParameters", 2)),
            ),
        )
    )
    for data, size in (({"Known": 1}, 1), ({}, 2)):
        result = apply_recipe(Context(), method, data, 0, Values())
        assert len(result.parameters) == size


def test_objects_tables_and_properties_are_written() -> None:
    context = _run(
        call(1, "AllocCommObjTabEntries", 3),
        Effect(2, "store", f"{_CONTEXT}::UseShortAssociationTableFormat", (CTX, 1)),
        call(3, "SetPropertyValue", 1, 53, (0, 7)),
        call(4, "SetPropertyValue", 1, 54, 9),
    )
    assert len(context.objects) == 3
    assert context.short
    assert context.properties == {(1, 53): b"\0\7", (1, 54): b"\x09"}


@pytest.mark.parametrize(
    ("name", "arguments", "expected"),
    [
        ("ApplyWordParameter", (0, 0x1234, False), b"\x34\x12"),
        ("ApplyWordParameter", (0, 0x1234, 0x0F0F, True), b"\xf2\xf4"),
        ("ApplyWordParameter", (0, 0x1234, 0x00FF, False), b"\x34\xff"),
        ("ApplyByteParameter", (1, 0x1234), b"\xff\x34"),
        ("ApplyByteParameter", (1, 0, 0x0F), b"\xff\xf0"),
    ],
)
def test_masked_writes_keep_the_other_bits(
    name: str, arguments: tuple[Value, ...], expected: bytes
) -> None:
    context = apply_recipe(
        Context(bytearray(b"\xff\xff")),
        recipe(call(1, name, *arguments)),
        {},
        0,
        Values(),
    )
    assert context.parameters == expected


@pytest.mark.parametrize(
    ("operation", "arguments", "expected"),
    [
        ("add", (3, 4), 7),
        ("and", (0x1F, 0x36), 0x16),
        ("shl", (1, 4), 16),
        ("shl", (1 << 63, 1), 0),
        ("shr.un", (-1, 60), 15),
        ("conv.u1", (0x1FF,), 0xFF),
        ("conv.u2", (-1,), 0xFFFF),
        ("conv.u4", (-1,), 0xFFFFFFFF),
        ("conv.u8", (-1,), (1 << 64) - 1),
        ("ceq", (3, 3), 1),
        ("bne.un", (3, 3), 0),
        ("all", (1, 0), 0),
        ("box", ("System.Int32", 5), 5),
        ("element", ((4, 5, 6), 2), 6),
        ("argument", (3,), 2),
    ],
)
def test_recipe_arithmetic(
    operation: str, arguments: tuple[Value, ...], expected: int
) -> None:
    assert _written(Expression(operation, arguments)) == expected


def test_recipe_reads_parameters_and_their_values() -> None:
    condition = Expression(
        "parameter", (Expression("parameter-list", ("List",)), "Mode")
    )
    method = recipe(call(1, "CreateStdFunctionTabEntry", 0, condition, None))
    context = apply_recipe(Context(), method, {}, 0, Values({"Mode": 4}))
    assert context.functions[0] == {
        "ParamOffset": 0,
        "FunctionCode": 4,
        "ObjectIndexParameterOffset": -1,
    }
    data: dict[str, Runtime] = {
        "Items": (Parameter("Example", ParameterSpec(0, 1, 8), 6),)
    }
    items = _field("BJE.pp.ProductData.CreateImageData::Items", DATA)
    value = _field(
        "BJE.pp.ProductData.CreateImageData+ParameterData::Value",
        Expression("element", (items, 0)),
    )
    assert _written(value, data) == 6


def test_total_size_ends_at_the_last_stored_parameter() -> None:
    data: dict[str, Runtime] = {
        "Items": (
            Parameter("Byte", ParameterSpec(0, 1, 8), 1),
            Parameter("Word", ParameterSpec(4, 2, 10), 1),
            Parameter("Without memory", ParameterSpec(50, 4, 6), 1),
        )
    }
    items = _field("BJE.pp.ProductData.CreateImageData::Items", DATA)
    context = _run(
        call(1, "GetTotalParameterSize", items),
        call(2, "AllocParameters", Expression("result", (1,))),
        data=data,
    )
    assert len(context.parameters) == 6


@pytest.mark.parametrize(
    ("effect", "reason"),
    [
        (call(1, "AllocCommObjTabEntries", 65536), "object allocation"),
        (call(1, "ApplyWordParameter", 0, 1, True), "outside its parameter"),
        (call(1, "AllocParameters", "text"), "requires an integer"),
        (call(1, "SetPropertyValue", 1, 2, None), "requires an array"),
        (call(1, "GetTotalParameterSize", (1,)), "Invalid recipe parameter"),
        (call(1, "CreateStdParameters", 1, (1,), None), "Invalid recipe parameter"),
        (
            call(1, "CreateStdCommunicationObjects", (1,)),
            "Invalid recipe communication object",
        ),
        (
            Effect(1, "call", f"{_CONTEXT}::AllocParameters", (DATA, 1)),
            "Invalid recipe context",
        ),
        (Effect(1, "call", "Example::Call", (CTX,)), "Unsupported recipe call"),
        (Effect(1, "throw", "", (None,)), "Unsupported recipe effect throw"),
        (Effect(1, "store", f"{_CONTEXT}::Other", (CTX, 1)), "recipe store"),
        (Effect(1, "store", "Example::Other", (DATA, 1)), "recipe store"),
        (Effect(1, "store", _OFFSET, (3, 1)), "requires a field map"),
        (Effect(1, "call", f"{_TABLE}::Add", (DATA, 1, 1)), "key must be text"),
        (Effect(1, "call", f"{_TABLE}::Add", (DATA, "Known", 1)), "Duplicate"),
    ],
)
def test_unsupported_effects_are_domain_errors(effect: Effect, reason: str) -> None:
    with pytest.raises(RcpError, match=reason):
        _run(effect, data={"Known": 1})


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        (Expression("argument", (5,)), "Invalid recipe argument"),
        (Expression("result", (8,)), "unavailable result"),
        (Expression("element", ((1,), 1)), "array index"),
        (Expression("element", ((1,), -1)), "array index"),
        (Expression("isinst", ("System.String", 1)), "type test"),
        (Expression("conv.r8", (1,)), "Unsupported recipe operation conv.r8"),
        (_field("Example::Missing", DATA), "Missing recipe field Missing"),
        (_field(f"{_CONTEXT}::Other", CTX), "Unsupported recipe field"),
        (Expression("field", (1, DATA)), "Invalid recipe field"),
    ],
)
def test_unsupported_values_are_domain_errors(value: Value, reason: str) -> None:
    with pytest.raises(RcpError, match=reason):
        _written(value)


def test_parameter_must_fit_the_allocation_of_its_recipe() -> None:
    items = _field("BJE.pp.ProductData.CreateImageData::Items", DATA)
    data: dict[str, Runtime] = {
        "Items": (Parameter("Example.Word", ParameterSpec(1, 2, 10), 1),)
    }
    with pytest.raises(RcpError, match=r"exceeds recipe allocation: Example\.Word"):
        _run(call(1, "CreateStdParameters", 2, items, None), data=data)


def test_exactly_one_complete_path_has_to_apply() -> None:
    for count, guard in ((2, 1), (0, 0)):
        method = recipe(cases=(Case((guard,), None), Case((guard,), None)))
        with pytest.raises(RcpError, match=f"one image recipe path, got {count}"):
            apply_recipe(Context(), method, {}, 0, Values())
    never = recipe(cases=(Case((Expression("result", (1,)),), None),))
    with pytest.raises(RcpError, match="guard has an unavailable result"):
        apply_recipe(Context(), never, {}, 0, Values())
    incomplete = Method(
        "CompileImage", 1, (), (Diagnostic("Example", "CompileImage", 0, "opcode x"),)
    )
    with pytest.raises(RcpError, match="Incomplete image recipe CompileImage"):
        apply_recipe(Context(), incomplete, {}, 0, Values())


def test_device_recipes_run_before_and_after_its_channels() -> None:
    def write(value: int | Expression) -> Method:
        start = Expression("result", (1,))
        return recipe(
            call(1, "AllocParameters", 1), call(2, "ApplyByteParameter", start, value)
        )

    product = Definition("Example.Product", "", "product", None)
    product.methods["PreCompileImage"] = write(0xA0)
    product.methods["PostCompileImage"] = write(0xB0)
    application = Definition("Example.App", "", "application", None)
    application.methods["CompileImage"] = write(Expression("argument", (3,)))
    item = Object(0, 0, True, True, True, False, False, False, (Address(1),))
    channels = tuple(
        Channel(name, application, 1, (), (item,), Values()) for name in ("a", "b")
    )
    context = compile_device(Device(product, (), channels, Values()))
    assert context.parameters == b"\xa0\x00\x01\xb0"
    assert context.addresses == [Address(1)]
    del application.methods["CompileImage"]
    with pytest.raises(RcpError, match=r"Missing image recipe: Example\.App"):
        compile_device(Device(product, (), channels, Values()))
