"""Tests for round-tripping per-device ``<ModuleInstances>`` and ``<BinaryData>``.

``xknxproject`` surfaces neither the module ``Arguments``/``RepeatIndex`` nor a DeviceInstance's
``<BinaryData>`` (where DCAs persist state, e.g. the MDT DALI ``DaliGC16-Backup-Store``). The
importer captures both from the raw project XML and the exporter re-emits them, so module-based
devices (and DCA state) survive an import -> export cycle across all manufacturers.

ETS stores a BinaryData payload as a raw file ``P-XXXX/BinaryData/{Id}.dat`` (not inline ``<Data>``),
with the ``0.xml`` element carrying only ``Id``/``Name``/``RefId``/``DoNotCopy``; the ``.dat`` files
are covered by the project-folder signature. These tests exercise the reader (inline and external),
the writer, the signature coverage, and a full export -> reimport round-trip.
"""

import base64
import io
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import Session
from xknxproject.zip.extractor import ArchivePath

from xknxeditor.proj import ProjectService, export_knxproj, import_knxproj
from xknxeditor.proj.core import _dll_signer, knxproj_import
from xknxeditor.proj.core.knxproj_export import _encode_binary_name
from xknxeditor.proj.core.knxproj_signing import verify_directory_signature
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Device, DeviceBinaryData, ModuleInstance, Project

_NS = "http://knx.org/xml/project/23"
_BLOB = b"<device/>\x00\xff"  # arbitrary bytes incl. a NUL and a high byte, to prove byte fidelity


def _zero_xml(binary: str) -> str:
    """A minimal installation XML with one DeviceInstance: a module instance (args + repeat index)
    and a ``<BinaryData>`` block whose entry is provided as ``binary`` (an inline-``<Data>`` entry or
    a self-closing entry that points at an external ``.dat`` file)."""
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="{_NS}">
  <Project Id="P-01"><Installations><Installation><Topology><Area Address="1"><Line Address="1">
    <DeviceInstance Id="P-01-0_DI-1" Address="1">
      <ModuleInstances>
        <ModuleInstance Id="MD-1_M-2_MI-1" RefId="MD-1_M-2" RepeatIndex="215x1 216x1">
          <Arguments>
            <Argument RefId="MD-1_A-1" Value="46"/>
            <Argument RefId="MD-1_A-2" Value="71"/>
          </Arguments>
        </ModuleInstance>
      </ModuleInstances>
      <BinaryData>{binary}</BinaryData>
    </DeviceInstance>
  </Line></Area></Topology></Installation></Installations></Project>
