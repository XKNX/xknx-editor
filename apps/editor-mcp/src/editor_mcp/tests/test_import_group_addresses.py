"""Importing a group address file over MCP, into the open project and as a new one."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.tests.server_support import _build, _data
from xknxeditor.app.plugins.project import code_page
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.settings import load_settings
from xknxeditor.proj.core.addressing import GroupAddressStyle

_ROOMS = (
    "No.;Name;Room;Address;Data type\n"
    "1;Ceiling;Kitchen;1/0/1;1.001\n"
    "2;Socket;Kitchen;1/0/2;Plug\n"
    "3;Lamp;Kitchen;32/0/2;\n"
    "4;Socket 2;Kitchen;1/0/2;\n"
    '"5;Fan;Kitchen;1/0/5;"\n'
)
_LEFT_OUT = {
    "invalid": ["32/0/2"],
    "repeated": ["1/0/2"],
    "left_out_columns": ["No.", "Room"],
    "unknown_types": ["Plug"],
    "swallowed": ["1/0/5"],
}


@pytest.fixture(name="built")
def fixture_built(tmp_path: Path) -> Iterator[tuple[Any, ProjectService]]:
    server, project = _build(tmp_path)
    yield server, project
    project.close()


def _table(tmp_path: Path, text: str) -> str:
    path = tmp_path / "table.csv"
    path.write_text(text, encoding="utf-8")
    return str(path)


def _names(project: ProjectService) -> dict[str, str]:
    return {ga.address: ga.name for ga in project.group_addresses}


async def test_import_into_the_open_project(
    tmp_path: Path, built: tuple[Any, ProjectService]
) -> None:
    server, project = built
    project.new(tmp_path / "p.xknx")
    project.create_group_address("1/0/1", "Old")
    (old,) = project.group_addresses
    async with Client(server) as client:
        result = await _data(
            client, "project_import_group_addresses", source=_table(tmp_path, _ROOMS)
        )
        assert result == {
            "added": 1,
            "updated": 1,
            "skipped": 0,
            "groups_described": 0,
            "size_mismatches": [],
            "encoding": "utf-8",
            "sample": None,
            "groups_renamed": [],
            "addresses_renamed": [
                {
                    "id": old.id,
                    "address": "1/0/1",
                    "old_name": "Old",
                    "new_name": "Ceiling",
                }
            ],
            **_LEFT_OUT,
        }
        assert _names(project) == {"1/0/1": "Ceiling", "1/0/2": "Socket 2"}
        await _data(client, "project_undo")
        assert _names(project) == {"1/0/1": "Old"}


async def test_every_renamed_group_and_address_is_returned(
    tmp_path: Path, built: tuple[Any, ProjectService]
) -> None:
    def table(name: str) -> str:
        rows = [f"1/-/-;{name}", f"1/0/-;{name} 0"]
        rows += [f"1/0/{n};{name} {n}" for n in range(1, 13)]
        return _table(tmp_path, "\n".join(["Address;Name", *rows, ""]))

    server, project = built
    project.new(tmp_path / "p.xknx")
    async with Client(server) as client:
        added = await _data(
            client, "project_import_group_addresses", source=table("Light")
        )
        assert added["groups_renamed"] == added["addresses_renamed"] == []
        result = await _data(
            client, "project_import_group_addresses", source=table("Heating")
        )
    (main,) = project.get_group_range_tree()
    assert result["groups_renamed"] == [
        {"id": main.id, "address": "1", "old_name": "Light", "new_name": "Heating"},
        {
            "id": main.children[0].id,
            "address": "1/0",
            "old_name": "Light 0",
            "new_name": "Heating 0",
        },
    ]
    assert [
        (r["address"], r["old_name"], r["new_name"])
        for r in result["addresses_renamed"]
    ] == [(f"1/0/{n}", f"Light {n}", f"Heating {n}") for n in range(1, 13)]


async def test_a_refused_file_changes_nothing(
    tmp_path: Path, built: tuple[Any, ProjectService]
) -> None:
    server, project = built
    source = _table(tmp_path, "Name;Address;Data type\nA;1/0/1;1.001\n")
    async with Client(server) as client:
        with pytest.raises(ToolError):
            await _data(client, "project_import_group_addresses", source=source)
        project.new(tmp_path / "p.xknx")
        with pytest.raises(ToolError, match="Name, Address, Central"):
            await _data(client, "project_import_group_addresses", source=source)
        with pytest.raises(ToolError, match="Name, Address, Central"):
            await _data(
                client,
                "project_new_from_group_addresses",
                source=source,
                dest=str(tmp_path / "new.xknx"),
            )
    assert project.group_addresses == []
    assert project.path == tmp_path / "p.xknx"
    assert not (tmp_path / "new.xknx").exists()


async def test_a_new_project_from_a_file(
    tmp_path: Path, built: tuple[Any, ProjectService]
) -> None:
    server, project = built
    dest = tmp_path / "new.xknx"
    async with Client(server) as client:
        result = await _data(
            client,
            "project_new_from_group_addresses",
            source=_table(tmp_path, _ROOMS),
            dest=str(dest),
        )
    assert result == {
        "open": True,
        "path": str(dest),
        "notices": [],
        "replaced_backups": [],
        "encoding": "utf-8",
        "sample": None,
        "added": 2,
        **_LEFT_OUT,
    }
    assert load_settings("app")["recent_files"][0] == str(dest)
    assert _names(project) == {"1/0/1": "Ceiling", "1/0/2": "Socket 2"}


# A middle group above 7 would be the first one of the next main group.
_GROUPS = (
    "Gruppenadresse;Name\n"
    "1/7/-;Garden\n"
    "1/7/1;Terrace\n"
    "1/8/-;Scenes\n"
    "1/8/1;Evening\n"
    "40/-/-;Far\n"
)


def _groups(project: ProjectService) -> dict[tuple[int, int], str]:
    """The names of the main and middle groups by their first and last address."""
    mains = project.get_group_range_tree()
    return {
        (group.range_start, group.range_end): group.name
        for main in mains
        for group in (main, *main.children)
    }


async def test_groups_that_cannot_exist_are_named_and_change_nothing(
    tmp_path: Path, built: tuple[Any, ProjectService]
) -> None:
    server, project = built
    project.new(tmp_path / "p.xknx")
    before = "2/-/-;Heating\n2/0/-;Valves\n2/0/1;Valve\n"
    async with Client(server) as client:
        source = _table(tmp_path, "Gruppenadresse;Name\n" + before)
        await _data(client, "project_import_group_addresses", source=source)
        source = _table(tmp_path, _GROUPS)
        result = await _data(client, "project_import_group_addresses", source=source)
    assert result["invalid"] == ["1/8/-", "1/8/1", "40/-/-"]
    groups = _groups(project)
    assert groups.keys() == {(2048, 4095), (3840, 4095), (4096, 6143), (4096, 4351)}
    assert groups[3840, 4095] == "Garden"
    assert groups[4096, 6143] == "Heating"
    assert groups[4096, 4351] == "Valves"
    assert _names(project) == {"1/7/1": "Terrace", "2/0/1": "Valve"}


async def test_groups_that_cannot_exist_are_not_in_a_new_project(
    tmp_path: Path, built: tuple[Any, ProjectService]
) -> None:
    server, project = built
    async with Client(server) as client:
        result = await _data(
            client,
            "project_new_from_group_addresses",
            source=_table(tmp_path, _GROUPS),
            dest=str(tmp_path / "new.xknx"),
        )
    assert result["invalid"] == ["1/8/-", "1/8/1", "40/-/-"]
    assert _groups(project).keys() == {(2048, 4095), (3840, 4095)}
    assert _names(project) == {"1/7/1": "Terrace"}


async def test_a_file_that_is_no_table(
    tmp_path: Path, built: tuple[Any, ProjectService]
) -> None:
    server, project = built
    project.new(tmp_path / "p.xknx")
    async with Client(server) as client:
        with pytest.raises(ToolError, match="No group addresses were found"):
            await _data(
                client,
                "project_import_group_addresses",
                source=_table(tmp_path, "PK\x03\x04\x00\r;\r"),
            )
    assert _names(project) == {}


async def test_descriptions_of_groups_are_taken_over(
    tmp_path: Path, built: tuple[Any, ProjectService]
) -> None:
    server, project = built
    project.new(tmp_path / "p.xknx")

    def descriptions() -> list[str]:
        (main,) = project.get_group_range_tree()
        return [main.description, *(middle.description for middle in main.children)]

    def source(main: str, middle: str) -> str:
        return _table(
            tmp_path,
            "Address;Name;Description\n"
            f"1/-/-;Light;{main}\n1/0/-;Hall;{middle}\n1/0/1;Lamp;\n",
        )

    async with Client(server) as client:
        path = source("All lamps", "Downstairs")
        result = await _data(client, "project_import_group_addresses", source=path)
        # Both groups are new.
        assert (result["added"], result["groups_described"]) == (1, 0)
        assert descriptions() == ["All lamps", "Downstairs"]
        path = source("", "Upstairs")
        result = await _data(client, "project_import_group_addresses", source=path)
        assert (result["updated"], result["groups_described"]) == (0, 1)
        assert descriptions() == ["All lamps", "Upstairs"]
        await _data(client, "project_undo")
        assert descriptions() == ["All lamps", "Downstairs"]


async def test_the_encoding_of_a_table_that_is_not_unicode(
    tmp_path: Path, built: tuple[Any, ProjectService], monkeypatch: pytest.MonkeyPatch
) -> None:
    server, project = built
    monkeypatch.setattr(code_page, "system_code_page", lambda: "cp1250")
    project.new(tmp_path / "p.xknx")
    path = tmp_path / "table.csv"
    path.write_bytes("Свет;1/0/1\n".encode("cp1251"))
    source = {"source": str(path)}
    async with Client(server) as client:
        result = await _data(client, "project_import_group_addresses", **source)
        assert result["encoding"] == "cp1250"
        await _data(client, "project_undo")
        with pytest.raises(ToolError, match=r"unknown encoding 'klingon'.*cp1250"):
            await _data(
                client, "project_import_group_addresses", **source, encoding="klingon"
            )
        assert _names(project) == {}
        result = await _data(
            client, "project_import_group_addresses", **source, encoding="windows-1251"
        )
        assert (result["encoding"], result["sample"]) == ("cp1251", "Свет")
        assert _names(project) == {"1/0/1": "Свет"}
        new = {**source, "dest": str(tmp_path / "new.xknx")}
        with pytest.raises(ToolError, match="unknown encoding"):
            await _data(
                client, "project_new_from_group_addresses", **new, encoding="klingon"
            )
        result = await _data(client, "project_new_from_group_addresses", **new)
        assert result["encoding"] == "cp1250"
        result = await _data(
            client, "project_new_from_group_addresses", **new, encoding="cp1251"
        )
        assert (result["encoding"], result["sample"]) == ("cp1251", "Свет")
        assert _names(project) == {"1/0/1": "Свет"}


async def test_free_addresses_make_no_groups_that_overlap(
    tmp_path: Path, built: tuple[Any, ProjectService]
) -> None:
    server, project = built
    project.new(tmp_path / "p.xknx", group_address_style=GroupAddressStyle.FREE)
    project.create_free_group_range(None, "Light", 1, 100)
    project.create_free_group_range(None, "Heating", 101, 200)
    source = _table(tmp_path, "Name;Address\nA;50\nB;150\nC;300\n")

    def groups() -> dict[tuple[int, int], list[int]]:
        return {
            (group.range_start, group.range_end): [
                ga.address for ga in group.group_addresses
            ]
            for group in project.get_group_range_tree()
        }

    async with Client(server) as client:
        await _data(client, "project_import_group_addresses", source=source)
        assert groups() == {
            (1, 100): [50],
            (101, 200): [150],
            (201, 65535): [300],
        }
        await _data(
            client,
            "project_new_from_group_addresses",
            source=source,
            dest=str(tmp_path / "new.xknx"),
        )
        assert groups() == {(1, 65535): [50, 150, 300]}
