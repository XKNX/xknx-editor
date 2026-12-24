"""Tests for the KNX language-translation overlay (:mod:`xknxeditor.prod.translate`)."""

import copy
import dataclasses
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, List  # noqa: UP035

import pytest

from xknxeditor.namespaces import detect_version
from xknxeditor.namespaces.intermediate.knx import Knx
from xknxeditor.namespaces.intermediate.language_data_t import LanguageData
from xknxeditor.namespaces.intermediate.manufacturer_data_t_manufacturer import (
    ManufacturerDataManufacturer,
)
from xknxeditor.prod.archive import Archive
from xknxeditor.prod.data import to_ir
from xknxeditor.prod.translate import (
    _index_by_id,
    _pick_language,
    apply_translations,
    take_translations,
)

_FIXTURE = Path(__file__).parent / "fixtures" / "gira_2gang_button_interface.knxprod"


def _lang(identifier: str) -> LanguageData:
    return LanguageData(identifier=identifier, translation_unit=[])


def test_pick_language_exact_and_prefix() -> None:
    langs = [_lang("en-US"), _lang("de-DE"), _lang("fr-FR")]
    # Exact identifier wins.
    assert _pick_language(langs, "de-DE") is langs[1]
    # A bare language code matches its region variant.
    assert _pick_language(langs, "de") is langs[1]
    assert _pick_language(langs, "en") is langs[0]
    # No match -> None (caller leaves the inline default text).
    assert _pick_language(langs, "it") is None


def test_apply_translations_overlays_texts() -> None:
    with Archive(str(_FIXTURE)) as archive:
        mid = sorted(archive.manufacturer_ids)[0]
        _app_id, xml = next(iter(archive.get_application_xmls(mid).items()))

    version = detect_version(xml)
    knx = to_ir(xml, version)
    manufacturer = knx.manufacturer_data.manufacturer[0]  # type: ignore[union-attr]

    # The fixture ships en-US; overlaying it must run cleanly and keep element texts populated.
    before = _index_by_id(manufacturer)
    apply_translations(knx, "en")
    after = _index_by_id(manufacturer)

    assert before.keys() == after.keys()
    assert any(getattr(obj, "text", None) for obj in after.values())


def test_apply_translations_unknown_language_is_noop() -> None:
    with Archive(str(_FIXTURE)) as archive:
        mid = sorted(archive.manufacturer_ids)[0]
        _app_id, xml = next(iter(archive.get_application_xmls(mid).items()))

    version = detect_version(xml)
    knx = to_ir(xml, version)
    texts_before = {
        k: getattr(v, "text", None)
        for k, v in _index_by_id(knx.manufacturer_data.manufacturer[0]).items()  # type: ignore[union-attr]
    }
    apply_translations(knx, "zz")  # no such language
    texts_after = {
        k: getattr(v, "text", None)
        for k, v in _index_by_id(knx.manufacturer_data.manufacturer[0]).items()  # type: ignore[union-attr]
    }
    assert texts_before == texts_after


def test_pick_language_follows_a_preference_list() -> None:
    langs = [_lang("en-US"), _lang("cs-CZ"), _lang("de")]
    # Slovak preferred, Czech next: the first one the product has.
    assert _pick_language(langs, "sk-SK,cs-CZ") is langs[1]
    assert _pick_language(langs, "sk-SK,it-IT") is None
    # A full identifier also finds the language without a region, or in another one.
    assert _pick_language(langs, "de-DE") is langs[2]
    assert _pick_language([_lang("es-MX")], "es-ES") is not None


def test_a_preferred_language_the_product_is_written_in_keeps_its_own_texts() -> None:
    langs = [_lang("de-DE"), _lang("fr-FR")]
    # Written in English, translated to German: English first means its own texts.
    assert _pick_language(langs, "en-US,de-DE", "en-US") is None
    # Slovak missing, English is the product's own language: its own texts again.
    assert _pick_language(langs, "sk-SK,en-US", "en-US") is None
    assert _pick_language(langs, "sk-SK,fr-FR", "en-US") is langs[1]


class _Colour(Enum):
    RED = "red"


@dataclass(kw_only=True)
class _Record:
    id: str | None = None


@dataclass(kw_only=True)
class _Child(_Record):
    text: str = ""


@dataclass(kw_only=True)
class _Tree(_Record):
    """A record with fields of every kind; ``_read`` names those that were looked at."""

    text: str = ""
    count: int | None = None
    colour: _Colour | str | None = None
    data: bytes | None = None
    words: list[str] = field(default_factory=list)
    child: _Record | None = None
    children: list[_Child] = field(default_factory=list)
    choice: list[_Child | _Record] = field(default_factory=list)

    def __getattribute__(self, name: str) -> Any:
        if not name.startswith("__"):
            _read.append(name)
        return super().__getattribute__(name)


_read: list[str] = []