</KNX>
"""


class _FakeContents:
    """Duck-types the bits of xknxproject's ``KNXProjContents`` the reader uses: ``open_project_0``
    plus the ``project_path`` used for external files."""

    def __init__(self, zero_xml: bytes, files: dict[str, bytes] | None = None) -> None:
        self._zero = zero_xml
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("P-01/0.xml", zero_xml)
            for rel, data in (files or {}).items():
                zf.writestr(f"P-01/{rel}", data)
        buf.seek(0)
        self.project_path = ArchivePath(zipfile.ZipFile(buf), "P-01/")

    def open_project_0(self) -> io.BytesIO:
        return io.BytesIO(self._zero)


def test_encode_binary_name_matches_ets() -> None:
    # Id encoding: letters/digits kept, else ".XX" (uppercase hex) per UTF-8 byte.
    assert _encode_binary_name("DaliGC16-Backup-Store") == "DaliGC16.2DBackup.2DStore"
    assert _encode_binary_name("a b") == "a.20b"  # space 0x20
    assert _encode_binary_name("Kanäle-1") == "Kanäle.2D1"  # umlaut is a letter -> kept


def test_read_device_extras_parses_modules_and_inline_binary() -> None:
    inline = (
        '<BinaryData Id="P-01-0_DI-1_X" Name="DaliGC16-Backup-Store">'
        f"<Data>{base64.b64encode(_BLOB).decode()}</Data></BinaryData>"
    )
    extras = knxproj_import._read_device_extras(
        _FakeContents(_zero_xml(inline).encode())
    )

    mods = extras.module_args["P-01-0_DI-1"]
    assert mods["MD-1_M-2_MI-1"] == (
        "215x1 216x1",
        [{"ref_id": "MD-1_A-1", "value": "46"}, {"ref_id": "MD-1_A-2", "value": "71"}],
    )
    (entry,) = extras.binary_data["P-01-0_DI-1"]
    assert (entry.name, entry.data) == ("DaliGC16-Backup-Store", _BLOB)


def test_read_binary_data_from_external_dat_file() -> None:
    # ETS 6.4 form: <BinaryData> has no <Data>; the payload lives in BinaryData/{Id}.dat.
    entry_id = "P-01-0_DI-1_DaliGC16.2DBackup.2DStore"
    elem = (
        f'<BinaryData Id="{entry_id}" Name="DaliGC16-Backup-Store" DoNotCopy="false"/>'
    )
    contents = _FakeContents(
        _zero_xml(elem).encode(),
        files={f"BinaryData/{entry_id}.dat": _BLOB},
    )
    extras = knxproj_import._read_device_extras(contents)
    (entry,) = extras.binary_data["P-01-0_DI-1"]
    assert entry.name == "DaliGC16-Backup-Store"
    assert entry.data == _BLOB  # read from the external .dat file
    assert entry.do_not_copy is False


@contextmanager
def _session(path: Path) -> Iterator[Session]:
    """A session on the project file that leaves no connection open."""
    engine = make_engine(url_for(path))
    try:
        with Session(engine) as session:
            yield session
    finally:
        engine.dispose()


def _project_with_module_and_binary(tmp_path: Path) -> Path:
    """Build a project via the public API, then attach a module instance + a binary blob directly
    (there is no public API for those), and return the ``.xknx`` path."""
    src = tmp_path / "src.xknx"
    svc = ProjectService()
    pid = svc.create(src, "P-BM")
    seg = svc.create_line(pid, svc.create_area(pid, 0, 2, "A"), 1, "L")
    segment_id = next(
        line.segments[0].id
        for area in svc.topology(pid, 0).areas
        for line in area.lines
        if line.id == seg
    )
    device_id = svc.add_device(
        pid,
        segment_id,
        "M-9_H-1_P-1",
        address=5,
        name="Dev",
        hardware2program_ref_id="M-9_H-1_HP-1",
    )
    svc.close(pid)

    with _session(src) as session:
        device = session.get(Device, device_id)
        assert device is not None
        device.module_instances.append(
            ModuleInstance(
                instance_id="M-9_A-1_MD-1_M-2_MI-1",
                ref_id="M-9_A-1_MD-1",
                repeat_index="215x1 216x1",
                arguments=[
                    {"ref_id": "MD-1_A-1", "value": "46"},
                    {"ref_id": "MD-1_A-2", "value": "71"},
                ],
            )
        )
        device.binary_data.append(
            DeviceBinaryData(name="DaliGC16-Backup-Store", data=_BLOB)
        )
        session.commit()
    return src


def test_export_emits_external_binary_data_and_signs_it(tmp_path: Path) -> None:
    src = _project_with_module_and_binary(tmp_path)
    out = tmp_path / "out.knxproj"
    export_knxproj(src, out)

    with zipfile.ZipFile(out) as zf:
        names = zf.namelist()
        pid = next(n for n in names if n.endswith("/0.xml")).split("/")[0]
        xml = zf.read(f"{pid}/0.xml").decode("utf-8")
        # ETS id form: {DeviceInstanceId}_{encoded Name}; '-' -> '.2D'. No inline <Data>.
        expected_id = f"{pid}-0_DI-1_DaliGC16.2DBackup.2DStore"
        assert 'Name="DaliGC16-Backup-Store"' in xml
        # project/20 spells the copy flag "AutoCopy" (ETS treats it as DoNotCopy); /23 uses DoNotCopy.
        assert 'AutoCopy="false"' in xml
        assert "<Data>" not in xml
        dat = f"{pid}/BinaryData/{expected_id}.dat"
        assert dat in names
        assert zf.read(dat) == _BLOB  # payload is the raw bytes

        # The folder signature must cover the .dat file (ETS signs the folder recursively).
        folder = {
            n[len(pid) + 1 :]: zf.read(n) for n in names if n.startswith(pid + "/")
        }
        assert f"BinaryData/{expected_id}.dat" in folder
        assert verify_directory_signature(folder, zf.read(f"{pid}.signature"))


def test_binary_data_and_modules_survive_full_roundtrip(tmp_path: Path) -> None:
    src = _project_with_module_and_binary(tmp_path)
    out = tmp_path / "out.knxproj"
    export_knxproj(src, out)
    round_path = tmp_path / "round.xknx"
    import_knxproj(out, round_path)

    with Session(make_engine(url_for(round_path))) as session:
        device = session.query(Device).one()
        (blob,) = device.binary_data
        assert (blob.name, blob.data) == ("DaliGC16-Backup-Store", _BLOB)
        (mi,) = device.module_instances
        assert mi.repeat_index == "215x1 216x1"
        assert mi.arguments == [
            {"ref_id": "MD-1_A-1", "value": "46"},
            {"ref_id": "MD-1_A-2", "value": "71"},
        ]


_KEPT_FILES = {
    "UserFiles/plan.pdf": b"%PDF-1.4 plan",
    "AddinData/0B5C/settings.bin": b"\x01\x02\x03",
}


def test_capture_project_files_skips_generated_files() -> None:
    files = {
        **_KEPT_FILES,
        "project.xml": b"<KNX/>",
        "1.xml": b"<KNX/>",
        "BinaryData/P-01-0_DI-1_X.dat": _BLOB,
    }
    blob = knxproj_import._capture_project_files(  # pyright: ignore[reportPrivateUsage]
        _FakeContents(_zero_xml("").encode(), files)
    )
    assert blob is not None
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        assert {name: zf.read(name) for name in zf.namelist()} == _KEPT_FILES


def test_capture_project_files_of_a_protected_project_root() -> None:
    # A protected project's folder is the root of its inner archive; folder entries, the
    # binary data folder in any case and the generated files are skipped, nested
    # "BinaryData" folders below another folder are kept.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("0.xml", b"<KNX/>")
        zf.writestr("Project.xml", b"<KNX/>")
        zf.writestr("UserFiles/", b"")
        zf.writestr("UserFiles/a.txt", b"a")
        zf.writestr("binarydata/x.dat", b"x")
        zf.writestr("AddinData/BinaryData/b.bin", b"b")
    buf.seek(0)
    contents = SimpleNamespace(project_path=ArchivePath(zipfile.ZipFile(buf)))

    blob = knxproj_import._capture_project_files(contents)  # pyright: ignore[reportPrivateUsage, reportArgumentType]

    assert blob is not None
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        assert {name: zf.read(name) for name in zf.namelist()} == {
            "UserFiles/a.txt": b"a",
            "AddinData/BinaryData/b.bin": b"b",
        }


def test_capture_project_files_without_other_files_is_none() -> None:
    contents = _FakeContents(_zero_xml("").encode(), {"BinaryData/x.dat": _BLOB})

    assert knxproj_import._capture_project_files(contents) is None  # pyright: ignore[reportPrivateUsage]


def test_read_project_file_of_a_missing_file_is_none() -> None:
    contents = _FakeContents(_zero_xml("").encode())

    assert knxproj_import._read_project_file(contents, "BinaryData/x.dat") is None  # pyright: ignore[reportPrivateUsage]
    assert knxproj_import._read_project_file(contents, "BinaryData") is None  # pyright: ignore[reportPrivateUsage]


def _keep_files(src: Path, files: dict[str, bytes]) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for rel, data in files.items():
            zf.writestr(rel, data)
    with _session(src) as session:
        project = session.query(Project).one()
        project.imported_project_files = buffer.getvalue()
        session.commit()


def _exported_folder(out: Path) -> tuple[str, dict[str, bytes], dict[str, bytes]]:
    """The project id, its folder's files and all the members of an export."""
    with zipfile.ZipFile(out) as zf:
        members = {name: zf.read(name) for name in zf.namelist()}
    pid = next(n for n in members if n.endswith("/0.xml")).split("/")[0]
    folder = {
        n[len(pid) + 1 :]: data
        for n, data in members.items()
        if n.startswith(pid + "/")
    }
    return pid, folder, members


