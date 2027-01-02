"""A function's ``DefaultGroupRange`` in the ``.knxproj`` export: written while the group range the
source named is there, left out once it is gone, also when a new one got its number."""

from __future__ import annotations

import re
import zipfile
from collections.abc import Callable
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from xknxeditor.proj import ProjectService, export_knxproj, import_knxproj
from xknxeditor.proj.models import Function


def _zero(path: Path) -> ET.Element:
    with zipfile.ZipFile(path) as archive:
        name = next(n for n in archive.namelist() if n.endswith("/0.xml"))
        return ET.fromstring(archive.read(name))


def _elements(root: ET.Element, tag: str) -> dict[str, ET.Element]:
    """The elements ``tag`` by name."""
    return {
        element.get("Name", ""): element
        for element in root.iter()
        if element.tag.rsplit("}", 1)[-1] == tag
    }


class _Imported:
    """An imported project whose function "Lamp" names the middle group "Lights" as its default
    group range. That has the highest id of all, as the main group "Ground" is before it."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        made = folder / "made.xknx"
        svc = ProjectService()
        pid = svc.create(made, "P-NEW")
        main = svc.create_group_range(pid, 0, None, "Ground", number=1)
        svc.create_group_range(pid, 0, main, "Lights", number=2)
        house = svc.create_space(pid, 0, "Building", "House")
        svc.create_function(pid, house, "FT-1", "Lamp")
        svc.close(pid)
        first = folder / "first.knxproj"
        export_knxproj(made, first, schema="23")
        source = folder / "source.knxproj"
        _as_source(first, source)
        self.source = _zero(source)
        self.file = folder / "imported.xknx"
        import_knxproj(source, self.file)
        self.svc = ProjectService()
        self.pid = self.svc.open(self.file)

    def range(self, name: str) -> int:
        ranges = list(self.svc.root_group_ranges(self.pid, 0))
        ranges += [child for main in ranges for child in main.children]
        return next(r.id for r in ranges if r.name == name)

    def add_range(self, name: str, number: int) -> None:
        self.svc.create_group_range(self.pid, 0, None, name, number=number)

    def exported(self) -> ET.Element:
        out = self.folder / "out.knxproj"
        export_knxproj(self.file, out, schema="23")
        return _zero(out)


def _as_source(exported: Path, dest: Path) -> None:
    """``exported`` as the project P-04BB, its function with a default group range."""
    with zipfile.ZipFile(exported) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    pid = next(n for n in members if n.endswith("/0.xml")).split("/")[0]
    lights = _elements(_zero(exported), "GroupRange")["Lights"].get("Id", "")
    with zipfile.ZipFile(dest, "w") as archive:
        for name, data in members.items():
            if name.endswith("/0.xml"):
                text, count = re.subn(
                    r"<((?:\w+:)?Function) ",
                    rf'<\1 DefaultGroupRange="{lights}" ',
                    data.decode(),
                )
                assert count == 1
                data = text.encode()
            if name.endswith((".xml", ".info")):
                data = data.replace(pid.encode(), b"P-04BB")
            archive.writestr(name.replace(pid, "P-04BB"), data)


@pytest.fixture
def project(tmp_path: Path) -> _Imported:
    return _Imported(tmp_path)


def _default(root: ET.Element, function: str = "Lamp") -> str | None:
    return _elements(root, "Function")[function].get("DefaultGroupRange")


def _range_ids(root: ET.Element) -> dict[str, str | None]:
    return {
        name: element.get("Id")
        for name, element in _elements(root, "GroupRange").items()
    }


def test_an_unchanged_project_keeps_it(project: _Imported) -> None:
    out = project.exported()
    assert _default(out) == _default(project.source) == _range_ids(out)["Lights"]
    assert _range_ids(out) == _range_ids(project.source)


def _rename(project: _Imported) -> None:
    project.svc.rename_group_range(project.pid, project.range("Lights"), "Lamps")


def _add(project: _Imported) -> None:
    project.add_range("Added", 5)


@pytest.mark.parametrize("edit", [_rename, _add])
def test_other_edits_keep_it(
    project: _Imported, edit: Callable[[_Imported], None]
) -> None:
    edit(project)
    out = project.exported()
    assert _default(out) == _default(project.source)
    assert _default(out) in _range_ids(out).values()


@pytest.mark.parametrize("removed", ["Lights", "Ground"])
def test_a_deleted_group_range_is_left_out(project: _Imported, removed: str) -> None:
    """Also when its main group is deleted with it."""
    project.svc.remove_group_range(project.pid, project.range(removed))
    out = project.exported()
    assert "Lights" not in _range_ids(out)
    assert _default(out) is None


def test_a_new_group_range_with_its_number_is_not_named(project: _Imported) -> None:
    project.svc.remove_group_range(project.pid, project.range("Lights"))
    project.add_range("Added", 5)
    out = project.exported()
    assert _range_ids(out)["Added"] == _range_ids(project.source)["Lights"]
    assert _default(out) is None


def test_undoing_the_deletion_brings_it_back(project: _Imported) -> None:
    project.svc.remove_group_range(project.pid, project.range("Lights"))
    assert _default(project.exported()) is None
    project.svc.undo(project.pid)
    out = project.exported()
    assert _default(out) == _default(project.source) == _range_ids(out)["Lights"]
    project.svc.redo(project.pid)
    assert _default(project.exported()) is None


def test_a_function_without_one_gets_none(project: _Imported) -> None:
    lamp = project.svc.row(project.pid, Function, 1)
    assert lamp is not None
    project.svc.create_function(project.pid, lamp.space_id, "FT-1", "Fan")
    out = project.exported()
    assert _default(out, "Fan") is None
    assert _default(out) is not None


def test_a_copied_function_follows_the_same_group_range(project: _Imported) -> None:
    """A copy (Paste Special, Extended Copy) has the text of its source."""
    lamp = project.svc.row(project.pid, Function, 1)
    assert lamp is not None
    copy = project.svc.create_function(project.pid, lamp.space_id, "FT-1", "Copy")
    fields = {"default_group_range": lamp.default_group_range}
    project.svc.set_fields(project.pid, [["function", copy, fields]])
    assert _default(project.exported(), "Copy") == _default(project.source)
    project.svc.remove_group_range(project.pid, project.range("Lights"))
    project.add_range("Added", 5)
    assert _default(project.exported(), "Copy") is None
