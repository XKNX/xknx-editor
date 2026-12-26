"""Importing a group address file over MCP, into the open project and as a new one."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_gui.plugins.project.service import ProjectService
from editor_gui.settings import load_settings

from .test_server import _build, _data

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
    async with Client(server) as client:
        result = await _data(
            client, "project_import_group_addresses", source=_table(tmp_path, _ROOMS)
        )
        assert result == {"added": 1, "updated": 1, "skipped": 0, **_LEFT_OUT}
        assert _names(project) == {"1/0/1": "Ceiling", "1/0/2": "Socket 2"}
        await _data(client, "project_undo")
        assert _names(project) == {"1/0/1": "Old"}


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
        "added": 2,
        **_LEFT_OUT,
    }
    assert load_settings("app")["recent_files"][0] == str(dest)
    assert _names(project) == {"1/0/1": "Ceiling", "1/0/2": "Socket 2"}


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