def test_export_writes_kept_project_files_and_signs_them(tmp_path: Path) -> None:
    src = _project_with_module_and_binary(tmp_path)
    _keep_files(src, _KEPT_FILES)
    out = tmp_path / "out.knxproj"
    export_knxproj(src, out)

    with zipfile.ZipFile(out) as zf:
        names = zf.namelist()
        pid = next(n for n in names if n.endswith("/0.xml")).split("/")[0]
        for rel, data in _KEPT_FILES.items():
            assert zf.read(f"{pid}/{rel}") == data
        folder = {
            n[len(pid) + 1 :]: zf.read(n) for n in names if n.startswith(pid + "/")
        }
        assert verify_directory_signature(folder, zf.read(f"{pid}.signature"))


@pytest.mark.parametrize("schema", ["20", "23"])
@pytest.mark.parametrize("name", ["план.pdf", "図面.pdf", "pla\u0308n.pdf"])
def test_export_signs_a_file_name_outside_the_sort_table(
    tmp_path: Path, schema: str, name: str
) -> None:
    src = _project_with_module_and_binary(tmp_path)
    _keep_files(src, {f"UserFiles/{name}": b"plan"})
    out = tmp_path / "out.knxproj"

    result = export_knxproj(src, out, schema=schema)

    pid, folder, members = _exported_folder(out)
    assert folder[f"UserFiles/{name}"] == b"plan"
    assert verify_directory_signature(folder, members[f"{pid}.signature"])
    assert result.signed
    assert result.unverifiable_folders == []
    assert result.unverifiable_files == []


