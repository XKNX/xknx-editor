"""The parse cache keeps the evaluation trees of its programs, as the current code builds them: a
program loaded from it comes with its tree, which another code builds and stores again."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from pickle import loads
from typing import Any

import pytest

from xknxeditor.namespaces import detect_version
from xknxeditor.prod import parse_cache
from xknxeditor.prod.application import (
    Application,
    build_trees,
    parse_application_xml,
)
from xknxeditor.prod.data import to_ir
from xknxeditor.prod.parser_v2.activation import shown_parameters
from xknxeditor.prod.parser_v2.dynamic import DynamicTreeBuilder, DynamicUI
from xknxeditor.prod.parser_v2.ui.parameter import EnumWidget

_XML = (Path(__file__).parent / "fixtures" / "fan_coil_application.xml").read_bytes()
_MANUFACTURER = re.search(rb'RefId="(M-[0-9A-F]{4})"', _XML).group(1).decode()  # type: ignore[union-attr]


@pytest.fixture
def built(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """The programs a tree is built for, and the code the cache keeps the trees of."""
    ids: list[str] = []
    real = DynamicTreeBuilder.__init__

    def counted(self: DynamicTreeBuilder, app: Any) -> None:
        ids.append(app.id)
        real(self, app)

    monkeypatch.setattr(DynamicTreeBuilder, "__init__", counted)
    parse_cache.set_tree_code("code A")
    try:
        yield ids
    finally:
        parse_cache.set_tree_code(None)


def _load(cache: Path, language: str | None = None) -> Application:
    (app,) = parse_application_xml(_XML, _MANUFACTURER, language, cache_dir=cache)
    return app


def _entry(cache: Path) -> object:
    (path,) = cache.glob("ir_*.pkl")
    with path.open("rb") as file:
        return parse_cache._read_entry(file)  # pyright: ignore[reportPrivateUsage]


def test_a_program_comes_with_its_tree_from_the_cache(
    tmp_path: Path, built: list[str]
) -> None:
    first = _load(tmp_path)
    assert len(built) == 1
    stored = _entry(tmp_path)
    assert isinstance(stored, tuple) and stored[1] == "code A"
    again = _load(tmp_path)
    # Taken from the cache: no tree built, and none when it is used.
    program, tree = again.resolved()
    assert len(built) == 1
    first_program, first_tree = first.resolved()
    assert DynamicUI(program, tree_builder=tree).ui() == (
        DynamicUI(first_program, tree_builder=first_tree).ui()
    )


def test_a_new_entry_is_written_once_with_its_tree(
    tmp_path: Path, built: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    written: list[object] = []
    write = parse_cache._write_entry  # pyright: ignore[reportPrivateUsage]

    def counted(path: Path, entry: object) -> None:
        written.append(entry)
        write(path, entry)

    monkeypatch.setattr(parse_cache, "_write_entry", counted)
    _load(tmp_path)
    assert len(written) == len(built) == 1
    stored = _entry(tmp_path)
    assert isinstance(stored, tuple) and stored[1] == "code A"


def test_another_code_builds_the_tree_again(tmp_path: Path, built: list[str]) -> None:
    _load(tmp_path)
    parse_cache.set_tree_code("code B")
    _load(tmp_path)
    assert len(built) == 2
    stored = _entry(tmp_path)
    assert isinstance(stored, tuple) and stored[1] == "code B"
    _load(tmp_path)
    assert len(built) == 2


def test_an_entry_of_the_program_alone_gets_its_tree(
    tmp_path: Path, built: list[str]
) -> None:
    parse_cache.set_tree_code(None)
    _load(tmp_path)
    assert not built
    assert not isinstance(_entry(tmp_path), tuple)
    parse_cache.set_tree_code("code A")
    _load(tmp_path)
    _load(tmp_path)
    assert len(built) == 1
    assert isinstance(_entry(tmp_path), tuple)


def test_the_kept_tree_shows_the_language_asked_for(
    tmp_path: Path, built: list[str]
) -> None:
    xml = _XML.replace(
        b"</Manufacturer>",
        b"""<Languages><Language Identifier="de-DE">
          <TranslationUnit RefId="M-00FA_A-0007-01-0000">
            <TranslationElement RefId="M-00FA_A-0007-01-0000_PT-YN_EN-0">
              <Translation AttributeName="Text" Text="Nein"/>
            </TranslationElement>
          </TranslationUnit>
        </Language></Languages></Manufacturer>""",
    )
    (original,) = parse_application_xml(xml, _MANUFACTURER, cache_dir=tmp_path)
    (german,) = parse_application_xml(xml, _MANUFACTURER, "de-DE", cache_dir=tmp_path)
    assert (
        len(built) == 1
    )  # German uses the stored tree built from the untranslated IR.
    for app, label in [(original, "No"), (german, "Nein")]:
        ui = app.dynamic_ui()
        assert ui is not None
        params = {p.label: p for p in shown_parameters(ui.ui()).values()}
        widget = params["Fan Coil"].widget
        assert isinstance(widget, EnumWidget)
        assert [c.label for c in widget.choices] == [label, "Yes"]


def test_a_reloaded_application_keeps_the_tree_it_was_loaded_with(
    tmp_path: Path, built: list[str]
) -> None:
    loaded = _load(tmp_path)
    tree = loaded.resolved()[1]
    app = Application.unloaded(
        loaded.id, "Fan coil", "20", _MANUFACTURER, lambda: loaded
    )
    assert app.resolved()[1] is tree
    assert len(built) == 1


_TRANSLATED = _XML.replace(
    b"</Manufacturer>",
    b"""<Languages>
      <Language Identifier="de-DE">
        <TranslationUnit RefId="M-00FA_A-0007-01-0000">
          <TranslationElement RefId="M-00FA_A-0007-01-0000_PT-YN_EN-0">
            <Translation AttributeName="Text" Text="Nein"/>
          </TranslationElement>
        </TranslationUnit>
      </Language>
      <Language Identifier="fr-FR">
        <TranslationUnit RefId="M-00FA_A-0007-01-0000">
          <TranslationElement RefId="M-00FA_A-0007-01-0000_PT-YN_EN-1">
            <Translation AttributeName="Text" Text="Oui"/>
          </TranslationElement>
        </TranslationUnit>
      </Language>
    </Languages></Manufacturer>""",
)


def _choices(cache: Path | None, language: str | None) -> list[str]:
    (app,) = parse_application_xml(
        _TRANSLATED, _MANUFACTURER, language, cache_dir=cache
    )
    ui = app.dynamic_ui()
    assert ui is not None
    params = {p.label: p for p in shown_parameters(ui.ui()).values()}
    widget = params["Fan Coil"].widget
    assert isinstance(widget, EnumWidget)
    return [choice.label for choice in widget.choices]


_CHOICES = {
    None: ["No", "Yes"],
    "de-DE": ["Nein", "Yes"],
    "it-IT,fr": ["No", "Oui"],
    "en-US": ["No", "Yes"],
}


@pytest.mark.usefixtures("built")
@pytest.mark.parametrize("language", _CHOICES)
def test_translations_come_from_every_state_of_the_cache(
    tmp_path: Path, language: str | None
) -> None:
    expected = _CHOICES[language]
    assert _choices(None, language) == expected
    assert _choices(tmp_path, language) == expected  # parsed and stored
    assert _choices(tmp_path, language) == expected  # read
    parse_cache.set_tree_code("code B")  # the trees are built and stored again
    assert _choices(tmp_path, language) == expected
    assert _choices(tmp_path, language) == expected
    # Stored by an earlier editor, with the translations in the IR.
    (path,) = tmp_path.glob("ir_*.pkl")
    knx = to_ir(_TRANSLATED, detect_version(_TRANSLATED))
    parse_cache._write_entry(path, (knx, "code B", build_trees(knx)))  # pyright: ignore[reportPrivateUsage]
    assert _choices(tmp_path, language) == expected
    parse_cache.set_tree_code("code C")
    assert _choices(tmp_path, language) == expected
    assert _choices(tmp_path, language) == expected


@pytest.mark.usefixtures("built")
def test_the_texts_of_a_language_are_only_read_when_it_is_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _choices(tmp_path, None)
    read: list[str] = []

    def counted(data: bytes) -> object:
        read.append("texts")
        return loads(data)

    monkeypatch.setattr("pickle.loads", counted)
    _choices(tmp_path, None)
    _choices(tmp_path, "it-IT")
    assert read == []
    _choices(tmp_path, "fr-FR")
    assert read == ["texts"]
