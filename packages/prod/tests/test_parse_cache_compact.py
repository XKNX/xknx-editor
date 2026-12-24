"""The parse cache writes the objects of this package's classes compactly (empty first and their
attribute values after, instead of a state dict each, which the unpickler keeps until the end of
the load): what is read back is the same graph, and an application read from the cache behaves
as a parsed one."""

from __future__ import annotations

import io
import pickle
import pickletools
import re
import tracemalloc
from collections.abc import Iterator
from enum import Enum
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.namespaces import detect_version
from xknxeditor.namespaces.intermediate.knx import Knx
from xknxeditor.prod import parse_cache
from xknxeditor.prod.application import Application, parse_application_xml
from xknxeditor.prod.data import to_ir
from xknxeditor.prod.parser_v2.dynamic import DynamicTreeBuilder, DynamicUI

_FIXTURES = Path(__file__).parent / "fixtures"
_APPLICATIONS = sorted(_FIXTURES.glob("*_application.xml"))


class Base:
    __slots__ = ("__secret", "name")

    def __init__(self, name: str, secret: int) -> None:
        self.name = name
        self.__secret = secret

    def secret(self) -> int:
        return self.__secret


class Child(Base):
    __slots__ = ("extra", "other")


class Loose:
    """A class with a ``__dict__``, as the nodes of the evaluation trees."""

    def __init__(self, value: object) -> None:
        self.value = value


class Mixed(Loose):
    __slots__ = ("slot",)


class Colour(Enum):
    RED = "red"


class Key:
    __slots__ = ("value",)

    def __init__(self, value: str) -> None:
        self.value = value

    def __hash__(self) -> int:
        return hash(self.value)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Key) and other.value == self.value


class Reduced:
    __slots__ = ("value",)
    reduced = 0

    def __init__(self, value: int) -> None:
        self.value = value

    def __reduce__(self) -> tuple[type[Reduced], tuple[int]]:
        Reduced.reduced += 1
        return (Reduced, (self.value,))


class Stated:
    __slots__ = ("value",)

    def __getstate__(self) -> dict[str, object]:
        return {"value": self.value, "stated": True}

    def __setstate__(self, state: dict[str, object]) -> None:
        self.value = (state["value"], state["stated"])


@pytest.fixture(autouse=True)
def _this_module_is_compact(monkeypatch: pytest.MonkeyPatch) -> None:
    """The classes of this module are written compactly, as those of the package."""
    monkeypatch.setattr(parse_cache, "_PACKAGES", (*parse_cache._PACKAGES, __name__))  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(parse_cache, "_compact", {})


def _dumps(value: object) -> bytes:
    buffer = io.BytesIO()
    parse_cache._dump_entry(value, buffer)  # pyright: ignore[reportPrivateUsage]
    return buffer.getvalue()


def _loads(data: bytes) -> Any:
    return parse_cache._read_entry(io.BytesIO(data))  # pyright: ignore[reportPrivateUsage]


def _round_trip(value: object) -> Any:
    return _loads(_dumps(value))


def _opcodes(data: bytes) -> set[str]:
    """The operations of all the pickles in ``data``."""
    file = io.BytesIO(data)
    file.seek(len(parse_cache._MAGIC) + 4)  # pyright: ignore[reportPrivateUsage]
    names: set[str] = set()
    while file.tell() < len(data):
        names.update(opcode.name for opcode, _arg, _pos in pickletools.genops(file))
    return names


def test_slots_come_back_without_a_state_dict() -> None:
    """Inherited and private slots are written, and the entry holds no state to build from."""
    child = Child("child", 7)
    child.extra = [1, 2]
    child.other = None
    data = _dumps(child)
    assert not _opcodes(data) & {"BUILD", "EMPTY_DICT"}

    loaded = _loads(data)
    assert type(loaded) is Child
    assert (loaded.name, loaded.secret(), loaded.extra, loaded.other) == (
        "child",
        7,
        [1, 2],
        None,
    )


def test_a_slot_without_a_value_stays_without_one() -> None:
    child = Child("child", 1)
    child.other = "set"
    loaded = _round_trip(child)
    assert not hasattr(loaded, "extra")
    assert loaded.other == "set"
    assert loaded.secret() == 1


def test_the_values_of_the_objects_are_not_kept_until_the_end_of_the_load() -> None:
    """What the unpickler keeps until then leaves holes in the memory once freed: a loaded
    application took almost twice what it needs."""
    objects: list[Child] = []
    for _ in range(20_000):
        child = Child("same", 1)
        child.extra = child.other = None
        objects.append(child)
    data = _dumps(objects)
    _loads(data)  # what the first load of a class leaves
    tracemalloc.start()
    try:
        loaded = _loads(data)
        needed, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert len(loaded) == len(objects)
    # The list of the objects and the unpickler's table of them are 8 octets each per object.
    assert peak - needed < 40 * len(objects)


