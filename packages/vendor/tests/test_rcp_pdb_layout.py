"""Synthetic product defaults with nested conditional pages and control slots."""

from pathlib import Path

import pytest

from xknxeditor.vendor.rcp.pdb import read_database
from xknxeditor.vendor.rcp.pdb.evaluation import Values
from xknxeditor.vendor.rcp.pdb.layout import Layout
from xknxeditor.vendor.rcp.pdb.model import (
    Case,
    Database,
    Definition,
    DefinitionKind,
    Diagnostic,
    Expression,
    Method,
    PdbError,
    Value,
)
from xknxeditor.vendor.rcp.profiles import PROFILES


def definition(name: str, kind: DefinitionKind, **fields: Value) -> Definition:
    fields["ItemID"] = Expression("guid", ("00000000-0000-0000-0000-000000000001",))
    item = Definition(
        name, "Example.Base", kind, name.rsplit("+", 1)[0] if "+" in name else None
    )
    item.fields = fields
    item.methods["Create"] = Method(
        "Create",
        1,
        (Case((), Expression("instance", (name, tuple(fields.items())))),),
        (),
    )
    return item


def conditional(item: Definition, expression: Expression) -> None:
    item.attributes["Conditional"] = True
    item.methods["CanCreate"] = Method("CanCreate", 2, (Case((), expression),), ())


def parameter(name: str, scope: str = "List") -> Expression:
    return Expression("parameter", (Expression("parameter-list", (scope,)), name))


@pytest.fixture
def database() -> Database:
    definitions = [
        definition("Example.Product", "product", DisplayOrder=3),
        definition("Example.Product+Count", "parameter", Init=1, Type=10),
        definition(
            "Example.Product+Page", "channel", Applications=("Page",), AppType=0
        ),
        definition(
            "Example.Product+Page+Control",
            "channel",
            Applications=("Unused", "Switch"),
            AppType=1,
        ),
        definition(
            "Example.Product+Page+Other", "channel", Applications=("Switch",), AppType=2
        ),
        definition("Example.Page", "application", Type=32, Auto=0),
        definition("Example.Page+Mode", "parameter", Init=1, Type=23),
        definition("Example.Page+Group", "parameter", Init=0, Type=7),
        definition("Example.Page+Group+Value", "parameter", Init=7, Type=10),
        definition("Example.Page+Output", "object", Type=1),
        definition("Example.Unused", "application", Type=0, Auto=0),
        definition("Example.Switch", "application", Type=1, Auto=0),
    ]
    by_name = {d.type_name: d for d in definitions}
    for d in definitions:
        d.children = tuple(c.type_name for c in definitions if c.parent == d.type_name)
    conditional(
        by_name["Example.Product+Page"],
        Expression("beq", (parameter("Count", "GlobalList"), 1)),
    )
    conditional(
        by_name["Example.Page+Group+Value"], Expression("beq", (parameter("Mode"), 1))
    )
    conditional(
        by_name["Example.Page+Output"], Expression("beq", (parameter("Mode"), 0))
    )
    return Database(
        "Example",
        "1.0",
        "hash",
        by_name,
        {"": {"label": "Neutral"}, "de": {"label": "Deutsch"}},
        (),
        (),
    )


def test_defaults_preserve_slots_choose_first_application_and_evaluate_conditions(
    database: Database,
) -> None:
    (device,) = Layout(database).defaults()
    assert (device.logical_address, device.display_order) == (0, 3)
    (page,) = device.channels
    assert page.application_type == 33
    assert page.objects == ()
    assert [c.type_name for c in page.children] == ["Example.Product+Page+Control"]
    assert page.children[0].application == "Example.Unused"
    assert page.parameters[1].children[0].raw == 7


def test_parameter_definitions_of_a_scope_are_read_once(database: Database) -> None:
    layout = Layout(database)
    parameters = layout.scope_parameters("Example.Page")
    assert list(parameters) == ["Mode", "Group", "Group+Value"]
    assert layout.scope_parameters("Example.Page") is parameters
    assert layout.parameter_defaults("Example.Page", {})["Group+Value"] == 7


def test_missing_global_and_cyclic_local_defaults_are_errors(
    database: Database,
) -> None:
    layout = Layout(database)
    with pytest.raises(PdbError, match="Missing GlobalList parameter Count"):
        layout.available(database.definitions["Example.Product+Page"], Values())
    item = definition("Example.Page+Mode", "parameter", Init=parameter("Mode"), Type=23)
    database.definitions[item.type_name] = item
    with pytest.raises(PdbError, match="Cyclic parameter defaults"):
        Layout(database).defaults()


def test_incomplete_factory_is_never_replaced_by_defaults(database: Database) -> None:
    item = database.definitions["Example.Unused"]
    original = item.methods["Create"]
    item.methods["Create"] = Method(
        "Create",
        1,
        original.cases,
        (Diagnostic(item.type_name, "Create", 5, "unknown factory"),),
    )
    with pytest.raises(PdbError, match="unknown factory"):
        Layout(database).defaults()


def test_conditional_factory_fields_and_localized_text(database: Database) -> None:
    item = database.definitions["Example.Unused"]
    yes = Expression("beq", (parameter("Mode"), 1))
    item.methods["Create"] = Method(
        "Create",
        1,
        (
            Case(
                (yes,),
                Expression(
                    "instance", (item.type_name, (("ItemID", "a"), ("Type", 32)))
                ),
            ),
            Case(
                (Expression("not", (yes,)),),
                Expression(
                    "instance", (item.type_name, (("ItemID", "a"), ("Type", 0)))
                ),
            ),
        ),
        (),
    )
    layout = Layout(database)
    assert layout.fields(item, Values({"Mode": 1}))["Type"] == 32
    assert layout.fields(item, Values({"Mode": 2}))["Type"] == 0
    assert layout.text(Expression("resource", ("label",)), "de-DE") == "Deutsch"
    assert layout.text(Expression("resource", ("label",)), "fr") == "Neutral"
    assert layout.text(Expression("resource", ("absent",)), "de-DE") is None


@pytest.mark.parametrize("assembly", [p.assembly for p in PROFILES])
def test_optional_product_defaults(assembly: str) -> None:
    root = next(
        p
        for p in Path(__file__).parents
        if (p / "pyproject.toml").exists() and (p / "apps").exists()
    )
    sources = tuple(root.glob(f".*/rcp/bin/{assembly}.dll"))
    if not sources:
        pytest.skip("Local product databases are absent")
    for source in sources:
        database = read_database(source)
        layout = Layout(database).defaults()
        assert len(layout) == len(database.products)
        assert len(layout) in (9, 10)
        assert sorted(d.logical_address for d in layout) == list(range(len(layout)))
        assert all(d.channels for d in layout)
