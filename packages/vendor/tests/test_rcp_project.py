"""Project edits preserve the typed graph, opaque data and unmodified input bytes."""

import contextlib
import io
import struct
import tracemalloc
import zipfile
from pathlib import Path

import pytest

from packages.vendor.tests.rcp_fixtures import panel_root, serialize, system_b_download
from packages.vendor.tests.rcp_importer_support import understated
from xknxeditor.vendor.powertool.nrbf import Limits, read_document, write_document
from xknxeditor.vendor.rcp.blob import RcpError
from xknxeditor.vendor.rcp.project import (
    Container,
    Project,
    Section,
    packaged,
    unpack_project,
)


def stream() -> bytes:
    root = panel_root()
    root.members.update(version=3, code=15)
    return serialize(root)


@pytest.mark.parametrize("wrapped", [False, True])
def test_noop_preserves_padding_and_bytes(wrapped: bool) -> None:
    original = stream() + b"\0" * 127
    if wrapped:
        original = system_b_download(original)
    project = Project(original)
    assert not project.changed
    assert project.save() == original
    assert Project(project.as_container()).stream() == project.stream()
    restored = read_document(project.stream(force=True))
    assert restored.objects == project.document.objects
    assert restored.classes == project.document.classes
    assert restored.arrays == project.document.arrays
    assert restored.primitives == project.document.primitives


@pytest.mark.parametrize("wrapped", [False, True])
def test_not_a_number_values_leave_an_unchanged_project_as_it_was(
    wrapped: bool,
) -> None:
    root = panel_root()
    root.members.update(version=3, code=15)
    for payload in range(300):
        bits = struct.pack("<Q", 0x7FF8_0000_0000_0000 | payload)
        root.members[f"scale{payload}"] = struct.unpack("<d", bits)[0]
    original = serialize(root)
    if wrapped:
        original = system_b_download(original)
    project = Project(original)
    Project(original)
    assert not project.changed
    assert project.save() == original


@pytest.mark.parametrize("wrapped", [False, True])
def test_packaged_is_the_container_of_the_unchanged_project(wrapped: bool) -> None:
    data = system_b_download(stream()) if wrapped else stream()
    assert packaged(data) == Project(data).as_container()


def test_edit_preserves_unknown_sections_and_zip_entries_but_invalidates_image() -> (
    None
):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("rcpblob.tmp", stream())
        z.writestr("opaque.bin", b"keep me")
        z.comment = b"archive comment"
    original = Container(
        (
            Section(b"META", b"one"),
            Section(b"RCPX", archive.getvalue()),
            Section(b"SYSB", b"obsolete"),
            Section(b"META", b"two"),
        ),
        b"\0" * 8,
    ).write()
    project = Project(original)
    project.root.members["code"] = 18
    result = project.save()
    assert Project(result).root.members["code"] == 18
    sections = Container.read(result)
    assert [s.tag for s in sections.sections] == [b"META", b"RCPX", b"META"]
    assert sections.sections[0].data == b"one"
    assert sections.sections[-1].data == b"two"
    assert sections.trailer == b"\0" * 8
    with zipfile.ZipFile(io.BytesIO(sections.payload(b"RCPX"))) as z:
        assert z.read("opaque.bin") == b"keep me"
        assert z.comment == b"archive comment"
    project.root.members["code"] = 15
    assert project.save() == original


@pytest.mark.parametrize("suffix", [b"x", b"INVALID!", b"META\xff\xff\xff\xff"])
def test_damaged_container_is_not_writable(suffix: bytes) -> None:
    with pytest.raises(RcpError):
        Project(system_b_download(stream()).rstrip(b"\0") + suffix)


def test_duplicate_project_section_is_refused() -> None:
    data = system_b_download(stream())
    with pytest.raises(RcpError, match="duplicate"):
        Container.read(data + data)


def test_duplicate_zip_project_is_refused() -> None:
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("rcpblob.tmp", stream())
        with pytest.warns(UserWarning):
            z.writestr("rcpblob.tmp", stream())
    with pytest.raises(RcpError, match="duplicate"):
        Project(Container((Section(b"RCPX", archive.getvalue()),)).write())


def test_no_more_of_an_entry_is_unpacked_than_the_size_it_gives() -> None:
    data = understated("rcpblob.tmp", bytes(50_000_000), 100)
    container = Container((Section(b"RCPX", data),)).write()
    tracemalloc.start()
    try:
        with contextlib.suppress(RcpError):
            assert len(unpack_project(container)[1]) == 100
        assert tracemalloc.get_traced_memory()[1] < 5_000_000
    finally:
        tracemalloc.stop()


def test_custom_writer_limits_apply_to_output_and_reparse() -> None:
    document = read_document(stream())
    with pytest.raises(ValueError, match="limit"):
        write_document(document, Limits(size=32, records=100_000, cells=100_000))
    with pytest.raises(ValueError, match="record limit"):
        write_document(document, Limits(records=1))
    with pytest.raises(ValueError, match="collection limit"):
        write_document(document, Limits(cells=1))
    assert (
        read_document(write_document(document, Limits(records=100_000))).objects
        == document.objects
    )


@pytest.mark.parametrize("source", ["6136", "6936", "DI-9", "DI-10"])
def test_optional_original_projects(source: str) -> None:
    roots = tuple(Path(__file__).resolve().parents[3].glob(".*/rcp"))
    if not roots:
        pytest.skip("Local RCP projects are not installed")
    root = roots[0]
    if source.startswith("DI-"):
        archives = tuple(root.glob("*.knxproj"))
        if not archives:
            pytest.skip("Local project archive is not installed")
        with zipfile.ZipFile(archives[0]) as archive:
            candidates = [
                n
                for n in archive.namelist()
                if n.endswith(source + "_SystemBDownload.dat")
            ]
            if not candidates:
                pytest.skip("Local panel configuration is not installed")
            data = archive.read(candidates[0])
    else:
        candidates = tuple(root.glob(f"*{source}*.rcp"))
        if not candidates:
            pytest.skip("Local raw project is not installed")
        data = candidates[0].read_bytes()
    project = Project(data)
    assert project.save() == data
    restored = Project(project.stream(force=True))
    assert restored.document.objects == project.document.objects
    assert restored.document.classes == project.document.classes
    assert restored.document.arrays == project.document.arrays
    assert restored.document.primitives == project.document.primitives
    assert Project(project.as_container()).stream() == project.stream()


def test_invalid_section_length() -> None:
    with pytest.raises(RcpError, match="length"):
        Container.read(b"RCPX" + struct.pack("<I", 100) + b"x")


def test_unreferenced_records_are_kept_during_graph_reserialization() -> None:
    project = Project(stream())
    unused = max(project.document.objects) + 1
    project.document.objects[unused] = "opaque retained record"
    restored = Project(project.stream(force=True))
    assert restored.document.objects[unused] == "opaque retained record"
