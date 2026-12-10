"""Product field serialization is independent of project instance identifiers."""

from dataclasses import replace
from pathlib import Path
from uuid import UUID

import pytest

from packages.vendor.tests.rcp_fixtures import local_raw_projects
from xknxeditor.vendor.powertool.nrbf import (
    Document,
    Record,
    Value,
    read_document,
    write_document,
)
from xknxeditor.vendor.rcp.definitions import Definitions
from xknxeditor.vendor.rcp.graph import Graph
from xknxeditor.vendor.rcp.pdb import read_database
from xknxeditor.vendor.rcp.pdb.evaluation import Values
from xknxeditor.vendor.rcp.pdb.layout import Layout
from xknxeditor.vendor.rcp.pdb.model import (
    Case,
    Database,
    Definition,
    Expression,
    Method,
)
from xknxeditor.vendor.rcp.project import LIMITS, Project


def test_definition_serializes_mask_as_unsigned_and_init_as_signed() -> None:
    fields = {
        "ItemID": Expression("guid", (str(UUID(int=1)),)),
        "Mask": 0xFFFFFFFFFFFFFFFF,
        "Init": -1,
        "Size": 8,
        "Text": "Value",
        "Variable": "",
        "Type": 10,
    }
    definition = Definition(
        "Example.Value", "BJE.pp.ProductData.Parameter", "parameter", None
    )
    definition.methods["Create"] = Method(
        "Create",
        1,
        (),
        (
            Case(
                (),
                Expression("instance", (definition.type_name, tuple(fields.items()))),
            ),
        ),
        (),
    )
    database = Database(
        "Example", "1.0.0.0", "hash", {definition.type_name: definition}, {}, (), ()
    )
    graph = Graph()
    result = Definitions(graph, Layout(database)).product(definition, Values())
    graph.document = replace(graph.document, root=result)
    restored = read_document(write_document(graph.document))
    record = restored.resolve(restored.root)
    assert isinstance(record, Record)
    assert record.members["Parameter+mask"] == 0xFFFFFFFFFFFFFFFF
    assert record.members["Parameter+init"] == -1
    assert "Element+itemID" in record.members


def expand(document: Document, value: Value) -> object:
    value = document.resolve(value)
    if isinstance(value, Record):
        if value.type_name == "System.Collections.Hashtable":
            graph = Graph(document)
            pairs = [
                (expand(document, k), expand(document, v))
                for k, v in zip(
                    graph.items(value.members["Keys"]),
                    graph.items(value.members["Values"]),
                    strict=True,
                )
            ]
            return sorted(pairs, key=repr)
        return (
            value.type_name,
            {k: expand(document, v) for k, v in value.members.items()},
        )
    if isinstance(value, list):
        return [expand(document, v) for v in value]
    return value


def test_optional_product_definition_fields_match_saved_records() -> None:
    root = next(p for p in Path(__file__).parents if (p / "apps").exists())
    sources = tuple(root.glob(".*/rcp/bin/PDB_6936_100C_102.dll"))
    projects = local_raw_projects("PDB_6936_100C_102")
    if not sources or not projects:
        pytest.skip("Local product inputs are absent")
    database = read_database(sources[0])
    layout = Layout(database)
    project = Project(projects[0].read_bytes())
    graph = Graph()
    definitions = Definitions(graph, layout)
    checked: set[str] = set()
    for original in project.document.objects.values():
        if not isinstance(original, Record):
            continue
        definition = database.definitions.get(original.type_name)
        if definition is None or definition.kind == "variable":
            continue
        if original.type_name in checked or not definition.methods["Create"].understood:
            continue
        context = Values(shared=layout.shared)
        try:
            value = definitions.product(definition, context)
        except ValueError as error:
            if "Missing" not in str(error):
                raise
            continue
        actual = graph.record(value)
        assert actual.members.keys() == original.members.keys()
        for name, field in actual.members.items():
            if (
                name == "Application+referenced"
                and field is None
                and original.members[name] is not None
            ):
                reference = Graph(project.document).record(original.members[name])
                table = Graph(project.document).record(reference.members["referenced"])
                assert Graph(project.document).items(table.members["Keys"]) == []
                continue
            assert expand(graph.document, field) == expand(
                project.document, original.members[name]
            ), (original.type_name, name)
        checked.add(original.type_name)
    assert len(checked) > 500
    graph.document = replace(
        graph.document, root=next(iter(definitions.products.values()))
    )
    read_document(
        write_document(graph.document, LIMITS, preserve_unreferenced=True), LIMITS
    )
