"""The color variants of a device, which share a hardware program and come in a product file each:
every way to import tells the one that is new, and each can be exported."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest

from xknxeditor.app.plugins.catalog.export import ExportRefused, export_products
from xknxeditor.app.plugins.catalog.messages import S
from xknxeditor.app.plugins.catalog.product_files import product_files
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests._catalog_window import (
    BLACK,
    NEW,
    OLD,
    WHITE,
    Version,
    knxprod,
)
from xknxeditor.app.plugins.catalog.tests.project_products_support import (
    project_archive,
)
from xknxeditor.catalog import ProductSummary
from xknxeditor.proj.core.knxproj_signing import folder_map, verify_directory_signature
from xknxeditor.proj.core.product_data import unzip_members

ORDER_NUMBERS = {WHITE: "5192 00", BLACK: "5192 01"}
NAMES = {WHITE: "White", BLACK: "Black"}
ORDERS = [(WHITE, BLACK), (BLACK, WHITE)]


@pytest.fixture
def cat(tmp_path: Path) -> CatalogService:
    return CatalogService(tmp_path / "c.xknxcatalog")


def _versions(products: list[ProductSummary]) -> set[Version]:
    return {(p.product_ref_id, p.hardware2program_ref_id) for p in products}


def _by_window(cat: CatalogService, data: bytes) -> set[Version]:
    (file,) = product_files(data, "product.knxprod")
    return set(cat.import_knxprod_contents(file).new)


def _by_data(cat: CatalogService, data: bytes) -> set[Version]:
    return _versions(cat.import_knxprod_data(data))


def _by_download(cat: CatalogService, data: bytes) -> set[Version]:
    client = cat._online_client  # pyright: ignore[reportPrivateUsage]
    client.download_product = lambda *_args: data  # type: ignore[method-assign]
    return _versions(cat.download_online_products(["item"], ["en-US"]))


def _by_zip(cat: CatalogService, data: bytes) -> set[Version]:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as out:
        out.writestr("folder/one.knxprod", data)
    (file,) = product_files(buffer.getvalue(), "products.zip")
    assert file.in_zip
    return set(cat.import_knxprod_contents(file).new)


@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("load", [_by_window, _by_data, _by_download, _by_zip])
def test_an_import_tells_the_variant_that_is_new(
    cat: CatalogService,
    load: Callable[[CatalogService, bytes], set[Version]],
    order: tuple[str, str],
) -> None:
    for product in order:
        assert load(cat, knxprod((product, OLD))) == {(product, OLD)}
    for product in order:
        assert load(cat, knxprod((product, OLD))) == set()


@pytest.mark.parametrize("order", ORDERS)
def test_a_project_tells_the_variant_that_is_new(
    cat: CatalogService, order: tuple[str, str]
) -> None:
    for product in order:
        added = cat.import_project_archive(project_archive((product, OLD)))
        assert _versions(added) == {(product, OLD)}
    for product in order:
        assert cat.import_project_archive(project_archive((product, OLD))) == []


def _lists_both(data: bytes) -> bytes:
    """A product file of the white variant whose hardware has the black one too, without a
    catalog item."""
    both = zipfile.ZipFile(io.BytesIO(knxprod((WHITE, OLD), (BLACK, OLD))))
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(buffer, "w") as out:
        for name in src.namelist():
            source = both if name.endswith("/Hardware.xml") else src
            out.writestr(name, source.read(name))
    return buffer.getvalue()


def test_a_variant_known_only_from_the_hardware_is_new(cat: CatalogService) -> None:
    cat.import_knxprod_data(_lists_both(knxprod((WHITE, OLD))))
    assert _versions(cat.get_products()) == {(WHITE, OLD)}
    assert _by_data(cat, knxprod((BLACK, OLD))) == {(BLACK, OLD)}


def _converted(*versions: Version, programs: bool = True) -> bytes:
    """As a product database converts without catalog entries, maybe without its programs."""
    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(knxprod(*versions))) as src,
        zipfile.ZipFile(buffer, "w") as out,
    ):
        for name in src.namelist():
            if name.endswith("/Catalog.xml") or ("_A-7072-" in name and not programs):
                continue
            data = src.read(name)
            if name.endswith("/Hardware.xml"):
                data = data.replace(b'CreatedBy="CvNext"', b'CreatedBy="knxconv"', 1)
            out.writestr(name, data)
    return buffer.getvalue()


def test_a_variant_the_catalog_cannot_list_is_new_once(cat: CatalogService) -> None:
    """Without the application program its hardware program names."""
    for product in (WHITE, BLACK):
        data = _converted((product, OLD), programs=False)
        assert _by_data(cat, data) == {(product, OLD)}
        assert _by_data(cat, data) == set()
    assert cat.get_products() == []
    # Listed from now on.
    assert _by_data(cat, knxprod((BLACK, OLD))) == {(BLACK, OLD)}


def test_versions_the_catalog_tells_better_are_not_new(cat: CatalogService) -> None:
    """A file without catalog items has each product with each program of its hardware."""
    cat.import_knxprod_data(knxprod((WHITE, OLD), (BLACK, NEW)))
    assert _by_data(cat, _converted((WHITE, OLD), (BLACK, NEW))) == set()


def _product(cat: CatalogService, product: str) -> ProductSummary:
    return next(p for p in cat.get_products() if p.product_ref_id == product)


def _again(tmp_path: Path, data: bytes) -> dict[str, tuple[str | None, str | None]]:
    """What an empty catalog gets from the exported file: each product's name and number."""
    again = CatalogService(tmp_path / "again.xknxcatalog")
    again.import_knxprod_data(data)
    products = again.get_products()
    for product in products:
        assert product.application_id is not None
        assert again.get_application(product.application_id) is not None
    return {p.product_ref_id: (p.name, p.order_number) for p in products}


