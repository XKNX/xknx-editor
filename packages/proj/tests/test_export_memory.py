"""An export holds the product data packed: unpacked, that of a large project is hundreds of MB."""

from __future__ import annotations

import threading
import tracemalloc
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from xknxeditor.proj import ExportCancelled, export_knxproj
from xknxeditor.proj.core import knxproj_export
from xknxeditor.proj.core.packed_members import PackedMembers, pack
from xknxeditor.proj.core.product_data import store_rows, zip_members
from xknxeditor.proj.core.service import ProjectService
from xknxeditor.proj.core.zip_copy import stored_data
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Project

# pyright: reportPrivateUsage=false

_MB = 1024 * 1024
_PROGRAMS = 24
_PROGRAM_SIZE = 4 * _MB


def _knx(content: str, created_by: str = "ETS6", version: str = "6.3.7959.0") -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<KNX xmlns="http://knx.org/xml/project/23" CreatedBy="{created_by}" '
        f'ToolVersion="{version}">{content}</KNX>'
    ).encode()


def _application(number: int, size: int, created_by: str) -> bytes:
    lines = "".join(f'<Parameter Id="P-{n}" Text="Channel {n}"/>' for n in range(500))
    program = f"<ApplicationProgram Id='M-0001_A-{number:04}'>"
    repeated = lines * (size // len(lines))
    return _knx(f"{program}{repeated}</ApplicationProgram>", created_by)


def _members(number: int, size: int, created_by: str) -> dict[str, bytes]:
    hardware = f"M-0001_H-{number}"
    return {
        f"M-0001/M-0001_A-{number:04}.xml": _application(number, size, created_by),
        "M-0001/Hardware.xml": _knx(
            f'<Hardware><Hardware Id="{hardware}"><Products>'
            f'<Product Id="{hardware}_P-1"/></Products><Hardware2Programs>'
            f'<Hardware2Program Id="{hardware}_HP-1">'
            f'<ApplicationProgramRef RefId="M-0001_A-{number:04}"/>'
            "</Hardware2Program></Hardware2Programs></Hardware></Hardware>",
            created_by,
        ),
    }


def _project(tmp_path: Path, created_by: str, *, imported: bool = False) -> Path:
    """A project with the product data of :data:`_PROGRAMS` programs."""
    source = tmp_path / "source.xknx"
    service = ProjectService()
    service.close(service.create(source, "P-0001"))
    engine = make_engine(url_for(source))
    with Session(engine) as session:
        if imported:
            members: dict[str, bytes] = {}
            for number in range(_PROGRAMS):
                members |= _members(number, _PROGRAM_SIZE, created_by)
            session.query(Project).one().imported_product_members = zip_members(members)
        else:
            for number in range(_PROGRAMS):
                row = zip_members(_members(number, _PROGRAM_SIZE, created_by))
                store_rows(session, {f"M-0001_H-{number}_HP-1": ([], row)})
        session.commit()
    engine.dispose()
    return source


def _peak(run: Callable[[], object]) -> int:
    """The most memory ``run`` holds at a time, in bytes."""
    tracemalloc.start()
    try:
        run()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


@pytest.mark.parametrize("imported", [False, True], ids=["added", "imported"])
@pytest.mark.parametrize("created_by", ["ETS6", "CvNext"], ids=["as it is", "healed"])
def test_an_export_does_not_hold_all_product_data_unpacked(
    tmp_path: Path, created_by: str, imported: bool
) -> None:
    """Neither when the files are written as they are, nor when each is changed for the archive."""
    source = _project(tmp_path, created_by, imported=imported)
    out = tmp_path / "out.knxproj"

    peak = _peak(lambda: export_knxproj(source, out, schema="23"))

    with zipfile.ZipFile(out) as archive:
        sizes = [i.file_size for i in archive.infolist() if "_A-" in i.filename]
        assert archive.testzip() is None
    assert len(sizes) == _PROGRAMS
    assert sum(sizes) > 0.9 * _PROGRAMS * _PROGRAM_SIZE
    assert peak < sum(sizes) / 2


def test_removing_unused_products_does_not_hold_them_unpacked(tmp_path: Path) -> None:
    source = _project(tmp_path, "ETS6", imported=True)
    out = tmp_path / "out.knxproj"
    peak = _peak(
        lambda: export_knxproj(source, out, schema="23", remove_unused_products=True)
    )
    with zipfile.ZipFile(out) as archive:
        assert not [name for name in archive.namelist() if name.startswith("M-")]
    assert peak < _PROGRAMS * _PROGRAM_SIZE / 2


def _packed_data(archive: Path, name: str) -> bytes:
    with zipfile.ZipFile(archive) as opened:
        data = stored_data(opened, opened.getinfo(name))
    assert data is not None
    return data


def test_a_file_written_as_it_is_is_not_packed_again(tmp_path: Path) -> None:
    """The archive has the packed data of the project, here packed better than the export does."""
    source = tmp_path / "source.xknx"
    service = ProjectService()
    service.close(service.create(source, "P-0001"))
    members = _members(1, 100_000, "ETS6") | {"M-0001/Baggages/a.png": b"image" * 999}
    product_data = tmp_path / "members.zip"
    with zipfile.ZipFile(
        product_data, "w", zipfile.ZIP_DEFLATED, compresslevel=9
    ) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    engine = make_engine(url_for(source))
    with Session(engine) as session:
        project = session.query(Project).one()
        project.imported_product_members = product_data.read_bytes()
        session.commit()
    engine.dispose()
    out = tmp_path / "out.knxproj"

    export_knxproj(source, out, schema="23")

    program = "M-0001/M-0001_A-0001.xml"
    for name in members:
        assert _packed_data(out, name) == _packed_data(product_data, name)
    assert pack(members[program]).data != _packed_data(out, program)


def test_a_product_file_deleted_after_it_was_read_is_exported(tmp_path: Path) -> None:
    source = tmp_path / "source.xknx"
    service = ProjectService()
    service.close(service.create(source, "P-0001"))
    product = tmp_path / "product.knxprod"
    members = _members(1, 100_000, "ETS6")
    product.write_bytes(zip_members(members))

    def catalog(*_devices: object) -> tuple[PackedMembers, None, bool]:
        with zipfile.ZipFile(product) as archive:
            files = PackedMembers.of_archive(archive, archive.namelist())
        product.write_bytes(b"another version, half written")
        product.unlink()
        return files, None, True

    out = tmp_path / "out.knxproj"
    export_knxproj(source, out, schema="23", catalog_sources=catalog)
    with zipfile.ZipFile(out) as archive:
        assert {name: archive.read(name) for name in members} == members


@pytest.mark.parametrize("how", ["cancelled", "failed"])
def test_an_export_ended_while_packing_leaves_the_existing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    """The product data is packed before the archive is begun. No thread goes on with it."""
    source = _project(tmp_path, "CvNext")
    out = tmp_path / "out.knxproj"
    out.write_bytes(b"previous export")
    healed: list[int] = []
    heal = knxproj_export._heal_manufacturer_member

    def count(data: bytes, schema: str) -> bytes:
        healed.append(len(data))
        if how == "failed" and len(healed) == 3:
            raise MemoryError
        return heal(data, schema)

    monkeypatch.setattr(knxproj_export, "_heal_manufacturer_member", count)
    with pytest.raises(ExportCancelled if how == "cancelled" else MemoryError):
        export_knxproj(
            source,
            out,
            schema="23",
            cancelled=lambda: how == "cancelled" and len(healed) >= 3,
        )

    assert len(healed) < _PROGRAMS
    assert out.read_bytes() == b"previous export"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["out.knxproj", "source.xknx"]
    assert not [t for t in threading.enumerate() if t.name.startswith("export-pack")]
