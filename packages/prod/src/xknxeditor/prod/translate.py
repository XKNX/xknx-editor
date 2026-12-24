"""Overlay KNX language translations onto a parsed application IR.

A ``.knxprod`` application XML carries its authoring-language text inline on each element and provides
per-language overrides under ``<Manufacturer><Languages><Language Identifier="de-DE">``. Each
``TranslationElement`` points (by ``RefId``) at an element ``Id`` and lists ``Translation`` entries
(``AttributeName`` -> localized ``Text``). :func:`apply_translations` writes the chosen language's
texts back onto the referenced IR objects in place, so the dynamic-UI parser yields localized labels
(parameter/tab/block names, com-object texts, enum captions, ...).

Finding the elements takes longer than reading the application from the parse cache, and a product
can come with many languages. The cache therefore keeps the texts apart from the IR, with the
elements found (see :func:`take_translations`).
"""

from __future__ import annotations

import dataclasses
import pickle
from array import array
from enum import Enum
from functools import cache
from types import NoneType, UnionType
from typing import (
    TYPE_CHECKING,
    Any,
    Protocol,
    Union,
    get_args,
    get_origin,
    get_type_hints,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from xknxeditor.namespaces.intermediate.knx import Knx
    from xknxeditor.namespaces.intermediate.language_data_t import LanguageData
    from xknxeditor.namespaces.intermediate.manufacturer_data_t_manufacturer import (
        ManufacturerDataManufacturer,
    )

# metadata["name"] (KNX PascalCase, e.g. "Text") -> python field name (e.g. "text"), cached per type.
_FIELD_MAP_CACHE: dict[type, dict[str, str]] = {}


def apply_translations(knx: Knx, language: str) -> None:
    """Overlay ``language``'s translations onto the application IR in place.

    ``language`` may be a full KNX identifier ("de-DE") or a prefix ("de"), or several in order of
    preference, comma separated ("sk-SK,cs-CZ"); the best matching ``<Language>`` block per
    manufacturer is used. A language the product is written in keeps its own texts, as does a
    product that has none of them."""
    md = knx.manufacturer_data
    if md is None:
        return
    for manufacturer in md.manufacturer:
        langs = manufacturer.languages
        if langs is None or not langs.language:
            continue
        chosen = _pick_language(
            langs.language, language, _default_language(manufacturer)
        )
        if chosen is None:
            continue
        index = _index_by_id(manufacturer)
        for target, field_name, text in _texts_of(chosen, index):
            setattr(target, field_name, text)


def _texts_of(
    language: LanguageData, index: dict[str, object]
) -> Iterator[tuple[object, str, str]]:
    """The elements of ``index`` that ``language`` translates, each with the name of the field
    and its text."""
    for unit in language.translation_unit:
        for element in unit.translation_element:
            target = index.get(element.ref_id)
            if target is None:
                continue
            field_map = _field_name_map(type(target))
            for translation in element.translation:
                field_name = field_map.get(translation.attribute_name)
                if field_name is not None:
                    yield target, field_name, translation.text


class KeptLanguage:
    """The texts of one language: per field name, the numbers of the elements in
    :attr:`KeptTranslations.elements` and their texts, pickled, so a language that is not shown
    costs next to nothing."""

    __slots__ = ("identifier", "texts")

    def __init__(self, identifier: str, texts: bytes) -> None:
        self.identifier = identifier
        self.texts = texts


class KeptTranslations:
    """The translations of one manufacturer in an application IR, taken out of it."""

    __slots__ = ("default", "elements", "languages")

    def __init__(self, manufacturer: ManufacturerDataManufacturer) -> None:
        self.default = _default_language(manufacturer)
        # Every element that any of the languages translates.
        self.elements: list[object] = []
        self.languages: list[KeptLanguage] = []
        index = _index_by_id(manufacturer)
        numbers: dict[int, int] = {}
        for language in (
            manufacturer.languages.language if manufacturer.languages else ()
        ):
            fields: dict[str, tuple[array[int], list[str]]] = {}
            for target, name, text in _texts_of(language, index):
                number = numbers.setdefault(id(target), len(numbers))
                if number == len(self.elements):
                    self.elements.append(target)
                if name not in fields:
                    fields[name] = (array("I"), [])
                fields[name][0].append(number)
                fields[name][1].append(text)
            self.languages.append(
                KeptLanguage(
                    language.identifier, pickle.dumps(fields, pickle.HIGHEST_PROTOCOL)
                )
            )

    def apply(self, wanted: str) -> None:
        """What :func:`apply_translations` does with the language ``wanted``."""
        chosen = _pick_language(self.languages, wanted, self.default)
        if chosen is None:
            return
        fields: dict[str, tuple[array[int], list[str]]] = pickle.loads(chosen.texts)
        for name, (numbers, texts) in fields.items():
            for number, text in zip(numbers, texts, strict=True):
                setattr(self.elements[number], name, text)


def take_translations(knx: Knx) -> list[KeptTranslations]:
    """Take the translations out of an application IR."""
    kept: list[KeptTranslations] = []
    manufacturers = knx.manufacturer_data.manufacturer if knx.manufacturer_data else ()
    for manufacturer in manufacturers:
        if manufacturer.languages is not None and manufacturer.languages.language:
            kept.append(KeptTranslations(manufacturer))
            manufacturer.languages = None
    return kept


class _Language(Protocol):
    @property
    def identifier(self) -> str: ...


def _pick_language[L: _Language](
    languages: Sequence[L], wanted: str, default: str = ""
) -> L | None:
    """Best match for ``wanted``: the block of the first of its comma separated languages the
    product has. ``None`` when that first one is ``default``, the language the product is written
    in (its own texts are used then), or when the product has none of them."""
    for one in (w.strip() for w in wanted.split(",")):
        if default and _same_language(one, default):
            return None
        chosen = _pick_one(languages, one)
        if chosen is not None:
            return chosen
    return None


def _same_language(a: str, b: str) -> bool:
    return a.lower() == b.lower() or a.lower().split("-")[0] == b.lower().split("-")[0]


def _default_language(manufacturer: ManufacturerDataManufacturer) -> str:
    """The language a manufacturer's application program is written in ("" when not given)."""
    programs = manufacturer.application_programs
    if programs is None:
        return ""
    return next(
        (
            p.default_language
            for p in programs.application_program
            if p.default_language
        ),
        "",
    )


def _pick_one[L: _Language](languages: Sequence[L], wanted: str) -> L | None:
    """Best match for ``wanted``: exact identifier, else the same language in another region or
    without one ("de-DE" -> "de", "de-AT"; "de" -> "de-DE")."""
    wanted_l = wanted.lower()
    exact = next(
        (lang for lang in languages if lang.identifier.lower() == wanted_l), None
    )
    if exact is not None:
        return exact
    base = wanted_l.split("-")[0]
    return next(
        (lang for lang in languages if lang.identifier.lower().split("-")[0] == base),
        None,
    )


def _index_by_id(root: Any) -> dict[str, object]:
    """Index every dataclass object under ``root`` that has a non-empty string ``id`` attribute."""
    index: dict[str, object] = {}
    stack: list[object] = [root]
    seen: set[int] = set()
    while stack:
        obj = stack.pop()
        names = _record_fields(type(obj))
        if names is None or id(obj) in seen:
            continue
        seen.add(id(obj))
        oid = getattr(obj, "id", None)
        if isinstance(oid, str) and oid:
            index.setdefault(oid, obj)
        for name in names:
            value: Any = getattr(obj, name)
            if isinstance(value, list):
                stack.extend(value)  # pyright: ignore[reportUnknownArgumentType]
            elif value is not None:
                stack.append(value)
    return index


@cache
def _record_fields(cls: type) -> tuple[str, ...] | None:
    """The fields of the dataclass ``cls`` that can hold a record or a list of records, None when
    it is no dataclass. Most fields hold a text, a number or an enum only."""
    if not dataclasses.is_dataclass(cls):
        return None
    names = tuple(f.name for f in dataclasses.fields(cls))
    try:
        hints = get_type_hints(cls)
    except Exception:  # an annotation that cannot be resolved: look at every field
        return names
    return tuple(name for name in names if not _free_of_records(hints[name]))


def _free_of_records(annotation: Any) -> bool:
    """Whether a field of this type surely holds no record; False when in doubt."""
    if get_origin(annotation) in (Union, UnionType, list):
        args = get_args(annotation)  # none for a bare List
        return bool(args) and all(map(_free_of_records, args))
    return (
        isinstance(annotation, type)
        and issubclass(annotation, (str, int, float, bytes, Enum, NoneType))
        and not dataclasses.is_dataclass(annotation)
    )


def _field_name_map(cls: type) -> dict[str, str]:
    cached = _FIELD_MAP_CACHE.get(cls)
    if cached is not None:
        return cached
    mapping: dict[str, str] = {}
    for f in dataclasses.fields(cls):
        meta_name = f.metadata.get("name")
        if isinstance(meta_name, str):
            mapping[meta_name] = f.name
    _FIELD_MAP_CACHE[cls] = mapping
    return mapping
