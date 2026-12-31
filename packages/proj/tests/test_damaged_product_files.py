"""Product files that are damaged in an imported archive are named, by the import and by the export
that fails because of them."""

from __future__ import annotations

import io
import sqlite3
import zipfile
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

import pytest

from packages.proj.tests.import_changes_support import (
    DATA,
    NAME_LENGTH,
    SIGNATURE,
    damaged_copy,
)
from packages.proj.tests.project_model_fixture import knxproj_fixture
from xknxeditor.proj import export_knxproj, import_knxproj
from xknxeditor.proj.core import import_notes
from xknxeditor.proj.core.damaged_files import (
    DamagedProductFiles,
    damaged_members,
)
from xknxeditor.proj.core.import_notes import DAMAGED_PRODUCT_FILES, ImportLoss

_FOLDER = "M-0002/Baggages"
_DATA = bytes(range(256)) * 200
_FILES = {f"{_FOLDER}/{n:02}.bin": _DATA + bytes([n]) for n in range(12)}
_FIRST = f"{_FOLDER}/00.bin"


def _imported(
    tmp_path: Path,
    damaged: Mapping[str, str],
    *,
    compression: int = zipfile.ZIP_DEFLATED,
) -> tuple[Path, list[ImportLoss], bytes]:
    """The project imported from an archive with the files ``damaged``, its import notes and its
    stored product files."""
    source = damaged_copy(
        knxproj_fixture(),
        tmp_path / "in.knxproj",
        damaged,
        added=_FILES,
        compression=compression,
    )
    dest = tmp_path / "p.xknx"
    import_knxproj(source, dest)
    with closing(sqlite3.connect(dest)) as db:
        ((notes, members),) = db.execute(
            "SELECT import_notes, imported_product_members FROM projects"
        )
    return dest, import_notes.loads(notes), members


@pytest.mark.parametrize("place", [DATA, NAME_LENGTH])
def test_a_damaged_file_is_named_and_kept(tmp_path: Path, place: str) -> None:
    dest, notes, members = _imported(tmp_path, {_FIRST: place})
    assert notes == [ImportLoss(DAMAGED_PRODUCT_FILES, 1, _FIRST)]
    with (
        zipfile.ZipFile(tmp_path / "in.knxproj") as source,
        zipfile.ZipFile(io.BytesIO(members)) as stored,
    ):
        names = [n for n in source.namelist() if n.startswith("M-")]
        assert stored.namelist() == names
        assert damaged_members(stored, names) == [_FIRST]
        for name in names:
            info, copy = source.getinfo(name), stored.getinfo(name)
            assert (info.CRC, info.file_size) == (copy.CRC, copy.file_size)
            if name != _FIRST:
                assert stored.read(name) == source.read(name)
    # The project itself is there.
    with closing(sqlite3.connect(dest)) as db:
        assert db.execute("SELECT count(*) FROM devices").fetchone()[0] > 0


@pytest.mark.parametrize(
    "compression",
    [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA],
)
def test_every_way_a_file_is_packed_is_checked(
    tmp_path: Path, compression: int
) -> None:
    _dest, notes, _members = _imported(
        tmp_path, {_FIRST: DATA}, compression=compression
    )
    assert notes == [ImportLoss(DAMAGED_PRODUCT_FILES, 1, _FIRST)]


def test_of_many_damaged_files_the_first_are_named(tmp_path: Path) -> None:
    _dest, notes, _members = _imported(tmp_path, dict.fromkeys(_FILES, DATA))
    first = ", ".join(list(_FILES)[:10])
    assert notes == [ImportLoss(DAMAGED_PRODUCT_FILES, 12, first, more=2)]


def test_a_file_whose_data_is_whole_is_taken_over(tmp_path: Path) -> None:
    # Only the mark in front of it is damaged, the archive's directory tells where it is.
    dest, notes, members = _imported(tmp_path, {_FIRST: SIGNATURE})
    assert notes == []
    with zipfile.ZipFile(io.BytesIO(members)) as stored:
        assert stored.testzip() is None
        assert {name: stored.read(name) for name in _FILES} == _FILES
    export_knxproj(dest, tmp_path / "out.knxproj")


def test_nothing_is_said_about_whole_files(tmp_path: Path) -> None:
    dest, notes, members = _imported(tmp_path, {})
    assert notes == []
    export_knxproj(dest, tmp_path / "out.knxproj")
    with (
        zipfile.ZipFile(io.BytesIO(members)) as stored,
        zipfile.ZipFile(tmp_path / "out.knxproj") as exported,
    ):
        # The added files make a new signature necessary.
        for name in stored.namelist():
            if not name.endswith(".signature"):
                assert exported.read(name) == stored.read(name)


@pytest.mark.parametrize("place", [DATA, NAME_LENGTH])
@pytest.mark.parametrize("existing", [None, b"an older export"])
def test_the_export_names_the_file_and_writes_nothing(
    tmp_path: Path, place: str, existing: bytes | None
) -> None:
    project, _notes, _members = _imported(tmp_path, {_FIRST: place})
    folder = tmp_path / "out"
    folder.mkdir()
    dest = folder / "out.knxproj"
    if existing is not None:
        dest.write_bytes(existing)
    with pytest.raises(DamagedProductFiles) as raised:
        export_knxproj(project, dest)
    assert raised.value.files == [_FIRST]
    assert f"was imported from: {_FIRST}. Import the project again" in str(raised.value)
    assert [f.read_bytes() for f in folder.iterdir()] == (
        [] if existing is None else [existing]
    )


def test_the_export_names_several_files(tmp_path: Path) -> None:
    project, _notes, _members = _imported(tmp_path, dict.fromkeys(_FILES, DATA))
    with pytest.raises(DamagedProductFiles) as raised:
        export_knxproj(project, tmp_path / "out.knxproj")
    assert raised.value.files == list(_FILES)
    assert f"{', '.join(list(_FILES)[:5])} and 7 more. " in str(raised.value)


def test_a_file_is_never_unpacked_as_a_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("large", bytes(5_000_000))
    sizes: list[int] = []
    read = zipfile.ZipExtFile.read

    def recorded(self: zipfile.ZipExtFile, n: int | None = -1) -> bytes:
        data = read(self, n)
        sizes.append(len(data))
        return data

    monkeypatch.setattr(zipfile.ZipExtFile, "read", recorded)
    with zipfile.ZipFile(buffer) as archive:
        assert damaged_members(archive, ["large"]) == []
    assert sum(sizes) == 5_000_000
    assert max(sizes) <= 1024 * 1024
