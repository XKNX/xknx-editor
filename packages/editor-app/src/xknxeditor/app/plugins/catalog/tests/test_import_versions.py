"""An import reports each product version new in the catalog, including known products."""

from __future__ import annotations

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests.delete_product_support import _fixture

_HW = "M-0008_H-8.20.2F.2F.205192.2000-0-O000A"
_PRODUCT = f"{_HW}_P-5192.2000"
_OLD_VERSION = "7072-21-5CC3"
_NEW_VERSION = "7072-22-AAAA"
_PROGRAM = f"{_HW}_HP-{_NEW_VERSION}-O000A"


def _next_version(path: Path) -> Path:
    with ZipFile(_fixture()) as original, ZipFile(path, "w", ZIP_DEFLATED) as updated:
        for name in original.namelist():
            contents = original.read(name)
            if name.endswith(".xml"):
                contents = contents.replace(
                    _OLD_VERSION.encode(), _NEW_VERSION.encode()
                )
                if _OLD_VERSION in name:
                    contents = contents.replace(
                        b'ApplicationVersion="33"', b'ApplicationVersion="34"'
                    )
            updated.writestr(name.replace(_OLD_VERSION, _NEW_VERSION), contents)
    return path


def test_new_version_of_a_known_product_is_reported(tmp_path: Path) -> None:
    cat = CatalogService(tmp_path / "c.xknxcatalog")
    (first,) = cat.import_knxprod(_fixture())
    assert first.product_ref_id == _PRODUCT
    assert cat.import_knxprod(_fixture()) == []

    (added,) = cat.import_knxprod(_next_version(tmp_path / "new.knxprod"))
    assert (added.product_ref_id, added.hardware2program_ref_id) == (
        _PRODUCT,
        _PROGRAM,
    )
    assert added.application_version == 34
    assert len(cat.get_products()) == 2