def _index_of_every_field(root: object) -> dict[str, object]:
    """The index from a walk that looks at every field of every record."""
    index: dict[str, object] = {}
    stack = [root]
    seen: set[int] = set()
    while stack:
        obj = stack.pop()
        if not dataclasses.is_dataclass(obj) or isinstance(obj, type):
            continue
        if id(obj) in seen:
            continue
        seen.add(id(obj))
        oid = getattr(obj, "id", None)
        if isinstance(oid, str) and oid:
            index.setdefault(oid, obj)
        for f in dataclasses.fields(obj):
            value = getattr(obj, f.name)
            stack.extend(value if isinstance(value, list) else [value])
    return index


def _same(a: dict[str, object], b: dict[str, object]) -> bool:
    return list(a) == list(b) and all(a[key] is b[key] for key in a)


def test_index_looks_only_at_fields_that_can_hold_records() -> None:
    child, listed, chosen = _Child(id="c"), _Child(id="l"), _Record(id="o")
    tree = _Tree(id="t", words=["w"], child=child, children=[listed], choice=[chosen])
    _read.clear()

    index = _index_by_id(tree)

    assert set(_read) == {"id", "child", "children", "choice"}
    assert index == {"t": tree, "c": child, "l": listed, "o": chosen}


def test_index_of_an_application_is_that_of_every_field() -> None:
    with Archive(str(_FIXTURE)) as archive:
        mid = sorted(archive.manufacturer_ids)[0]
        _app_id, xml = next(iter(archive.get_application_xmls(mid).items()))
    knx = to_ir(xml, detect_version(xml))
    assert knx.manufacturer_data is not None
    manufacturer = knx.manufacturer_data.manufacturer[0]

    index = _index_by_id(manufacturer)

    assert len(index) > 20_000
    assert _same(index, _index_of_every_field(manufacturer))


def test_index_keeps_the_same_object_for_a_repeated_id() -> None:
    first, last = _Child(id="x", text="first"), _Child(id="x", text="last")
    # The walk takes the last field and the last item first.
    assert _index_by_id(_Tree(children=[first, last]))["x"] is last
    tree = _Tree(child=first, choice=[last])
    assert _index_by_id(tree)["x"] is last
    # A record two parents share stands once, where the walk meets it first.
    shared = _Tree(id="s", child=first)
    tree = _Tree(child=shared, children=[last], choice=[_Tree(id="p", child=shared)])
    _read.clear()
    index = _index_by_id(tree)
    assert _read.count("child") == 3  # the tree, "p" and, once, the shared one
    assert index == {"p": tree.choice[0], "s": shared, "x": first}
    assert _same(index, _index_of_every_field(tree))


@pytest.mark.parametrize(
    "annotation",
    [
        Any,
        object,
        "Missing",
        "Missing | None",
        list,
        List,  # noqa: UP006
        list[Any],
        list[str | _Record],
        str | _Record,
        str | list[_Record],
        tuple[str, ...],
        dict[str, str],
    ],
    ids=str,
)
def test_index_follows_a_field_that_is_not_clearly_free_of_records(
    annotation: Any,
) -> None:
    cls = dataclasses.make_dataclass("Holder", [("text", str), ("value", annotation)])
    record = _Record(id="r")
    assert _index_by_id(cls("", record)) == {"r": record}
    assert _index_by_id(cls("", ["", record])) == {"r": record}


def _fixture_ir(default: str) -> tuple[Knx, ManufacturerDataManufacturer]:
    """The fixture's application as if written in ``default``: its en-US texts are a
    translation then."""
    with Archive(str(_FIXTURE)) as archive:
        mid = sorted(archive.manufacturer_ids)[0]
        _app_id, xml = next(iter(archive.get_application_xmls(mid).items()))
    knx = to_ir(xml, detect_version(xml))
    assert knx.manufacturer_data is not None
    manufacturer = knx.manufacturer_data.manufacturer[0]
    assert manufacturer.application_programs is not None
    manufacturer.application_programs.application_program[0].default_language = default
    assert manufacturer.languages is not None
    (english,) = manufacturer.languages.language
    french = copy.deepcopy(english)
    french.identifier = "fr-FR"
    for unit in french.translation_unit:
        del unit.translation_element[::3]
        for element in unit.translation_element:
            for translation in element.translation:
                translation.text += " (fr)"
    # The last of two texts for the same field counts.
    again = copy.deepcopy(french.translation_unit[0].translation_element[0])
    again.translation[0].text = "last"
    french.translation_unit[-1].translation_element.append(again)
    manufacturer.languages.language.append(french)
    return knx, manufacturer


@pytest.mark.parametrize("wanted", ["en-US", "fr", "it-IT,fr-FR", "de-DE", "it-IT"])
def test_translations_taken_out_give_the_same_texts(wanted: str) -> None:
    knx, _ = _fixture_ir("de-DE")
    taken_from, manufacturer = _fixture_ir("de-DE")
    assert knx == taken_from
    apply_translations(knx, wanted)

    (translations,) = take_translations(taken_from)
    assert manufacturer.languages is None
    translations.apply(wanted)

    assert knx.manufacturer_data is not None
    expected = knx.manufacturer_data.manufacturer[0]
    expected.languages = None
    assert taken_from == knx


def test_an_ir_without_translations_has_none_to_take() -> None:
    knx, manufacturer = _fixture_ir("de-DE")
    manufacturer.languages = None
    assert take_translations(knx) == []
