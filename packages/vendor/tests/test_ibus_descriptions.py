"""Reading the device descriptions of ABB's i-bus Tool out of its assemblies and its
installer package."""

from __future__ import annotations

import os
import tracemalloc
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest

from packages.prod.tests.vd.coverage_files_support import msi
from packages.vendor.tests.ibus_epos_support import Fn, description_files
from packages.vendor.tests.rcp_importer_support import cabinet_of
from xknxeditor.vendor.ibus import _epos, dali, missing_descriptions, ngfc, sahs
from xknxeditor.vendor.rcp import importer

MARKER = b".Description.Xml.Files."
DESCRIPTION = "Extension.One.Description.Xml.Files.pairings.xml"
OTHER = "Extension.Two.Description.Xml.Files.parameters.xml"


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    _epos.clear_descriptions()
    yield
    _epos.clear_descriptions()


@pytest.fixture
def assemblies(monkeypatch: pytest.MonkeyPatch) -> dict[bytes, dict[str, bytes]]:
    """Stand-ins for assemblies: their description files by their bytes; others are no
    assembly."""
    known: dict[bytes, dict[str, bytes]] = {}

    def read(data: bytes) -> dict[str, bytes]:
        if data not in known:
            raise ValueError("The file is not an assembly")
        return known[data]

    monkeypatch.setattr(_epos, "read_resources", read)
    return known


def test_the_description_files_of_an_assembly(
    tmp_path: Path, assemblies: dict[bytes, dict[str, bytes]]
) -> None:
    assemblies[b"MZ one"] = {DESCRIPTION: b"<a/>"}
    path = tmp_path / "Extension.One.dll"
    path.write_bytes(b"MZ one")
    assert _epos.read_descriptions(path) == {DESCRIPTION: b"<a/>"}


def test_the_description_files_of_an_installer(
    tmp_path: Path,
    assemblies: dict[bytes, dict[str, bytes]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_epos, "_LARGEST_ASSEMBLY", 100)
    one, two = b"MZ one" + MARKER, b"MZ two" + MARKER
    assemblies[one] = {DESCRIPTION: b"<a/>"}
    assemblies[two] = {OTHER: b"<b/>"}
    first = cabinet_of([("filOne", one), ("filPlain", b"MZ without descriptions")])
    # Bigger than the largest assembly read: never handed to read_resources.
    second = cabinet_of([("filBig", b"MZ" + MARKER + bytes(200)), ("filTwo", two)])
    path = tmp_path / "i-bus Tool.msi"
    path.write_bytes(
        msi({"ProductVersion": "1.9.56.0"}, extra=(("!Cab1", first), ("!Cab2", second)))
    )
    assert _epos.read_descriptions(path) == {DESCRIPTION: b"<a/>", OTHER: b"<b/>"}


def test_the_assemblies_of_an_installer_are_not_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    read: list[int] = []

    def files(_cabinet: bytes, _select: object) -> Iterator[tuple[str, bytes]]:
        for n in range(40):
            # The last ones are the first one again.
            yield f"fil{n}", MARKER + bytes([n % 20]) + bytes(1_000_000)

    def resources(data: bytes) -> dict[str, bytes]:
        read.append(data[len(MARKER)])
        return {f"Extension.One.Description.Xml.Files.{read[-1]}.xml": b"<a/>"}

    monkeypatch.setattr(importer, "cabinet_files", files)
    monkeypatch.setattr(_epos, "read_resources", resources)
    path = tmp_path / "i-bus Tool.msi"
    path.write_bytes(
        msi({"ProductVersion": "1.0"}, extra=(("!Cab1", cabinet_of([("a", b"a")])),))
    )
    tracemalloc.start()
    try:
        assert len(_epos.read_descriptions(path)) == 20
        assert tracemalloc.get_traced_memory()[1] < 5_000_000
    finally:
        tracemalloc.stop()
    assert read == list(range(20))
    monkeypatch.setattr(_epos, "_MOST_DESCRIPTIONS", 79)
    with pytest.raises(ValueError, match="too large"):
        _epos.read_descriptions(path)


class _Assembly:
    """Stands in for a parsed assembly whose resources (name, offset, implementation) point into
    ``DATA``: each content follows its size."""

    DATA = b"".join(
        len(part).to_bytes(4, "little") + part for part in (b"<a/>", b"<b/>", b"text")
    ) + (100).to_bytes(4, "little")
    ROWS: ClassVar[list[tuple[str, int, int]]] = []

    def __init__(self, data: bytes, **options: object) -> None:
        assert options == {"fast_load": True, "clr_lazy_load": True}
        self.read = 0
        rows = [
            SimpleNamespace(
                Name=name,
                Offset=offset,
                struct=SimpleNamespace(Implementation_CodedIndex=implementation),
            )
            for name, offset, implementation in self.ROWS
        ]
        self.net = SimpleNamespace(
            struct=SimpleNamespace(ResourcesRva=1000),
            mdtables=SimpleNamespace(ManifestResource=SimpleNamespace(rows=rows)),
        )

    def parse_data_directories(self) -> None: ...

    def close(self) -> None: ...

    def get_data(self, rva: int, length: int) -> bytes:
        if rva - 1000 >= len(self.DATA):
            raise LookupError("data at RVA can't be fetched")
        return self.DATA[rva - 1000 :][:length]


@pytest.fixture
def rows(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, int, int]]:
    """The resources of every assembly read."""
    found: list[tuple[str, int, int]] = []
    monkeypatch.setattr(_Assembly, "ROWS", found)
    monkeypatch.setattr(_epos.dnfile, "dnPE", _Assembly)
    return found


