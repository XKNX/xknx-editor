"""Explicit condition inputs and refusal of incomplete product definitions."""

import pytest

from xknxeditor.vendor.rcp.pdb.evaluation import Values
from xknxeditor.vendor.rcp.pdb.model import (
    Case,
    Diagnostic,
    Effect,
    Expression,
    Method,
    PdbError,
)


def parameter(name: str, scope: str = "List") -> Expression:
    return Expression("parameter", (Expression("parameter-list", (scope,)), name))


@pytest.mark.parametrize("number,expected", [(0, 0), (128, 1), (129, 0)])
def test_condition_uses_raw_local_parameter(number: int, expected: int) -> None:
    predicate = Expression("beq", (parameter("Enabled"), 128))
    method = Method(
        "CanCreate",
        1,
        (),
        (
            Case((predicate,), 1),
            Case((Expression("not", (predicate,)),), 0),
        ),
        (),
    )
    assert Values({"Enabled": number}, {"Enabled": 7}).result(method) == expected


def test_local_global_and_shared_are_separate() -> None:
    values = Values({"Mode": 0}, {"Mode": 2}, {"App+Style": 1})
    assert values.evaluate(parameter("Mode")) == 0
    assert values.evaluate(parameter("Mode", "GlobalList")) == 2
    assert (
        values.evaluate(
            Expression(
                "conv.i8",
                (Expression("super-global", (Expression("type", ("App+Style",)),)),),
            )
        )
        == 1
    )
    with pytest.raises(PdbError, match="Missing shared"):
        values.evaluate(
            Expression("super-global", (Expression("type", ("App+Missing",)),))
        )


def test_guard_conjunction_short_circuits_missing_value() -> None:
    assert Values().evaluate(Expression("all", (False, parameter("Absent")))) is False
    with pytest.raises(PdbError, match="Missing List parameter Absent"):
        Values().evaluate(Expression("all", (True, parameter("Absent"))))


@pytest.mark.parametrize(
    "operation,expected",
    [
        ("beq", False),
        ("bne.un", True),
        ("blt", True),
        ("blt.un", False),
        ("ble", True),
        ("ble.un", False),
        ("bge", False),
        ("bge.un", True),
        ("bgt", False),
        ("bgt.un", True),
        ("cgt", False),
        ("cgt.un", True),
        ("clt", True),
        ("clt.un", False),
        ("and", 1),
        ("or", -1),
        ("xor", -2),
    ],
)
def test_integer_predicates(operation: str, expected: int | bool) -> None:
    assert Values().evaluate(Expression(operation, (-1, 1))) == expected


def test_incomplete_ambiguous_and_effectful_methods_are_refused() -> None:
    values = Values()
    with pytest.raises(PdbError, match=r"Incomplete Example\.CanCreate at IL_0003"):
        values.result(
            Method(
                "CanCreate",
                1,
                (),
                (Case((), 1),),
                (Diagnostic("Example", "CanCreate", 3, "unknown call"),),
            )
        )
    for cases in ((), (Case((), 1), Case((), 0))):
        with pytest.raises(PdbError, match="Expected one condition path"):
            values.result(Method("CanCreate", 1, (), cases, ()))
    with pytest.raises(PdbError, match="unsupported effects"):
        values.result(
            Method(
                "CanCreate", 1, (), (Case((), 1, (Effect(0, "store", "X", (2,)),)),), ()
            )
        )


def test_unknown_operations_and_non_numeric_guards_are_refused() -> None:
    with pytest.raises(PdbError, match="Unsupported parameter condition operation"):
        Values().evaluate(Expression("arbitrary-call", ()))
    with pytest.raises(PdbError, match="requires an integer"):
        Values().result(Method("CanCreate", 1, (), (Case(("yes",), 1),), ()))
