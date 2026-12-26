"""The names of products in other languages: kept by an import, read once from the files of an
older catalog, and gone with their product."""

from __future__ import annotations

import io
import logging
import os
import sqlite3
import zipfile
from collections.abc import Mapping
from pathlib import Path

import pytest

from xknxeditor.catalog import CatalogService, ProductSummary
from xknxeditor.catalog.core.translated_names import name_in, names_of

_FIXTURE = (
    Path(__file__).parents[3]
    / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)
_HW = "M-0008_H-8.20.2F.2F.205192.2000-0-O000A"
_PRODUCT = f"{_HW}_P-5192.2000"
_PROGRAM = f"{_HW}_HP-7072-21-5CC3-O000A"
_ITEM = f"{_PROGRAM}_CI-5192.2000-1"
_MAIN = "Button interface, 2-gang Komfort"
_DB = "cat.xknxcatalog"


def _languages(ref: str, attribute: str, names: Mapping[str, str]) -> bytes:
    return "".join(
        f'<Language Identifier="{code}"><TranslationUnit RefId="{ref}">'
        f'<TranslationElement RefId="{ref}">'
        f'<Translation AttributeName="Other" Text="Not a name" />'
        f'<Translation AttributeName="{attribute}" Text="{name}" />'
        "</TranslationElement></TranslationUnit></Language>"
        for code, name in names.items()
    ).encode()


def _product_file(
    product: Mapping[str, str] | None = None,
    item: Mapping[str, str] | None = None,
    *,
    catalog: bool = True,
) -> bytes:
    """The test product with translations of its text and of the name of its catalog item, or
    with neither catalog items nor their names, as a project has it."""
    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(_FIXTURE) as src,
        zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out,
    ):
        for name in src.namelist():
            data = src.read(name)
            if name.endswith("/Hardware.xml"):
                added = _languages(_PRODUCT, "Text", product or {})
                data = data.replace(b"</Languages>", added + b"</Languages>")
            elif name.endswith("/Catalog.xml"):
                if not catalog:
                    continue
                added = _languages(_ITEM, "Name", item or {})
                data = data.replace(b"</Languages>", added + b"</Languages>")
            out.writestr(name, data)
    return buffer.getvalue()


@pytest.fixture
def svc(tmp_path: Path) -> CatalogService:
    return CatalogService(tmp_path / _DB)


def _listed(svc: CatalogService) -> ProductSummary:
    (product,) = svc.list_products()
    return product


def _forget_names(tmp_path: Path) -> None:
    """Leave the catalog as a version of the editor that keeps no names has made it."""
    with sqlite3.connect(tmp_path / _DB) as db:
        db.execute("DROP TABLE translated_names")
        db.execute("DELETE FROM catalog_markers WHERE name LIKE 'names-read:%'")


def test_a_product_is_shown_in_the_language_asked_for(svc: CatalogService) -> None:
    svc.import_knxprod(
        _product_file({"de-DE": "Tasterschnittstelle", "fr": "Poussoir"})
    )
    product = _listed(svc)
    assert (product.name, product.main_name) == (_MAIN, _MAIN)
    assert product.translations == {"de-de": "Tasterschnittstelle", "fr": "Poussoir"}
    german = product.in_language("de-DE")
    assert (german.name, german.main_name) == ("Tasterschnittstelle", _MAIN)
    assert german.order_number == product.order_number
    # Another region of the language.
    assert product.in_language("de-AT").name == "Tasterschnittstelle"
    assert product.in_language("fr-FR").name == "Poussoir"
    # The first language of several it has.
    assert product.in_language("es-ES,fr-FR").name == "Poussoir"
    # One it has not, also when it was shown in another before.
    assert german.in_language("es-ES").name == _MAIN
    assert product.in_language("es-ES") is product


def test_the_name_of_the_catalog_item_counts_where_the_product_has_none(
    svc: CatalogService,
) -> None:
    """A device is named with the text of the product, so the list names it so too."""
    svc.import_knxprod(
        _product_file({"de-DE": "Text"}, {"de-DE": "Eintrag", "fr-FR": "Article"})
    )
    product = _listed(svc)
    assert product.in_language("de-DE").name == "Text"
    assert product.in_language("de-CH").name == "Text"
    assert product.in_language("fr-FR").name == "Article"


def test_the_language_it_is_written_in_is_the_main_name(svc: CatalogService) -> None:
    """The product data of the test product repeats its English texts as a translation."""
    svc.import_knxprod(_product_file({"en-GB": "Push button"}))
    assert _listed(svc).translations == {}


def test_the_products_of_a_project_have_their_names(svc: CatalogService) -> None:
    svc.import_knxprod(
        _product_file({"de-DE": "Tasterschnittstelle"}, catalog=False),
        require_catalog=False,
    )
    product = _listed(svc)
    assert product.main_name == _MAIN
    assert product.in_language("de-DE").name == "Tasterschnittstelle"


def test_products_found_by_what_a_device_tells_have_their_names(
    svc: CatalogService,
) -> None:
    svc.import_knxprod(_product_file({"de-DE": "Tasterschnittstelle"}))
    (found,) = svc.find_products_for_application(
        manufacturer_id="M-0008", application_number=0x7072
    )
    assert (found.name, found.main_name) == (_MAIN, _MAIN)
    assert found.in_language("de-DE").name == "Tasterschnittstelle"


