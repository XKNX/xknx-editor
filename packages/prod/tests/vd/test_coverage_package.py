"""End to end: a small synthetic ``.vd5`` file to a signed ``.knxprod`` the loader reads."""

from __future__ import annotations

import io
import threading
import zipfile

import pytest

from packages.prod.tests.vd.coverage_package_support import device_tables, ex_im
from packages.prod.tests.vd.coverage_package_support import master as master
from xknxeditor.prod.errors import ImportCancelled
from xknxeditor.prod.loader import load
from xknxeditor.prod.vd import vd_to_knxprod

from .dump_support import _PW, _zipcrypto  # pyright: ignore[reportPrivateUsage]

# a complete master data file (the loader validates it), from a package in the repository


def _vd(encrypted: bool) -> bytes:
    dump = ex_im(device_tables())
    if encrypted:
        return _zipcrypto("Data/db.vd_", dump, _PW, b"C:\\Data")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Data/db.vd_", dump)
    return buffer.getvalue()


@pytest.mark.parametrize("encrypted", [False, True])
def test_vd_file_to_signed_package(encrypted: bool, master: bytes) -> None:
    calls: list[tuple[int, int]] = []
    data = vd_to_knxprod(
        _vd(encrypted),
        master,
        passwords=(_PW,),
        progress=lambda done, total: calls.append((done, total)),
    )
    assert calls[-1] == (1, 1)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = sorted(zf.namelist())
        assert zf.read("knx_master.xml") == master
    # signing replaces the 0000 fingerprint of the program id
    apps = [n for n in names if "_A-1234-01-" in n]
    assert len(apps) == 1
    assert not apps[0].endswith("-0000.xml")
    assert names == sorted(
        ["knx_master.xml", "M-0083/Catalog.xml", "M-0083/Hardware.xml", apps[0]]
    )
    registry = load(data)
    [app_id] = registry.applications
    assert app_id == apps[0].removeprefix("M-0083/").removesuffix(".xml")
    assert len(registry.hardware) == 1
    assert len(registry.products) == 1


def test_products_without_catalog_entries_are_loaded(master: bytes) -> None:
    """A database whose products have no catalog entry (no virtual device) converts to hardware
    and application programs without ``Catalog.xml``; the loader takes them all the same."""
    tables = device_tables()
    tables["virtual_device"] = []
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Data/db.vd_", ex_im(tables))
    data = vd_to_knxprod(buffer.getvalue(), master)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
    assert "M-0083/Hardware.xml" in names
    assert "M-0083/Catalog.xml" not in names
    registry = load(data)
    assert len(registry.applications) == 1
    assert len(registry.hardware) == 1
    assert len(registry.products) == 1
    assert not registry.catalog_items


def test_cancelled_conversion(master: bytes) -> None:
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ImportCancelled):
        vd_to_knxprod(_vd(False), master, cancel=cancel)
