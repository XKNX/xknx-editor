"""The Guids of an object graph are kept compactly and still behave like any other record."""

import copy
import tracemalloc
from dataclasses import replace
from uuid import UUID

import pytest

from xknxeditor.vendor.powertool.nrbf import (
    ClassInfo,
    Document,
    Limits,
    Record,
    TypeInfo,
    read_document,
    write_document,
)
from xknxeditor.vendor.rcp.graph import Graph


def guids(count: int) -> Document:
    """A graph whose root lists ``count`` Guids."""
    graph = Graph()
    root = graph.array(graph.guid(UUID(int=2**127 + n)) for n in range(count))
    return replace(graph.document, root=root)


def records(document: Document) -> list[Record]:
    return [v for v in document.objects.values() if isinstance(v, Record)]


def test_guids_take_little_memory() -> None:
    count = 20_000
    data = write_document(guids(count))
    other = read_document(data)
    tracemalloc.start()
    try:
        document = read_document(data)
        read, _ = tracemalloc.get_traced_memory()
        assert document == other
        assert write_document(document) == data
        used, _ = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert len(records(document)) == count
    # Eleven members in a dict of their own take more than 700 bytes per Guid.
    assert read / count < 400
    # Comparing and writing a graph does not make them either.
    assert used / count < 400


def test_guids_are_written_as_they_were_read() -> None:
    document = guids(3)
    data = write_document(document)
    restored = read_document(data)
    assert write_document(restored) == data
    for record in records(restored):
        assert tuple(record.members) == tuple("_" + c for c in "abcdefghijk")
    # Also once their members were looked at.
    assert write_document(restored) == data


def test_a_guid_equals_the_same_guid_however_it_was_made() -> None:
    built = guids(2)
    data = write_document(built)
    first, second = read_document(data), read_document(data)
    assert first == second
    assert first.objects == built.objects
    assert built.objects == first.objects
    one, other = records(first)
    assert one != other
    assert one != records(built)[1]
    assert one != "System.Guid"
    # One of the two was looked at above, the other was not.
    assert first == read_document(data)


def test_a_changed_guid_is_noticed_and_written() -> None:
    data = write_document(guids(2))
    original, document = read_document(data), read_document(data)
    records(document)[0].members["_a"] = 7
    assert document != original
    written = read_document(write_document(document))
    assert [r.members["_a"] for r in records(written)] == [
        7,
        records(original)[1].members["_a"],
    ]


def test_a_copied_guid_is_independent() -> None:
    document = read_document(write_document(guids(1)))
    duplicate = copy.deepcopy(document)
    assert duplicate == document
    records(duplicate)[0].members["_k"] = 1
    assert records(document)[0].members["_k"] == 0
    assert records(read_document(write_document(duplicate)))[0].members["_k"] == 1


def test_a_guid_has_no_other_attributes() -> None:
    record = records(read_document(write_document(guids(1))))[0]
    with pytest.raises(AttributeError, match="missing"):
        _ = record.missing  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownVariableType]


@pytest.mark.parametrize(
    ("names", "kinds"),
    [(("_a", "_b"), (8, 7)), (tuple("_" + c for c in "abcdefghijk"), (8,) * 11)],
)
def test_a_class_named_like_a_guid_keeps_its_own_members(
    names: tuple[str, ...], kinds: tuple[int, ...]
) -> None:
    graph = Graph()
    root = graph.object(
        "System.Guid",
        dict(zip(names, range(len(names)), strict=True)),
        types=dict(zip(names, kinds, strict=True)),
    )
    document = replace(graph.document, root=root)
    restored = read_document(write_document(document))
    assert restored.objects == document.objects
    assert restored.classes == document.classes


def test_a_guid_whose_class_was_changed_is_written_with_that_class() -> None:
    document = read_document(write_document(guids(1)))
    identity = next(i for i, v in document.objects.items() if isinstance(v, Record))
    info = document.classes[identity]
    document.classes[identity] = ClassInfo(
        info.name, info.members, (TypeInfo(0, 9), *info.types[1:])
    )
    restored = read_document(write_document(document))
    assert restored.objects == document.objects
    assert restored.classes == document.classes


def test_guids_count_towards_the_limits() -> None:
    document = guids(5)
    data = write_document(document)
    cells = 5 + 5 * 11
    exact, short = Limits(cells=cells), Limits(cells=cells - 1)
    restored = read_document(data, exact)
    assert write_document(restored, exact) == data
    with pytest.raises(ValueError, match="collection limit"):
        read_document(data, short)
    with pytest.raises(ValueError, match="collection limit"):
        write_document(restored, short)


def test_a_truncated_guid_is_refused() -> None:
    data = write_document(guids(2))
    # The stream ends with the last Guid and the end record.
    with pytest.raises(ValueError, match="Truncated"):
        read_document(data[:-2])
