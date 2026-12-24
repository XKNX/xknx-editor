"""The project service adds nothing with a number KNX does not have (#1052); a project that has
one already is imported and edited as before."""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

import pytest

from packages.proj.tests.project_model_fixture import knxproj_fixture
from xknxeditor.proj import ProjectService, import_knxproj
from xknxeditor.proj.core.events import CreateArea


def _project(tmp_path: Path) -> tuple[ProjectService, str]:
    svc = ProjectService()
    return svc, svc.create(tmp_path / "p.xknx", "P-0C01")


def _areas(svc: ProjectService, pid: str) -> list[int]:
    return sorted(area.address for area in svc.topology(pid, 0).areas)


def _segment(svc: ProjectService, pid: str) -> int:
    return svc.topology(pid, 0).areas[0].lines[0].segments[0].id


@pytest.mark.parametrize("number", [16, 99, -1])
def test_an_area_and_a_line_are_numbered_0_to_15(tmp_path: Path, number: int) -> None:
    svc, pid = _project(tmp_path)
    before = _areas(svc, pid)
    area_id = svc.topology(pid, 0).areas[0].id
    with pytest.raises(ValueError, match=f"area number {number} is not .* 0 to 15"):
        svc.create_area(pid, 0, number, "")
    with pytest.raises(ValueError, match=f"line number {number} is not .* 0 to 15"):
        svc.create_line(pid, area_id, number, "")
    assert _areas(svc, pid) == before
    assert svc.new_line_media(pid, 0, number, 0) == []
    assert svc.new_line_media(pid, 0, 1, number) == []


def test_a_line_needs_its_area(tmp_path: Path) -> None:
    svc, pid = _project(tmp_path)
    with pytest.raises(KeyError, match="No area with id 999"):
        svc.create_line(pid, 999, 1, "")


@pytest.mark.parametrize("number", [256, -1])
def test_a_device_is_numbered_0_to_255(tmp_path: Path, number: int) -> None:
    svc, pid = _project(tmp_path)
    segment = _segment(svc, pid)
    with pytest.raises(ValueError, match="not between 0 and 255"):
        svc.add_device(pid, segment, "M-0001_H-1_P-1", address=number)
    device = svc.add_device(pid, segment, "M-0001_H-1_P-1", address=255)
    with pytest.raises(ValueError, match="not between 0 and 255"):
        svc.move_device(pid, device, segment, number)
    svc.move_device(pid, device, segment, 0)


@pytest.mark.parametrize("address", [0, -1, 65536])
def test_a_group_address_is_1_to_65535(tmp_path: Path, address: int) -> None:
    svc, pid = _project(tmp_path)
    with pytest.raises(ValueError, match="not between 1 and 65535"):
        svc.create_group_address(pid, 0, address, "")
    group = svc.create_group_range(pid, 0, None, "Main", 0)
    assert group is not None
    with pytest.raises(ValueError, match="not between 1 and 65535"):
        svc.create_group_address_in(pid, group, address, "")
    assert svc.used_group_addresses(pid, 0) == set()


def test_a_project_with_such_a_number_is_imported(tmp_path: Path) -> None:
    source = tmp_path / "source.knxproj"
    with (
        zipfile.ZipFile(knxproj_fixture()) as original,
        zipfile.ZipFile(source, "w") as copy,
    ):
        for info in original.infolist():
            data = original.read(info)
            if info.filename.endswith("/0.xml"):
                data, count = re.subn(
                    rb'(<Area [^>]*Address=")1"', rb'\g<1>99"', data, count=1
                )
                assert count == 1
            copy.writestr(info, data)
    dest = tmp_path / "dest.xknx"
    import_knxproj(source, dest)
    svc = ProjectService()
    pid = svc.open(dest)
    assert 99 in _areas(svc, pid)
    area = next(a for a in svc.topology(pid, 0).areas if a.address == 99)
    svc.rename_area(pid, area.id, "Old")
    svc.create_line(pid, area.id, 9, "")
    # And it can get a right number.
    svc.set_topology_address(pid, "area", area.id, 9)
    assert 99 not in _areas(svc, pid)


def test_a_step_of_an_earlier_version_is_undone_and_redone(tmp_path: Path) -> None:
    svc, pid = _project(tmp_path)
    state = svc._state(pid)  # pyright: ignore[reportPrivateUsage]
    installation = svc.topology(pid, 0).id
    state.store.append(CreateArea(installation_id=installation, address=99, name=""))
    svc.undo(pid)
    assert 99 not in _areas(svc, pid)
    svc.redo(pid)
    assert 99 in _areas(svc, pid)