def test_export_signs_several_decomposed_umlauts(tmp_path: Path) -> None:
    src = _project_with_module_and_binary(tmp_path)
    names = ("u\u0308bersicht.pdf", "o\u0308lheizung.pdf", "plan.pdf")
    _keep_files(src, {f"UserFiles/{name}": b"x" for name in names})

    result = export_knxproj(src, tmp_path / "out.knxproj")

    assert result.signed
    assert result.unverifiable_files == []


def test_export_reports_file_names_it_cannot_order(tmp_path: Path) -> None:
    src = _project_with_module_and_binary(tmp_path)
    kept = {f"UserFiles/{name}": name.encode() for name in ("план.pdf", "схема.pdf")}
    _keep_files(src, {**kept, "UserFiles/plan.pdf": b"plan"})
    out = tmp_path / "out.knxproj"
    signer = Mock(return_value=b"certificate")

    result = export_knxproj(src, out, certificate_signer=signer)

    pid, folder, members = _exported_folder(out)
    # the files keep their names and content
    assert {rel: folder[rel] for rel in kept} == kept
    assert result.unverifiable_folders == [pid]
    assert result.unverifiable_files == sorted(f"{pid}/{rel}" for rel in kept)
    assert not result.signed
    # no certificate for a signature that is probably wrong
    signer.assert_not_called()
    assert not result.certificate
    assert ".validation" not in members


def test_export_takes_the_signature_of_the_installed_tool_for_such_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Assembly:
        def SignDirectory(self, path: str, casing: bool, excluded: object) -> None:
            Path(f"{path}.signature").write_bytes(b"genuine")

    monkeypatch.setattr(_dll_signer, "_load_signer", _Assembly)
    src = _project_with_module_and_binary(tmp_path)
    _keep_files(src, {"UserFiles/план.pdf": b"1", "UserFiles/схема.pdf": b"2"})
    out = tmp_path / "out.knxproj"
    signer = Mock(return_value=b"certificate")

    result = export_knxproj(src, out, certificate_signer=signer)

    pid, _folder, members = _exported_folder(out)
    assert members[f"{pid}.signature"] == b"genuine"
    signer.assert_called_once_with(pid, b"genuine", f"{pid}.certificate")
    assert result.signed
    assert result.certificate
    assert result.unverifiable_folders == []
