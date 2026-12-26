"""Static cabinet extraction, input bounds and transactional product caches."""

import contextlib
import io
import json
import logging
import struct
import tracemalloc
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest

from packages.vendor.tests.rcp_importer_support import cabinet_of
from xknxeditor.vendor.rcp import RcpError
from xknxeditor.vendor.rcp.cache import ProductCache
from xknxeditor.vendor.rcp.importer import (
    _checksum,
    cabinet_files,
    extract_files,
    import_files,
)
from xknxeditor.vendor.rcp.profiles import PROFILES, profile_for_code, profile_for_order

NAME = "PDB_6136_100C_102.dll"


def cabinet(payload: bytes, *, method: int = 1, name: str = NAME) -> bytes:
    return cabinet_of([(name, payload)], method=method)


def installer(payload: bytes) -> bytes:
    header = bytearray(256)
    header[:2] = b"MZ"
    struct.pack_into("<I", header, 60, 64)
    header[64:68] = b"PE\0\0"
    struct.pack_into("<H", header, 70, 1)
    header[88:96] = b".WISE\0\0\0"
    struct.pack_into("<II", header, 104, len(payload), 256)
    return bytes(header) + payload


def _content(seed: int, size: int) -> bytes:
    return bytes((seed + i * 7 + i // 251) % 256 for i in range(size))


FILES = [
    ("first", _content(1, 40000)),
    ("empty", b""),
    ("small", _content(2, 10)),
    ("last", _content(3, 70000)),
]


@pytest.mark.parametrize("method", [0, 1])
def test_cabinet_files_by_name_and_size(method: int) -> None:
    data = cabinet_of(FILES, method=method)
    assert list(cabinet_files(data, lambda name, _: name != "first")) == FILES[1:]
    assert list(cabinet_files(data, lambda _, size: size < 50000)) == FILES[:3]
    assert list(cabinet_files(data, lambda name, _: name == "none")) == []


def test_cabinet_files_are_read_only_as_far_as_needed() -> None:
    data = bytearray(cabinet_of(FILES))
    data[-20] ^= 0xFF
    assert list(cabinet_files(bytes(data), lambda name, _: name == "first")) == [
        FILES[0]
    ]
    with pytest.raises(RcpError, match="checksum"):
        list(cabinet_files(bytes(data), lambda name, _: name == "last"))


@pytest.mark.parametrize("method", [0, 1])
def test_cabinet_dictionary_chaining_and_checksums(method: int) -> None:
    payload = bytes(range(256)) * 300
    assert list(cabinet_files(cabinet(payload, method=method))) == [(NAME, payload)]


@pytest.mark.parametrize("length", range(1, 9))
def test_cabinet_checksum_tail(length: int) -> None:
    data = bytes(range(1, length + 1))
    expected = 0
    for offset in range(0, length & ~3, 4):
        expected ^= int.from_bytes(data[offset : offset + 4], "little")
    expected ^= int.from_bytes(data[length & ~3 :], "big")
    assert _checksum(data) == expected


def test_zip_installer_ignores_unrelated_compression() -> None:
    unrelated = cabinet(b"unused", method=3, name="runtime.dll")
    selected = cabinet(b"MZproduct")
    wrapped = installer(unrelated + selected)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        z.writestr("tool/setup.exe", wrapped)
    assert list(extract_files(stream.getvalue(), "tool.zip")) == [(NAME, b"MZproduct")]


def test_corrupt_compressed_block_is_rejected() -> None:
    data = bytearray(cabinet(b"product" * 100))
    data[-3] ^= 1
    with pytest.raises(RcpError, match="checksum"):
        list(cabinet_files(bytes(data)))


def test_unsupported_product_compression_is_rejected() -> None:
    with pytest.raises(RcpError, match="compression"):
        list(cabinet_files(cabinet(b"product", method=3)))


@pytest.mark.parametrize(
    "data", [b"", b"MSCF", b"MZ" + b"\0" * 70, b"PK\x03\x04broken"]
)
def test_invalid_inputs_are_domain_errors(data: bytes) -> None:
    with pytest.raises(RcpError):
        list(extract_files(data, "input.zip"))


def test_folder_deduplicates_without_extracting_archive_paths(tmp_path: Path) -> None:
    (tmp_path / NAME).write_bytes(b"MZproduct")
    (tmp_path / "unrelated.dll").write_bytes(b"ignored")
    assert list(import_files((tmp_path, tmp_path / NAME)).values()) == [b"MZproduct"]
    assert len(tuple(tmp_path.iterdir())) == 2


@pytest.mark.parametrize("profile", PROFILES)
def test_profile_identity(profile) -> None:
    assert profile_for_code(profile.code) == profile_for_order(profile.order_number)
    assert profile.image_version == (3 if profile.revision == "102" else 2)


def test_unknown_profiles_and_aliases() -> None:
    assert profile_for_order("GJB000 6136 A0136").code == 9
    assert profile_for_order("GJB000 6136 A0119").code == 3
    assert profile_for_order("2CDG 006 136 R0185").order_number == "6136/100C-102"
    assert profile_for_order("6136/100M-101-500").code == 8
    with pytest.raises(RcpError, match="Unknown"):
        profile_for_order("6136/07-8xx")
    with pytest.raises(RcpError, match="Unknown"):
        profile_for_code(19)


def test_cache_publication_hash_integrity_and_failed_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from xknxeditor.vendor.rcp import cache

    class Metadata:
        name = NAME[:-4]
        version = "1.0.0.0"
        culture = ""
        dependencies: ClassVar[dict[str, str]] = {
            "ProductData": "4.5.470.0",
            "PDBEnums": "4.5.470.0",
        }

        def __init__(self, data: bytes) -> None:
            if data != b"MZproduct":
                raise RcpError("Invalid product")

    monkeypatch.setattr(cache, "Assembly", Metadata)
    monkeypatch.setattr(
        cache,
        "extract_database",
        lambda *a, **k: SimpleNamespace(
            assembly_name=NAME[:-4], texts={"": {}}, diagnostics=(), extractor_version=1
        ),
    )
    source = tmp_path / NAME
    source.write_bytes(b"MZproduct")
    store = ProductCache(tmp_path / "cache")
    assert store.status() == ()
    progress: list[tuple[int, int]] = []
    with caplog.at_level(logging.DEBUG, logger="xknxeditor.vendor.rcp.cache"):
        (entry,) = store.import_sources(
            (source,), lambda done, total: progress.append((done, total))
        )
    assert progress == [(0, 1), (1, 1)]
    assert "Imported RCP product data: 1 supported, 0 unsupported" in caplog.messages
    assert any(m.startswith("Read RCP product database") for m in caplog.messages)
    assert entry.code == 15
    assert store.database(profile_for_code(15)).assembly_name == NAME[:-4]
    previous = (store.directory / "index.json").read_bytes()
    source.write_bytes(b"MZinvalid")
    with pytest.raises(RcpError):
        store.import_sources((source,))
    assert (store.directory / "index.json").read_bytes() == previous
    (store.directory / entry.sha256).write_bytes(b"changed")
    with pytest.raises(RcpError, match="hash mismatch"):
        store.database(profile_for_code(15))


def test_cache_accepts_a_database_an_earlier_version_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.vendor.rcp import cache

    class Metadata:
        name = NAME[:-4]
        version = "1.0.0.0"
        culture = ""
        dependencies: ClassVar[dict[str, str]] = {
            "ProductData": "4.0.337.0",
            "PDBEnums": "4.0.337.0",
        }

        def __init__(self, data: bytes) -> None:
            pass

    monkeypatch.setattr(cache, "Assembly", Metadata)
    monkeypatch.setattr(cache, "_ACCEPTED", {})
    monkeypatch.setattr(
        cache,
        "extract_database",
        lambda *a, **k: SimpleNamespace(
            assembly_name=NAME[:-4], texts={"": {}}, diagnostics=(), extractor_version=1
        ),
    )
    source = tmp_path / NAME
    source.write_bytes(b"MZproduct")
    store = ProductCache(tmp_path / "cache")
    store.import_sources((source,))
    path = store.directory / "index.json"
    index = json.loads(path.read_text())
    for entry in index["products"].values():
        entry.update(supported=False, reason="Unsupported RCP product contracts")
    path.write_text(json.dumps(index))
    (entry,) = store.status()
    assert entry.supported and not entry.reason
    monkeypatch.setattr(cache, "_ACCEPTED", {})
    monkeypatch.setattr(
        Metadata, "dependencies", {"ProductData": "4.6.0.0", "PDBEnums": "4.6.0.0"}
    )
    (entry,) = store.status()
    assert not entry.supported
    with pytest.raises(RcpError, match="Unsupported RCP product contracts"):
        store.database(profile_for_code(15))


def _understated(name: str, content: bytes, size: int) -> bytes:
    """A ZIP with the entry ``name``, listed with ``size``."""
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as target:
        target.writestr(name, content)
    data = bytearray(archive.getvalue())
    struct.pack_into("<I", data, 22, size)
    struct.pack_into("<I", data, data.index(b"PK\x01\x02") + 24, size)
    return bytes(data)


def test_no_more_of_an_entry_is_unpacked_than_the_size_it_gives() -> None:
    data = _understated(NAME, bytes(50_000_000), 100)
    tracemalloc.start()
    try:
        with contextlib.suppress(RcpError):
            assert [len(file) for _, file in extract_files(data, "x.zip")] == [100]
        assert tracemalloc.get_traced_memory()[1] < 5_000_000
    finally:
        tracemalloc.stop()


def test_optional_installer_matches_product_dlls() -> None:
    roots = tuple(Path(__file__).resolve().parents[3].glob(".*/rcp"))
    if not roots:
        pytest.skip("Local RCP tool is not installed")
    installers = tuple((roots[0] / "installer").glob("*.exe"))
    products = tuple((roots[0] / "bin").glob("PDB_*.dll"))
    if not installers or not products:
        pytest.skip("Local installer and product assemblies are not installed")
    extracted = import_files((installers[0],))
    for product in products:
        assert product.read_bytes() in extracted.values()


def test_optional_product_cache_imports_all_supplied_profiles(tmp_path: Path) -> None:
    roots = tuple(Path(__file__).resolve().parents[3].glob(".*/rcp/bin"))
    if not roots:
        pytest.skip("Local RCP tool files are not installed")
    profiles = tuple(
        p for p in PROFILES if (roots[0] / (p.assembly + ".dll")).is_file()
    )
    if not profiles:
        pytest.skip("Local RCP product files are not installed")
    cache = ProductCache(tmp_path / "products")
    status = cache.import_sources((roots[0],))
    assert {entry.code for entry in status} == {p.code for p in profiles}
    assert all(
        entry.sha256 and (entry.cultures or entry.reason) and entry.extractor_version
        for entry in status
    )
    assert all(
        entry.assembly == profile_for_code(entry.code).assembly for entry in status
    )