def test_only_whole_embedded_description_files_are_read(
    rows: list[tuple[str, int, int]],
) -> None:
    rows += [
        (DESCRIPTION, 0, 0),
        (OTHER, 8, 0),
        ("Extension.One.Strings", 16, 0),
        (f"In another file{MARKER.decode()}xml", 0, 1),
        (f"Cut off{MARKER.decode()}xml", 24, 0),
        (f"Outside{MARKER.decode()}xml", 5000, 0),
    ]
    assert _epos.read_resources(b"MZ") == {DESCRIPTION: b"<a/>", OTHER: b"<b/>"}


def test_the_description_files_of_one_assembly_have_a_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rows: list[tuple[str, int, int]]
) -> None:
    path = tmp_path / "Extension.One.dll"
    path.write_bytes(b"MZ one")
    monkeypatch.setattr(_epos, "_MOST_DESCRIPTIONS", 12)
    # Each counts, also when several have the same content.
    rows += [(f"{n}{MARKER.decode()}pairings.xml", 0, 0) for n in range(3)]
    assert len(_epos.read_descriptions(path)) == 3
    rows.append((OTHER, 0, 0))
    with pytest.raises(ValueError, match="too large"):
        _epos.read_descriptions(path)


def test_an_installer_without_descriptions_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "other.msi"
    path.write_bytes(msi({"ProductVersion": "1.0"}))
    with pytest.raises(ValueError, match="No device descriptions"):
        _epos.load_descriptions(path)
    path.write_bytes(path.read_bytes()[:600])
    with pytest.raises(ValueError, match="damaged"):
        _epos.load_descriptions(path)


def test_the_kept_files_load_again() -> None:
    files = description_files(sahs.FAMILY, "T_1_0", (Fn(0xE001),), {1: (0xE001,)})
    assert _epos.set_descriptions(files) == (sahs.FAMILY,)
    assert _epos.description_files() == files
    assert _epos.has_description(sahs.FAMILY, "T_1_0")
    assert not _epos.has_description(sahs.FAMILY, "T_2_0")
    assert not _epos.has_description(ngfc.FAMILY, "T_1_0")
    kept = _epos.description_files()
    _epos.clear_descriptions()
    assert _epos.set_descriptions(kept) == (sahs.FAMILY,)
    assert _epos.has_description(sahs.FAMILY, "T_1_0")


def test_a_parse_finishing_after_a_replacement_is_not_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    older = description_files(sahs.FAMILY, "T_1_0", (Fn(0xE001),), {1: (0xE001,)})
    newer = description_files(sahs.FAMILY, "T_1_0", (Fn(0xE002),), {1: (0xE002,)})
    _epos.set_descriptions(older)
    parse = _epos.parse_description

    def replaced_while_parsing(data: bytes, common: object) -> _epos.Description:
        # Another thread loads the newer descriptions while this one parses.
        monkeypatch.setattr(_epos, "parse_description", parse)
        _epos.set_descriptions(newer)
        return parse(data, common)  # type: ignore[arg-type]

    monkeypatch.setattr(_epos, "parse_description", replaced_while_parsing)
    stale = _epos.description(sahs.FAMILY, "T_1_0")
    assert stale is not None and 0xE001 in stale.functions
    current = _epos.description(sahs.FAMILY, "T_1_0")
    assert current is not None and set(current.functions) == {0xE002}


def test_what_a_device_needs() -> None:
    device = sahs.examples()[0]
    assert missing_descriptions(device) == sahs.DESCRIPTIONS_NEEDED
    assert missing_descriptions(dali.examples()[0]) is None
    _epos.set_descriptions(
        description_files(sahs.FAMILY, device.definition, (Fn(0xE001),), {1: (0xE001,)})
    )
    assert missing_descriptions(device) is None
    assert missing_descriptions(ngfc.examples()[0]) == ngfc.DESCRIPTIONS_NEEDED


def test_the_descriptions_of_the_tool_installer() -> None:
    path = os.environ.get("IBUS_TOOL_MSI")
    if not path:
        pytest.skip(
            "IBUS_TOOL_MSI does not name the installer package of the i-bus Tool"
        )
    assert _epos.load_descriptions(path) == (ngfc.FAMILY, sahs.FAMILY)
    assert missing_descriptions(sahs.examples()[0]) is None
    assert missing_descriptions(ngfc.examples()[0]) is None
