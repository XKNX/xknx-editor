"""Which product files are found in a ZIP, and what is said about the others."""

from __future__ import annotations

import io
import struct
import tracemalloc
import zipfile
from pathlib import Path

import pytest

from xknxeditor.app.plugins.catalog import product_files as module
from xknxeditor.app.plugins.catalog.product_files import (
    ZipContentError,
    ZipProblem,
    product_files,
)
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.tests._product_files import (
    MASTER,
    knxprod,
    product_xml,
    release_zip,
    vd_file,
    zip_of,
)
from xknxeditor.prod import knxprod_from_source
from xknxeditor.prod.errors import ArchiveError, NotAProductFile

_OLD = vd_file(b"dump", "secret")


def _names(data: bytes) -> list[str]:
    return [file.name for file in product_files(data, "a.zip")]


def test_every_product_file_is_found_wherever_it_is() -> None:
    data = zip_of(
        {
            "manual.pdf": b"%PDF",
            "Dimmer.KNXPROD": knxprod(1),
            "old/ets/one.vd5": _OLD,
            "win\\two.vd1": _OLD,
            "text.xml": b"<a/>",
        }
    )
    files = product_files(data, "a.zip")
    # A ZipInfo has "/" for the separator of the system it was written on.
    assert [f.name.replace("\\", "/") for f in files] == [
        "a.zip: Dimmer.KNXPROD",
        "a.zip: old/ets/one.vd5",
        "a.zip: win/two.vd1",
    ]
    assert all(f.in_zip for f in files)
    assert files[0].read_bytes() == knxprod(1)
    assert files[1].read_bytes() == _OLD


@pytest.mark.parametrize(
    "data",
    [knxprod(1), release_zip(1), _OLD, product_xml(1), b"broken", b""],
    ids=["knxprod", "release", "vd", "xml", "broken", "empty"],
)
def test_a_product_file_is_itself(tmp_path: Path, data: bytes) -> None:
    path = tmp_path / "file"
    path.write_bytes(data)
    for source in (data, path):
        (file,) = product_files(source, "file")
        assert (file.name, file.in_zip, file.read_bytes()) == ("file", False, data)


def test_documents_that_look_like_another_format() -> None:
    # A content.xml counts as an OpenKNX release, a name that ends with "_" as a table dump.
    data = zip_of(
        {
            "docs/content.xml": b"<help/>",
            "setup.ex_": b"MZ",
            "Dimmer.knxprod": knxprod(1),
        }
    )
    assert _names(data) == ["a.zip: Dimmer.knxprod"]
    # One that names a file the ZIP does not have is no release either.
    data = zip_of(
        {
            "content.xml": b'<Content><ETSapp XmlFile="Gone.xml"/></Content>',
            "Dimmer.knxprod": knxprod(1),
        }
    )
    assert _names(data) == ["a.zip: Dimmer.knxprod"]


def test_an_unfinished_release_is_told_as_one() -> None:
    data = zip_of({"content.xml": b'<Content><ETSapp XmlFile="Gone.xml"/></Content>'})
    (file,) = product_files(data, "a.zip")
    assert not file.in_zip
    with pytest.raises(ArchiveError, match=r"Gone\.xml"):
        knxprod_from_source(file.read_bytes(), MASTER)


def test_a_release_stays_a_release() -> None:
    with zipfile.ZipFile(buffer := io.BytesIO(release_zip(1)), "a") as archive:
        archive.writestr("extra/Demo.knxprod", knxprod(2))
    assert _names(buffer.getvalue()) == ["a.zip"]


def test_the_files_macos_adds_are_left_out() -> None:
    data = zip_of(
        {
            "Dimmer.knxprod": knxprod(1),
            "__MACOSX/._Dimmer.knxprod": b"attributes",
            "sub/._Dimmer.knxprod": b"attributes",
        }
    )
    assert _names(data) == ["a.zip: Dimmer.knxprod"]


@pytest.mark.parametrize(
    "entries",
    [
        {},
        {"photo.jpg": b"x", "readme.txt": b"x"},
        {"photos.zip": zip_of({"photo.jpg": b"x"}), "damaged.zip": b"PK"},
    ],
    ids=["empty", "other files", "other zips"],
)
def test_a_zip_without_products(entries: dict[str, bytes]) -> None:
    with pytest.raises(NotAProductFile, match="neither a"):
        product_files(zip_of(entries), "a.zip")