def test_the_products_of_a_file_have_their_names(
    svc: CatalogService, tmp_path: Path
) -> None:
    """Also one that no list of the catalog has (see products_for_versions)."""
    content = _product_file({"de-DE": "Tasterschnittstelle"})
    svc.import_knxprod(content)
    with sqlite3.connect(tmp_path / _DB) as db:
        db.execute("DELETE FROM catalog_section_products")
    assert svc.list_products() == []
    (product,) = svc.products_for_archive(content)
    assert product.main_name == _MAIN
    assert product.in_language("de-DE").name == "Tasterschnittstelle"


def test_an_older_catalog_gets_the_names_once(
    svc: CatalogService, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = svc.import_knxprod(_product_file({"de-DE": "Taster"}, {"fr-FR": "Article"}))
    before = _listed(svc)
    svc.close()
    _forget_names(tmp_path)

    svc = CatalogService(tmp_path / _DB)
    assert _listed(svc).translations == {}
    svc.tidy_store()
    assert _listed(svc) == before
    assert before.translations == {"de-de": "Taster", "fr-fr": "Article"}

    # Not again: the file is not even opened.
    path.write_bytes(b"broken")
    with caplog.at_level(logging.WARNING):
        svc.tidy_store()
    assert "names of a stored file" not in caplog.text
    assert _listed(svc) == before


def test_an_import_needs_no_reading_afterwards(
    svc: CatalogService, tmp_path: Path
) -> None:
    svc.import_knxprod(_product_file({"de-DE": "Taster"}))
    with sqlite3.connect(tmp_path / _DB) as db:
        db.execute("DELETE FROM translated_names")
    svc.tidy_store()
    assert _listed(svc).translations == {}


@pytest.mark.parametrize("missing", [False, True])
def test_a_file_that_cannot_be_read_does_not_stop_the_others(
    svc: CatalogService, tmp_path: Path, missing: bool
) -> None:
    """A broken file is not tried again; a missing one is, as it may come back."""
    content = _product_file({"de-DE": "Taster"})
    path = svc.import_knxprod(content)
    other = tmp_path / "knxprod" / f"{'0' * 64}.knxprod"
    with sqlite3.connect(tmp_path / _DB) as db:
        db.execute(
            "INSERT INTO hardware_programs (id, hardware_id, knxprod_path)"
            " VALUES ('other', ?, ?)",
            (_HW, str(other)),
        )
    _forget_names(tmp_path)
    if not missing:
        other.write_bytes(b"broken")
    svc.close()

    svc = CatalogService(tmp_path / _DB)
    svc.tidy_store()
    assert _listed(svc).translations == {"de-de": "Taster"}
    with sqlite3.connect(tmp_path / _DB) as db:
        marked = db.execute(
            "SELECT name FROM catalog_markers WHERE name LIKE 'names-read:%'"
        ).fetchall()
    read = {path.name} if missing else {path.name, other.name}
    assert {name.removeprefix("names-read:") for (name,) in marked} == read


def test_of_two_files_the_later_import_names_the_product(
    svc: CatalogService, tmp_path: Path
) -> None:
    """The same, whether the names are kept by the imports or read from the files later. The
    languages only the first file has stay."""
    first = svc.import_knxprod(_product_file({"de-DE": "Alt", "fr-FR": "Poussoir"}))
    # Another hardware program of the same product, so that both files stay in use.
    with sqlite3.connect(tmp_path / _DB) as db:
        db.execute("PRAGMA foreign_keys=OFF")
        for table, column in (
            ("hardware_programs", "id"),
            ("catalog_section_products", "hardware_program_id"),
            ("hardware_program_medium_types", "hardware_program_id"),
        ):
            db.execute(f"UPDATE {table} SET {column} = 'older'")
    second = svc.import_knxprod(_product_file({"de-DE": "Neu"}))
    assert first != second
    names = {"de-de": "Neu", "fr-fr": "Poussoir"}
    assert _listed(svc).translations == names
    svc.close()

    _forget_names(tmp_path)
    os.utime(first, (1, 1))
    svc = CatalogService(tmp_path / _DB)
    svc.tidy_store()
    assert _listed(svc).translations == names


def test_the_names_go_with_their_product(svc: CatalogService, tmp_path: Path) -> None:
    content = _product_file({"de-DE": "Taster"}, {"fr-FR": "Article"})
    svc.import_knxprod(content)
    assert svc.delete_product(_PRODUCT) is not None
    with sqlite3.connect(tmp_path / _DB) as db:
        assert db.execute("SELECT * FROM translated_names").fetchall() == []
    # The note that the deleted file was read goes too: an older editor may import it again.
    svc.tidy_store()
    with sqlite3.connect(tmp_path / _DB) as db:
        markers = {name for (name,) in db.execute("SELECT name FROM catalog_markers")}
    assert not any(name.startswith("names-read:") for name in markers)
    svc.import_knxprod(content)
    assert _listed(svc).in_language("de-DE").name == "Taster"


def test_choosing_a_name() -> None:
    names = {"de-at": "Österreich", "de-de": "Deutschland", "fr": ""}
    assert name_in(names, "de-DE") == "Deutschland"
    assert name_in(names, "de-CH") == "Österreich"  # the first of the file
    assert name_in(names, "de") == "Österreich"
    assert name_in(names, "fr-FR") is None
    assert name_in({}, "de-DE") is None
    assert names_of(None, None) == {}
    assert names_of({"de-at": "a"}, {"de-de": "b", "it": "c"}) == {
        "de-at": "a",
        "it": "c",
    }