def test_objects_that_refer_to_each_other_come_back() -> None:
    """Objects with slots only are made before their values: they can be in a cycle."""
    parent = Child("parent", 1)
    child = Child("child", 2)
    parent.other, child.other = [child], parent
    loaded = _round_trip(parent)
    assert loaded.other[0].other is loaded


def test_an_object_that_is_a_key_is_whole_when_it_is_hashed() -> None:
    key = Key("a")
    loaded = _round_trip([{key: 1}, {Key("b")}, key])
    assert loaded[0] == {Key("a"): 1}
    assert loaded[1] == {Key("b")}
    assert next(iter(loaded[0])) is loaded[2]


def test_a_deep_chain_of_objects_is_written_and_read() -> None:
    first = item = Child("0", 0)
    for i in range(1, 5000):
        item.other = Child(str(i), i)
        item = item.other
    item.other = None
    loaded = _round_trip(first)
    for i in range(5000):
        assert loaded.secret() == i
        loaded = loaded.other
    assert loaded is None


@pytest.mark.parametrize("cut", [0.3, 0.9, 0.999])
def test_an_entry_that_ends_too_early_is_not_read(cut: float) -> None:
    data = _dumps([Child(str(i), i) for i in range(3000)])
    with pytest.raises((EOFError, pickle.UnpicklingError)):
        _loads(data[: int(len(data) * cut)])


def test_a_damaged_entry_is_refused_before_anything_is_made_of_it(
    tmp_path: Path,
) -> None:
    """Any changed octet. One that shifts the values of the objects could else give other
    objects, or set the attributes of a class instead of its objects."""
    xml = (_FIXTURES / "fan_coil_application.xml").read_bytes()
    version = detect_version(xml)
    knx = parse_cache.cached_to_ir(xml, version, tmp_path)
    (entry,) = tmp_path.glob("ir_*.pkl")
    whole = entry.read_bytes()
    for at in range(0, len(whole), 97):
        damaged = bytearray(whole)
        damaged[at] ^= 0x58
        with pytest.raises(pickle.UnpicklingError):
            _loads(bytes(damaged))
    entry.write_bytes(whole[:9000] + b"\0" + whole[9001:])
    assert parse_cache.cached_to_ir(xml, version, tmp_path) == knx
    assert entry.read_bytes() == whole  # written again


def test_an_entry_of_an_earlier_editor_is_read(tmp_path: Path) -> None:
    """It holds one pickle of the whole parse."""
    xml = (_FIXTURES / "fan_coil_application.xml").read_bytes()
    version = detect_version(xml)
    knx = parse_cache.cached_to_ir(xml, version, tmp_path)
    (entry,) = tmp_path.glob("ir_*.pkl")
    entry.write_bytes(pickle.dumps(knx))
    hit = parse_cache.CacheReference(entry, version, len(xml)).load()
    assert hit is not None and hit.knx == knx