@pytest.mark.parametrize(
    ("name", "content", "problem"),
    [
        ("House.knxproj", b"x", ZipProblem.PROJECT),
        ("in.zip", zip_of({"a.knxprod": b"x"}), ZipProblem.NESTED),
        ("in.zip", release_zip(1), ZipProblem.NESTED),
        ("in.zip", knxprod(1), ZipProblem.NESTED),
    ],
    ids=["project", "zip", "release", "knxprod"],
)
def test_what_is_never_unpacked_is_told(
    name: str, content: bytes, problem: ZipProblem
) -> None:
    (alone,) = product_files(zip_of({name: content}), "a.zip")
    with pytest.raises(ZipContentError) as error:
        alone.read_bytes()
    assert error.value.problem is problem
    # Beside a product file too.
    both = zip_of({name: content, "Dimmer.knxprod": knxprod(1)})
    assert _names(both) == [f"a.zip: {name}", "a.zip: Dimmer.knxprod"]


def _encrypted(data: bytes) -> bytes:
    """``data`` with its entries marked as encrypted, which zipfile cannot write."""
    changed = bytearray(data)
    for signature, flags in ((b"PK\x01\x02", 8), (b"PK\x03\x04", 6)):
        at = changed.find(signature)
        while at >= 0:
            struct.pack_into("<H", changed, at + flags, 1)
            at = changed.find(signature, at + 4)
    return bytes(changed)


@pytest.mark.parametrize("name", ["Dimmer.knxprod", "in.zip"])
def test_a_zip_with_a_password(name: str) -> None:
    (file,) = product_files(_encrypted(zip_of({name: b"x"})), "a.zip")
    with pytest.raises(ZipContentError) as error:
        file.read_bytes()
    expected = ZipProblem.PASSWORD if name != "in.zip" else ZipProblem.NESTED
    assert error.value.problem is expected


def test_a_large_file_is_not_unpacked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "MAX_INPUT", 4 << 20)
    data = zip_of({"big.knxprod": bytes(5 << 20), "Dimmer.knxprod": knxprod(1)})
    big, good = product_files(data, "a.zip")
    tracemalloc.start()
    try:
        with pytest.raises(ZipContentError) as error:
            big.read_bytes()
        assert tracemalloc.get_traced_memory()[1] < 1 << 20
    finally:
        tracemalloc.stop()
    assert error.value.problem is ZipProblem.TOO_LARGE
    assert good.read_bytes() == knxprod(1)


def test_a_file_larger_than_it_says_is_not_unpacked_further() -> None:
    data = bytearray(zip_of({"big.knxprod": bytes(8 << 20)}))
    struct.pack_into("<I", data, data.rfind(b"PK\x01\x02") + 24, 1000)
    (file,) = product_files(bytes(data), "a.zip")
    tracemalloc.start()
    try:
        with pytest.raises(ArchiveError, match="damaged"):
            file.read_bytes()
        assert tracemalloc.get_traced_memory()[1] < 1 << 20
    finally:
        tracemalloc.stop()


@pytest.mark.parametrize(("limit", "value"), [("MAX_FILES", 1), ("MAX_EXPANDED", 10)])
def test_too_much_in_one_zip(
    monkeypatch: pytest.MonkeyPatch, limit: str, value: int
) -> None:
    monkeypatch.setattr(module, limit, value)
    data = zip_of({"a.knxprod": bytes(10), "b.knxprod": bytes(10)})
    with pytest.raises(ZipContentError) as error:
        product_files(data, "a.zip")
    assert error.value.problem is ZipProblem.TOO_LARGE


def test_a_damaged_zip_is_told_as_such() -> None:
    with pytest.raises(ArchiveError, match="Invalid ZIP archive") as error:
        product_files(zip_of({"a.knxprod": bytes(100)})[:-30], "a.zip")
    assert not isinstance(error.value, NotAProductFile)


def test_a_damaged_file_in_a_zip() -> None:
    data = bytearray(zip_of({"a.knxprod": knxprod(1)}, zipfile.ZIP_STORED))
    data[200] ^= 0xFF
    (file,) = product_files(bytes(data), "a.zip")
    with pytest.raises(ArchiveError, match="damaged"):
        file.read_bytes()


def test_a_zip_without_products_is_not_read_as_a_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "photos.zip"
    path.write_bytes(zip_of({"photo.jpg": bytes(100)}))

    def read_bytes(self: Path) -> bytes:
        raise AssertionError("read as a whole")

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    with pytest.raises(NotAProductFile):
        product_files(path, path.name)


def test_master_data_is_only_asked_for_when_needed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[None] = []

    def offline() -> None:
        asked.append(None)

    monkeypatch.setattr("xknxeditor.app.master_data.master_xml_bytes", offline)
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    (file,) = product_files(zip_of({"a.knxprod": knxprod(1)}), "a.zip")
    assert len(catalog.import_knxprod_contents(file).new) == 1
    assert asked == []
    for data in (release_zip(2), product_xml(2)):
        with pytest.raises(ArchiveError, match="master data unavailable"):
            catalog.import_product_source_contents(data)
    assert len(asked) == 2
    monkeypatch.setattr("xknxeditor.app.master_data.master_xml_bytes", lambda: MASTER)
    assert len(catalog.import_product_source_contents(release_zip(2)).new) == 1