def _expected(*products: str) -> dict[str, tuple[str | None, str | None]]:
    return {p: (NAMES[p], ORDER_NUMBERS[p]) for p in products}


@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("product", [WHITE, BLACK])
def test_each_variant_is_exported_from_its_own_file(
    cat: CatalogService, tmp_path: Path, order: tuple[str, str], product: str
) -> None:
    for each in order:
        cat.import_knxprod_data(knxprod((each, OLD)))
    export = export_products(cat, OLD, [_product(cat, product)])
    # The manufacturer's own file, with its signature.
    assert export.data == knxprod((product, OLD))
    assert export.versions == {(product, OLD)}
    assert _again(tmp_path, export.data) == _expected(product)


@pytest.mark.parametrize("order", ORDERS)
def test_both_variants_are_exported_together(
    cat: CatalogService, tmp_path: Path, order: tuple[str, str]
) -> None:
    for each in order:
        cat.import_knxprod_data(knxprod((each, OLD)))
    export = export_products(cat, OLD, cat.get_products())
    assert export.versions == {(WHITE, OLD), (BLACK, OLD)}
    assert _again(tmp_path, export.data) == _expected(WHITE, BLACK)
    # Signed anew: the signature of neither file fits what both have.
    members = unzip_members(export.data)
    folder = folder_map(members)["M-0008"]
    assert verify_directory_signature(folder, members["M-0008.signature"])
    # The same products give the same file.
    assert export_products(cat, OLD, cat.get_products()[::-1]).data == export.data


def test_a_file_that_has_all_is_exported_as_it_is(cat: CatalogService) -> None:
    both = knxprod((WHITE, OLD), (BLACK, OLD))
    cat.import_knxprod_data(knxprod((BLACK, OLD)))
    cat.import_knxprod_data(both)
    assert export_products(cat, OLD, cat.get_products()).data == both


def test_only_the_products_asked_for_are_added(
    cat: CatalogService, tmp_path: Path
) -> None:
    cat.import_knxprod_data(knxprod((WHITE, OLD)))
    cat.import_knxprod_data(knxprod((BLACK, OLD), (BLACK, NEW)))
    asked = [p for p in cat.get_products() if p.hardware2program_ref_id == OLD]
    export = export_products(cat, OLD, asked)
    assert export.versions == {(WHITE, OLD), (BLACK, OLD)}
    assert _again(tmp_path, export.data) == _expected(WHITE, BLACK)


def _file(cat: CatalogService, product: str) -> Path:
    source = cat.get_product_source(product, OLD)
    assert source is not None
    return Path(source[0])


def test_a_variant_whose_file_is_missing_is_refused(cat: CatalogService) -> None:
    cat.import_knxprod_data(knxprod((WHITE, OLD)))
    cat.import_knxprod_data(knxprod((BLACK, OLD)))
    _file(cat, BLACK).unlink()
    cat.refresh()
    for asked in ([_product(cat, BLACK)], cat.get_products()):
        with pytest.raises(ExportRefused) as refused:
            export_products(cat, OLD, asked)
        assert str(refused.value) == S.EXPORT_KNXPROD_UNAVAILABLE.format(name="Black")
        assert refused.value.held == {(WHITE, OLD)}
    assert _product(cat, WHITE)
    assert export_products(cat, OLD, [_product(cat, WHITE)]).versions == {(WHITE, OLD)}


def test_a_variant_is_exported_without_the_file_of_its_program(
    cat: CatalogService,
) -> None:
    cat.import_knxprod_data(knxprod((WHITE, OLD)))
    cat.import_knxprod_data(knxprod((BLACK, OLD)))
    _file(cat, WHITE).unlink()
    cat.refresh()
    export = export_products(cat, OLD, [_product(cat, BLACK)])
    assert export.data == knxprod((BLACK, OLD))
    with pytest.raises(OSError):
        export_products(cat, OLD, [_product(cat, WHITE)])


def test_a_variant_from_a_project_is_named_when_refused(cat: CatalogService) -> None:
    cat.import_knxprod_data(knxprod((WHITE, OLD)))
    cat.import_project_archive(project_archive((BLACK, OLD)))
    with pytest.raises(ExportRefused) as refused:
        export_products(cat, OLD, cat.get_products())
    name = _product(cat, BLACK).name
    assert str(refused.value) == S.EXPORT_KNXPROD_NO_CATALOG.format(name=name)