def test_the_function_that_makes_the_objects_is_written_once_per_layout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An application has hundreds of thousands of objects of a few classes."""
    made: list[tuple[str, ...]] = []
    maker = parse_cache._maker  # pyright: ignore[reportPrivateUsage]

    def record(cls: type[Any], slots: tuple[str, ...], names: tuple[str, ...]) -> Any:
        made.append(names)
        return maker(cls, slots, names)

    monkeypatch.setattr(parse_cache, "_maker", record)
    loaded = _round_trip([Base(str(i), i) for i in range(500)] + [Loose(1), Loose(2)])
    assert made == [("value",)]  # those with slots only are filled in rows
    assert [item.secret() for item in loaded[:500]] == list(range(500))


def test_attribute_names_are_never_code() -> None:
    """An instance can have any text as the name of an attribute."""
    loose = Loose(1)
    name = "x): import os #\n"
    vars(loose)[name] = 2
    vars(loose)["obj"] = 3
    loaded = _round_trip(loose)
    assert vars(loaded) == {"value": 1, name: 2, "obj": 3}


def test_an_entry_with_too_few_values_is_not_read() -> None:
    layout = parse_cache._layout(Loose, (), ("value", "other"))  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(TypeError):
        parse_cache._restore(layout, 1)  # pyright: ignore[reportPrivateUsage]


def test_objects_of_a_class_and_its_subclass_come_back_as_their_classes() -> None:
    loaded = _round_trip([Base("base", 1), Child("child", 2), Base("again", 3)])
    assert [type(item) for item in loaded] == [Base, Child, Base]
    assert [item.name for item in loaded] == ["base", "child", "again"]


def test_attributes_in_a_dict_and_in_slots_beside_it_come_back() -> None:
    mixed = Mixed([1])
    mixed.slot = "slot"
    loose = Loose({"key": mixed})
    loose.added = "later"  # pyright: ignore[reportAttributeAccessIssue]
    data = _dumps([loose, Loose(None), Mixed(2)])
    assert "BUILD" not in _opcodes(data)

    first, second, third = _loads(data)
    assert type(first) is Loose and vars(first).keys() == {"value", "added"}
    assert first.added == "later"
    inner = first.value["key"]
    assert type(inner) is Mixed
    assert (inner.value, inner.slot) == ([1], "slot")
    assert second.value is None
    assert third.value == 2 and not hasattr(third, "slot")


def test_an_object_referenced_twice_is_one_object_after_loading() -> None:
    shared = Child("shared", 1)
    first = Child("first", 2)
    first.other = shared
    second = Loose(shared)
    loaded = _round_trip([first, second, shared])
    assert loaded[0].other is loaded[1].value is loaded[2]


def test_an_entry_with_reference_cycles_is_written_as_pickle_does(
    tmp_path: Path,
) -> None:
    """An object in a cycle would need itself before it is made from its values."""
    child = Child("child", 1)
    loose = Loose(child)
    child.other = loose
    loose.me = loose  # pyright: ignore[reportAttributeAccessIssue]
    with pytest.raises(RecursionError):
        _dumps([child, loose])
    entry = tmp_path / "entry.pkl"
    parse_cache._write_entry(entry, [child, loose])  # pyright: ignore[reportPrivateUsage]
    assert not list(tmp_path.glob("*.tmp"))
    loaded = _loads(entry.read_bytes())
    assert loaded[0].other is loaded[1]
    assert loaded[1].value is loaded[0]
    assert loaded[1].me is loaded[1]


def test_enums_and_own_reductions_are_written_as_pickle_does() -> None:
    Reduced.reduced = 0
    stated = Stated()
    stated.value = 5
    loaded = _round_trip([Colour.RED, Reduced(3), stated])
    assert loaded[0] is Colour.RED
    assert Reduced.reduced == 1 and loaded[1].value == 3
    assert loaded[2].value == (5, True)
    for cls in (Colour, Reduced, Stated):
        assert parse_cache._compact_class(cls) is None  # pyright: ignore[reportPrivateUsage]


def test_classes_of_other_packages_are_written_as_pickle_does(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(parse_cache, "_PACKAGES", ("xknxeditor.",))
    assert parse_cache._compact_class(Base) is None  # pyright: ignore[reportPrivateUsage]
    assert "BUILD" in _opcodes(_dumps(Child("child", 1)))


def test_a_class_whose_slots_changed_is_not_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Values must not go into other slots, nor a new slot stay without a value: such a pickle
    is not read (the cache parses again)."""
    data = _dumps(Child("child", 1))
    monkeypatch.setitem(parse_cache._slots, Child, ("name", "added"))  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(pickle.UnpicklingError, match="Child has changed"):
        _loads(data)


def test_an_entry_written_with_other_slots_is_parsed_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    xml = (_FIXTURES / "fan_coil_application.xml").read_bytes()
    version = detect_version(xml)
    knx = parse_cache.cached_to_ir(xml, version, tmp_path)
    parsed: list[bytes] = []

    def parse(xml_bytes: bytes, version: str) -> object:
        parsed.append(xml_bytes)
        return to_ir(xml_bytes, version)

    monkeypatch.setattr(parse_cache, "to_ir", parse)
    assert parse_cache.cached_to_ir(xml, version, tmp_path) == knx
    assert not parsed
    monkeypatch.setitem(parse_cache._slots, Knx, ("project",))  # pyright: ignore[reportPrivateUsage]
    assert parse_cache.cached_to_ir(xml, version, tmp_path) == knx
    assert parsed == [xml]


def _texts(root: object) -> Iterator[str]:
    """The texts in the slots of the objects reachable from ``root``."""
    seen: set[int] = set()
    stack: list[Any] = [root]
    while stack:
        item = stack.pop()
        if id(item) in seen or isinstance(item, (str, int, float, bytes, Enum)):
            continue
        seen.add(id(item))
        if isinstance(item, list):
            stack.extend(item)
            continue
        for name in parse_cache._slot_names(type(item)):  # pyright: ignore[reportPrivateUsage]
            value = getattr(item, name, None)
            if isinstance(value, str):
                yield value
            else:
                stack.append(value)


