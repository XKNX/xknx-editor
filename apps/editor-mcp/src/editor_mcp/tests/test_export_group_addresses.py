"""The group address export of the File menu over MCP: XML or CSV, and what CSV cannot hold."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.tests.server_support import _build, _data
from xknxeditor.app.plugins.project.tests._replaced_file import (
    HOW,
    not_on_windows,
    take_file,
)
from xknxeditor.proj.core.ga_export import read_group_address_file


async def test_csv_names_what_loses_characters(tmp_path: Path) -> None:
    server, project = _build(tmp_path)
    project.new(tmp_path / "p.xknx")
    project.create_group_address("1/0/1", "Światło")
    project.create_group_address("1/0/2", "Küche")
    project.rename_group_range(project.get_group_range_tree()[0].id, "Φώτα")
    dest = tmp_path / "ga.csv"
    try:
        async with Client(server) as client:
            result = await _data(
                client,
                "project_export_group_addresses",
                dest=str(dest),
                file_format="csv",
                csv_layout="1/1",
                csv_separator="semicolon",
                csv_header=True,
            )
    finally:
        project.close()

    assert result["status"] == "exported"
    assert result["dest"] == str(dest)
    assert result["count"] == 2
    assert result["lossy_group_addresses"] == 1
    assert result["lossy_groups"] == 1
    assert "xml" in result["warning"]
    lines = dest.read_bytes().decode("cp1252").splitlines()
    assert lines[0].startswith('"Group name";"Address";')
    assert '"?wiat?o";"1/0/1";"";"";"";"";"Auto"' in lines


@pytest.mark.parametrize("file_format", ["xml", "csv"])
async def test_no_warning_when_nothing_is_lost(
    tmp_path: Path, file_format: str
) -> None:
    server, project = _build(tmp_path)
    project.new(tmp_path / "p.xknx")
    name = "Światło" if file_format == "xml" else "Küche"
    project.create_group_address("1/0/1", name)
    try:
        async with Client(server) as client:
            result = await _data(
                client,
                "project_export_group_addresses",
                dest=str(tmp_path / "ga"),
                file_format=file_format,
            )
    finally:
        project.close()

    # A name without an ending gets that of the format.
    dest = tmp_path / f"ga.{file_format}"
    assert result == {"status": "exported", "dest": str(dest), "count": 1}
    assert [a.name for a in read_group_address_file(dest).addresses] == [name]


@not_on_windows
@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize("file_format", ["xml", "csv"])
async def test_the_open_project_is_exported_without_its_file(
    tmp_path: Path, file_format: str, how: str
) -> None:
    server, project = _build(tmp_path)
    path = tmp_path / "p.xknx"
    project.new(path)
    project.create_group_address("1/0/1", "Open")
    take_file(path, how)
    dest = tmp_path / f"ga.{file_format}"
    try:
        async with Client(server) as client:
            result = await _data(
                client,
                "project_export_group_addresses",
                dest=str(dest),
                file_format=file_format,
            )
    finally:
        project.close()
    assert result["count"] == 1
    assert [a.name for a in read_group_address_file(dest).addresses] == ["Open"]


async def test_a_project_without_group_addresses_is_refused(tmp_path: Path) -> None:
    server, project = _build(tmp_path)
    project.new(tmp_path / "p.xknx")
    dest = tmp_path / "ga.xml"
    try:
        async with Client(server) as client:
            with pytest.raises(ToolError, match="no group addresses"):
                await _data(client, "project_export_group_addresses", dest=str(dest))
    finally:
        project.close()
    assert not dest.exists()
