"""What ETS keeps with a project: its project and contract number, which the editor only shows, and
its comment, which can be changed."""

from __future__ import annotations

import zipfile
from collections.abc import Iterator
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj import export_knxproj
from xknxeditor.proj.core.rich_text import Span, parse_rich_text, rich_text_rtf

_FIXTURE = (
    Path(__file__).parents[8]
    / "packages/proj/tests/fixtures/xknx_test_project_no_password.knxproj"
)
_ETS_COMMENT = r"{\rtf1\ansi\pard From \b ETS\b0\par Second line\par}"
_CHANGED = (
    (Span("Größe "), Span("bold", bold=True), Span(" plain")),
    (),
    (Span("last", italic=True, underline=True),),
)


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    yield proj
    proj.close()


def _from_ets(target: Path) -> Path:
    """The fixture project with both numbers and a comment."""
    with zipfile.ZipFile(_FIXTURE) as source, zipfile.ZipFile(target, "w") as out:
        for name in source.namelist():
            data = source.read(name)
            if name.endswith("/project.xml"):
                changed = data.replace(
                    b'Comment=""',
                    f'Comment="{_ETS_COMMENT}" ProjectNumber="4711"'
                    ' ContractNumber="AB-99"'.encode(),
                )
                assert changed != data
                data = changed
            out.writestr(name, data)
    return target


def _information(archive: Path) -> dict[str, str]:
    """The attributes of ``ProjectInformation`` in the ``project.xml`` of ``archive``."""
    with zipfile.ZipFile(archive) as file:
        name = next(n for n in file.namelist() if n.endswith("/project.xml"))
        root = ET.fromstring(file.read(name))
    found = next(e for e in root.iter() if e.tag.endswith("}ProjectInformation"))
    return dict(found.attrib)


def _numbers(project: ProjectService) -> tuple[str, str]:
    info = project.get_project_metadata()
    assert info is not None
    return info.project_number, info.contract_number


def test_an_imported_project_has_its_numbers_and_comment(
    project: ProjectService, tmp_path: Path
) -> None:
    project.import_knxproj(_from_ets(tmp_path / "ets.knxproj"), tmp_path / "a.xknx")
    assert _numbers(project) == ("4711", "AB-99")
    assert project.comment("project", 0) == _ETS_COMMENT


@pytest.mark.parametrize("imported", [False, True], ids=["new", "imported"])
def test_a_project_without_them_has_empty_ones(
    project: ProjectService, tmp_path: Path, imported: bool
) -> None:
    if imported:
        project.import_knxproj(_FIXTURE, tmp_path / "a.xknx")
    else:
        project.new(tmp_path / "a.xknx")
    assert _numbers(project) == ("", "")
    assert project.comment("project", 0) == ""


def test_an_unchanged_project_is_exported_with_the_same_information(
    project: ProjectService, tmp_path: Path
) -> None:
    source = _from_ets(tmp_path / "ets.knxproj")
    project.import_knxproj(source, tmp_path / "a.xknx")
    assert _numbers(project) == ("4711", "AB-99")
    project.close()
    export_knxproj(tmp_path / "a.xknx", tmp_path / "out.knxproj")
    before, after = _information(source), _information(tmp_path / "out.knxproj")
    # The export counts the ids it gives.
    before.pop("LastUsedPuid", None)
    after.pop("LastUsedPuid", None)
    assert after == before


def test_a_changed_comment_survives_undo_redo_export_and_import(
    project: ProjectService, tmp_path: Path
) -> None:
    project.import_knxproj(_from_ets(tmp_path / "ets.knxproj"), tmp_path / "a.xknx")
    changed = rich_text_rtf(_CHANGED)
    steps = len(project.history())
    project.set_comment("project", 0, changed)
    assert len(project.history()) == steps + 1
    assert project.comment("project", 0) == changed
    assert project.undo()
    assert project.comment("project", 0) == _ETS_COMMENT
    assert project.redo()
    assert project.comment("project", 0) == changed
    project.close()

    export_knxproj(tmp_path / "a.xknx", tmp_path / "out.knxproj")
    project.import_knxproj(tmp_path / "out.knxproj", tmp_path / "b.xknx")
    again = project.comment("project", 0)
    assert again == changed
    assert parse_rich_text(again) == _CHANGED
    assert _numbers(project) == ("4711", "AB-99")