def test_equal_texts_are_one_object_after_the_conversion_and_the_cache(
    tmp_path: Path,
) -> None:
    xml = (_FIXTURES / "fan_coil_application.xml").read_bytes()
    version = detect_version(xml)
    parsed = list(_texts(to_ir(xml, version)))
    assert len(parsed) > len(set(parsed))  # the application repeats texts
    assert len({id(text) for text in parsed}) == len(set(parsed))

    parse_cache.cached_to_ir(xml, version, tmp_path)
    cached = list(_texts(parse_cache.cached_to_ir(xml, version, tmp_path)))
    assert cached == parsed
    assert len({id(text) for text in cached}) == len(set(cached))


def _same_graph(first: object, second: object) -> None:
    """``first`` and ``second`` are graphs of the same types and values, with the same objects
    shared."""
    pairs: dict[int, int] = {}
    stack: list[tuple[Any, Any, str]] = [(first, second, "root")]
    while stack:
        a, b, where = stack.pop()
        assert type(a) is type(b), where
        if a is None or isinstance(
            a, (str, int, float, bytes, Enum, frozenset, set, type)
        ):
            assert a == b, where
            continue
        assert pairs.setdefault(id(a), id(b)) == id(b), f"sharing differs at {where}"
        if isinstance(a, (list, tuple)):
            stack.extend((x, y, f"{where}[]") for x, y in zip(a, b, strict=True))
        elif isinstance(a, dict):
            assert list(a) == list(b), where
            stack.extend((a[key], b[key], f"{where}[{key!r}]") for key in a)
        else:
            for name in parse_cache._slot_names(type(a)):  # pyright: ignore[reportPrivateUsage]
                assert hasattr(a, name) == hasattr(b, name), f"{where}.{name}"
                if hasattr(a, name):
                    stack.append(
                        (getattr(a, name), getattr(b, name), f"{where}.{name}")
                    )
            if hasattr(a, "__dict__"):
                stack.append((vars(a), vars(b), f"{where}.__dict__"))


@pytest.fixture
def tree_code() -> Iterator[None]:
    parse_cache.set_tree_code("compact test")
    try:
        yield
    finally:
        parse_cache.set_tree_code(None)


def _ui(app: Application) -> tuple[object, ...]:
    program, tree = app.resolved()
    ui = DynamicUI(program, tree_builder=tree)
    return (
        ui.ui(),
        ui.active_parameter_ref_ids(),
        ui.active_parameter_driven_com_object_ref_ids(),
        ui.instantiated_com_object_ref_ids(),
        ui.encode_to_memory(),
    )


@pytest.mark.usefixtures("tree_code")
@pytest.mark.parametrize("xml_path", _APPLICATIONS, ids=lambda path: path.stem)
def test_an_application_from_the_cache_is_the_parsed_one(
    tmp_path: Path, xml_path: Path
) -> None:
    """Parsed, cached with its trees and read back: the same IR and trees as a parse without
    the cache, and the same user interface, group objects and memory."""
    xml = xml_path.read_bytes()
    match = re.search(rb'RefId="(M-[0-9A-F]{4})"', xml)
    manufacturer = match.group(1).decode() if match else "M-00FA"
    parse_application_xml(xml, manufacturer, cache_dir=tmp_path)  # parsed, trees stored
    (entry,) = tmp_path.glob("ir_*.pkl")
    knx, code, trees = _loads(entry.read_bytes())
    assert code == "compact test"

    fresh = to_ir(xml, detect_version(xml))
    _same_graph(knx, fresh)
    assert knx == fresh
    assert trees.keys() == {program.id for program in _programs(fresh)}
    # The trees as pickle writes them (they hold ids of objects of the process that built
    # them, as keys only).
    built = (
        fresh,
        {program.id: DynamicTreeBuilder(program) for program in _programs(fresh)},
    )
    _same_graph(_round_trip(built), pickle.loads(pickle.dumps(built)))

    cached = parse_application_xml(xml, manufacturer, cache_dir=tmp_path)
    uncached = parse_application_xml(xml, manufacturer)
    assert [_ui(app) for app in cached] == [_ui(app) for app in uncached]


def _programs(knx: Any) -> Iterator[Any]:
    for manufacturer in knx.manufacturer_data.manufacturer:
        if manufacturer.application_programs is not None:
            yield from manufacturer.application_programs.application_program


def test_an_entry_that_cannot_be_written_leaves_no_file(tmp_path: Path) -> None:
    with pytest.raises(TypeError):
        parse_cache._write_entry(tmp_path / "entry.pkl", (i for i in "a"))  # pyright: ignore[reportPrivateUsage]
    assert not list(tmp_path.iterdir())
