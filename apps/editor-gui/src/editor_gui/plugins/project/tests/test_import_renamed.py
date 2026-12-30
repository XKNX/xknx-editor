"""What the window says about the groups and group addresses an import gave another name."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from editor_gui.plugins.project.tests.group_address_import_support import (
    _import,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle

_UNCHANGED = "0 group addresses added, 0 updated."


@pytest.fixture(name="project")
def fixture_project(tmp_path: Path) -> Iterator[ProjectService]:
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "p.xknx")
    yield project
    project.close()


def _csv(folder: Path, *rows: str) -> Path:
    path = folder / "groups.csv"
    path.write_text("\n".join(["Address;Name", *rows, ""]), encoding="utf-8")
    return path


def _xml(folder: Path, main: str, middle: str, address: str) -> Path:
    path = folder / "groups.xml"
    path.write_text(
        '<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">'
        f'<GroupRange Name="{main}" RangeStart="2048" RangeEnd="4095">'
        f'<GroupRange Name="{middle}" RangeStart="2048" RangeEnd="2303">'
        f'<GroupAddress Name="{address}" Address="1/0/1" />'
        "</GroupRange></GroupRange></GroupAddress-Export>",
        encoding="utf-8",
    )
    return path


def _file(folder: Path, kind: str, main: str, middle: str, address: str) -> Path:
    if kind == "xml":
        return _xml(folder, main, middle, address)
    return _csv(folder, f"1/-/-;{main}", f"1/0/-;{middle}", f"1/0/1;{address}")


def _names(project: ProjectService) -> list[str]:
    (main,) = project.get_group_range_tree()
    (middle,) = main.children
    return [main.name, middle.name, *(ga.name for ga in middle.group_addresses)]


@pytest.mark.parametrize("kind", ["csv", "xml"])
def test_the_result_names_what_was_renamed(
    project: ProjectService, tmp_path: Path, kind: str
) -> None:
    def imported(main: str, middle: str, address: str) -> str:
        return _import(project, _file(tmp_path, kind, main, middle, address))

    # New groups and addresses are not renamed ones.
    assert imported("Light", "Ground Floor", "A") == (
        "1 group address added, 0 updated."
    )
    assert imported("Heating", "Basement", "A") == (
        f"{_UNCHANGED}\n"
        "2 groups got another name:\n"
        '1: "Light" -> "Heating"\n'
        '1/0: "Ground Floor" -> "Basement"'
    )
    steps = len(project.history())
    assert imported("Heating", "Cellar", "B") == (
        "0 group addresses added, 1 updated.\n"
        "1 group got another name:\n"
        '1/0: "Basement" -> "Cellar"\n'
        "1 group address got another name:\n"
        '1/0/1: "A" -> "B"'
    )
    # One step, as before.
    assert len(project.history()) == steps + 1
    project.undo()
    assert _names(project) == ["Heating", "Basement", "A"]
    project.redo()
    assert _names(project) == ["Heating", "Cellar", "B"]


@pytest.mark.parametrize("kind", ["csv", "xml"])
def test_the_same_or_an_empty_name_is_not_told(
    project: ProjectService, tmp_path: Path, kind: str
) -> None:
    _import(project, _file(tmp_path, kind, "Light", "Hall", "A"))
    assert _import(project, _file(tmp_path, kind, "Light", "Hall", "A")) == _UNCHANGED
    assert _import(project, _file(tmp_path, kind, "", "", "")) == _UNCHANGED
    assert _names(project) == ["Light", "Hall", "A"]


def test_only_the_first_ones_are_named(project: ProjectService, tmp_path: Path) -> None:
    def table(name: str, count: int) -> Path:
        return _csv(
            tmp_path,
            "1/-/-;Main",
            *(f"1/{n}/-;{name} {n}" for n in range(count)),
            *(f"1/0/{n};{name} {n}" for n in range(1, count + 1)),
        )

    _import(project, table("Old", 7))
    five = _import(project, table("New", 5))
    assert "more" not in five
    seven = _import(project, table("Newer", 7)).splitlines()
    assert seven[1:8] == [
        "7 groups got another name:",
        *(f'1/{n}: "New {n}" -> "Newer {n}"' for n in range(5)),
        "+ 2 more",
    ]
    assert seven[8:] == [
        "7 group addresses got another name:",
        *(f'1/0/{n}: "New {n}" -> "Newer {n}"' for n in range(1, 6)),
        "+ 2 more",
    ]


def test_an_address_twice_in_the_file_is_told_once(
    project: ProjectService, tmp_path: Path
) -> None:
    project.create_group_address("1/0/1", "A")
    project.create_group_address("1/0/2", "C")
    # The last name counts; 1/0/2 has its own again, and 1/0/3 is new.
    path = _csv(
        tmp_path,
        "1/0/1;X",
        "1/0/1;B",
        "1/0/2;Y",
        "1/0/2;C",
        "1/0/3;D",
        "1/0/3;E",
    )
    result = project.import_group_addresses(path)
    assert [entry[1:] for entry in result.addresses_renamed] == [("1/0/1", "A", "B")]
    assert result.groups_renamed == []


def test_a_group_of_the_free_style_is_told_by_its_addresses(
    project: ProjectService, tmp_path: Path
) -> None:
    project.new(tmp_path / "free.xknx", group_address_style=GroupAddressStyle.FREE)
    project.create_free_group_range(None, "Light", 1, 100)
    path = tmp_path / "free.xml"
    path.write_text(
        '<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">'
        '<GroupRange Name="Heating" RangeStart="1" RangeEnd="100">'
        '<GroupAddress Name="A" Address="5" />'
        "</GroupRange></GroupAddress-Export>",
        encoding="utf-8",
    )
    result = project.import_group_addresses(path)
    assert [entry[1:] for entry in result.groups_renamed] == [
        ("1-100", "Light", "Heating")
    ]
