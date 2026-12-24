"""Carel variable files: ``.2cf`` (the variables of a controller) and ``.2ct`` next to it (the
translations of their descriptions)."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from pathlib import Path

from xknxeditor.vendor.carel.blob import Language, Languages, Translation, Variable

NOT_DEFINED = "--not defined--"

# Crosstable choices offered for a file with GENERATOR "1": addresses of integer variables
# (type 3) in first..last are moved by offset. The texts name the address ranges.
CROSSTABLES: tuple[tuple[int, int, int, str], ...] = (
    (1, 127, 128, "D:1-199;A:1-127;I:1-127 -> D:1-199;A:1-127;I:129-255"),
    (1, 207, 208, "D:1-207;A:1-207;I:1-207 -> D:1-207;A:1-207;I:209-415"),
    (1, 5000, 5001, "D:1-2048;A:1-5000;I:1-5000 -> D:1-2048;A:1-5000;I:5002-10001"),
    (1, 10000, 128, "D:1-2048;A:1-127;I:1-10000 -> D:1-2048;A:1-127;I:129-10128"),
    (1, 10000, 5001, "D:1-2048;A:1-5000;I:1-10000 -> D:1-2048;A:1-5000;I:5002-15001"),
)


@dataclass(frozen=True)
class VariableFile:
    generator: str
    variables: tuple[Variable, ...]

    @property
    def asks_crosstable(self) -> bool:
        return self.generator.strip() == "1"


def _root(data: bytes, name: str, kind: str) -> ET.Element:
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, LookupError) as exc:
        raise ValueError(f"The {kind} file is not valid XML: {exc}") from exc
    if root.tag != name:
        raise ValueError(f"The {kind} file has no {name} root element")
    return root


def _int(element: ET.Element, name: str) -> int:
    text = element.get(name)
    if text is None:
        return 0
    try:
        value = int(text.strip())
    except ValueError as exc:
        raise ValueError(f"{name}={text!r} is not a whole number") from exc
    if not -(2**31) <= value < 2**31:  # what the device's binary data can hold
        raise ValueError(f"{name}={text!r} is too large")
    return value


def parse_2cf(data: bytes) -> VariableFile:
    root = _root(data, "FILE_2CF", ".2cf")
    header = root.find("HEADER")
    variables = tuple(
        Variable(
            mnemonic=v.get("VAR_MNEMONIC_NAME", ""),
            description_key=v.get("LANGUAGE_DESCRIPTION_KEY", ""),
            var_type=_int(v, "VAR_TYPE"),
            index=_int(v, "VAR_INDEX"),
            index_write=_int(v, "VAR_INDEX_WRITE"),
            dimension=_int(v, "VAR_DIMENSION"),
            length=_int(v, "VAR_LENGTH"),
            bit_position=_int(v, "VAR_BIT_POSITION"),
            signed=_int(v, "SIGNED_UNSIGNED"),
            rw=_int(v, "VAR_RW"),
            unit=_int(v, "VAR_UNIT"),
            visibility=v.get("VAR_VISIBILITY", ""),
        )
        for v in root.findall("SV_VARIABLES/SV_VARIABLE")
    )
    return VariableFile(
        header.get("GENERATOR", "") if header is not None else "", variables
    )


def parse_2ct(data: bytes) -> Languages:
    root = _root(data, "FILE_2CT", ".2ct")
    definition = root.find("LANGUAGES_DEFINITION")
    if definition is None:
        return Languages()
    languages: list[Language] = []
    for language in definition.findall("LANGUAGES/LANGUAGE"):
        keys: list[Translation] = []
        for key in language.findall(
            "LANGUAGE_DESCRIPTION_KEYS/LANGUAGE_DESCRIPTION_KEY"
        ):
            translation = key.find("TRANSLATIONS/TRANSLATION")
            keys.append(
                Translation(
                    key.get("NAME", ""),
                    translation.get("DESCRIPTION", "")
                    if translation is not None
                    else "",
                    translation.get("LONG_DESCRIPTION", "")
                    if translation is not None
                    else "",
                )
            )
        languages.append(Language(language.get("ISO_NAME", ""), tuple(keys)))
    return Languages(definition.get("ISO_NAME_DEFAULT", ""), tuple(languages))


def apply_crosstable(
    variables: tuple[Variable, ...], crosstable: int
) -> tuple[Variable, ...]:
    """The variables with the addresses of crosstable ``crosstable`` (1..5)."""
    first, last, offset, _text = CROSSTABLES[crosstable - 1]

    def moved(address: int) -> int:
        return address + offset if first <= address <= last else address

    return tuple(
        replace(v, index=moved(v.index), index_write=moved(v.index_write))
        if v.var_type == 3
        else v
        for v in variables
    )


def referenced_only(languages: Languages, variables: tuple[Variable, ...]) -> Languages:
    """The languages without the keys no variable refers to."""
    used = {v.description_key for v in variables}
    return replace(
        languages,
        languages=tuple(
            replace(lang, keys=tuple(k for k in lang.keys if k.name in used))
            for lang in languages.languages
        ),
    )


def _find(language: Language, key: str) -> Translation | None:
    return language.by_name.get(key)


def _language(languages: Languages, iso_name: str) -> Language | None:
    return next(
        (lang for lang in languages.languages if lang.iso_name == iso_name), None
    )


def translation(languages: Languages, key: str, language: str) -> str:
    """The text of ``key`` in ``language`` (a two-letter code such as "DE"), else in English,
    else in any language; ``key + NOT_DEFINED`` without one."""
    if not languages.languages:
        return key + NOT_DEFINED
    english = _language(languages, "EN")
    chosen = _language(languages, language.upper()) or english or languages.languages[0]
    if found := _find(chosen, key):
        return found.text
    if english is None:
        return key + NOT_DEFINED
    if found := _find(english, key):
        return found.text
    for lang in languages.languages:
        if found := _find(lang, key):
            return found.text
    return key + NOT_DEFINED


def description(languages: Languages, variable: Variable, language: str) -> str:
    """The description the Add dialog shows for ``variable``: its translation, else its name."""
    text = translation(languages, variable.description_key, language)
    return variable.mnemonic if text == variable.description_key + NOT_DEFINED else text


def read_variable_files(paths: list[Path]) -> tuple[bytes, bytes | None]:
    """The variable file chosen and its translations: a ``.2ct`` chosen with it, else the one
    of the same name beside it (None without)."""
    variables = next((p for p in paths if p.suffix.lower() == ".2cf"), paths[0])
    translations = next((p for p in paths if p.suffix.lower() == ".2ct"), None)
    if translations is None:
        translations = next(
            (
                c
                for c in (variables.with_suffix(".2ct"), variables.with_suffix(".2CT"))
                if c.is_file()
            ),
            None,
        )
    return (
        variables.read_bytes(),
        translations.read_bytes() if translations is not None else None,
    )
