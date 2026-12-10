"""Typed records, cycles, boxed values and lossless collection mutation."""

from dataclasses import replace
from uuid import UUID

import pytest

from xknxeditor.vendor.powertool.nrbf import (
    Record,
    Reference,
    read_document,
    write_document,
)
from xknxeditor.vendor.rcp.blob import RcpError
from xknxeditor.vendor.rcp.graph import Graph


def test_graph_round_trip_preserves_types_cycles_and_shared_identity() -> None:
    graph = Graph()
    root = graph.object("Example.Project", {"text": None, "self": None, "items": None})
    record = graph.record(root)
    graph.set(record, "text", "New text")
    graph.set(record, "self", root)
    values = graph.list((root, 7, True, "item", None))
    graph.set(record, "items", values)
    restored = Graph(read_document(write_document(graph.document)))
    restored_root = restored.record(restored.document.root)
    assert restored.record(restored_root.members["self"]) is restored_root
    items = restored.items(restored_root.members["items"])
    assert restored.record(items[0]) is restored_root
    assert [restored.resolve(v) for v in items[1:]] == [7, True, "item", None]
    assert restored.resolve(restored_root.members["text"]) == "New text"
    restored.replace_items(restored.record(restored_root.members["items"]), ())
    assert restored.items(restored_root.members["items"]) == []
    read_document(write_document(restored.document))


def test_guid_and_integer_widths_are_preserved() -> None:
    graph = Graph()
    reference = graph.guid(UUID("fedcba98-abcd-cdef-0123-456789abcdef"))
    graph.document = replace(graph.document, root=reference)
    document = read_document(write_document(graph.document))
    record = document.resolve(document.root)
    assert isinstance(record, Record)
    assert record.members["_a"] == -19088744
    assert record.members["_b"] == -21555
    assert record.members["_c"] == -12817
    assert tuple(record.members[f"_{c}"] for c in "defghijk") == (
        1,
        35,
        69,
        103,
        137,
        171,
        205,
        239,
    )
    assert [t.detail for t in document.classes[reference.id].types] == [
        8,
        7,
        7,
        *([2] * 8),
    ]


def test_collection_cycle_and_truncated_storage_are_refused() -> None:
    graph = Graph()
    value = graph.object("Example.List", {"ar": None})
    graph.set(graph.record(value), "ar", value)
    with pytest.raises(RcpError, match="chain"):
        graph.items(value)
    value = graph.list((1,))
    graph.set(graph.record(value), "_size", 2)
    with pytest.raises(RcpError, match="storage"):
        graph.items(value)


def test_hashtable_keeps_boxed_key_value_pairs() -> None:
    graph = Graph()
    reference = graph.table(((1, "a"), (2, "b")))
    graph.document = replace(graph.document, root=reference)
    restored = Graph(read_document(write_document(graph.document)))
    record = restored.record(restored.document.root)
    assert restored.items(record.members["Keys"]) == [1, 2]
    assert [restored.resolve(v) for v in restored.items(record.members["Values"])] == [
        "a",
        "b",
    ]
    assert isinstance(record.members["Values"], Reference)
