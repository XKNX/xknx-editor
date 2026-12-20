"""Static cabinet extraction, input bounds and transactional product caches."""

import io
import json
import logging
import struct
import zipfile
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest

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


def cabinet_of(files: list[tuple[str, bytes]], *, method: int = 1) -> bytes:
    """A cabinet with one folder holding ``files`` (name, content) one after the other."""
    header = bytearray(
        struct.pack(
            "<4sIIIIIBBHHHHH", b"MSCF", 0, 0, 0, 44, 0, 3, 1, 1, len(files), 0, 0, 0
        )
    )
    file = b""
    payload = b""
    for name, content in files:
        file += struct.pack("<IIHHHH", len(content), len(payload), 0, 0, 0, 0)
        file += name.encode() + b"\0"
        payload += content
    blocks = bytearray()
    for offset in range(0, len(payload), 32768):
        part = payload[offset : offset + 32768]
        if method == 1:
            compressor = zlib.compressobj(
                wbits=-15, zdict=payload[max(0, offset - 32768) : offset]
            )
            packed = b"CK" + compressor.compress(part) + compressor.flush()
        else:
            packed = part
        lengths = struct.pack("<HH", len(packed), len(part))
        blocks.extend(
            struct.pack("<I", _checksum(packed) ^ _checksum(lengths)) + lengths + packed
        )
    header.extend(
        struct.pack("<IHH", 44 + len(file), (len(payload) + 32767) // 32768, method)
    )
    header.extend(file)
    header.extend(blocks)
    struct.pack_into("<I", header, 8, len(header))
    return bytes(header)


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
