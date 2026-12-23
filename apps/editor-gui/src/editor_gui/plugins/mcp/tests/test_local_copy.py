"""A project on a network drive that another computer changed too: an MCP client is told, and
chooses the version to go on with, without any dialog."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError

from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.tests._damage import damaged_page, damaged_text

from .test_server import _build, _data


@pytest.mark.parametrize(
    ("choice", "address"), [("local", "1/1/1"), ("network", "2/2/2")]
)
async def test_a_client_settles_two_changed_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, choice: str, address: str
) -> None:
    mcp, project = _build(tmp_path)
    copies = tmp_path / "copies"
    copies.mkdir()
    monkeypatch.setattr(project, "_mirror_dir", lambda: copies)
    home = tmp_path / "net" / "p.xknx"
    home.parent.mkdir()
    # Changed on another computer.
    changed = tmp_path / "changed.xknx"
    project.new(changed)
    project.create_group_address(address="2/2/2", name="theirs")
    project.close()
    monkeypatch.setattr(
        ProjectService,
        "_needs_mirror",
        lambda _self, path: Path(path).parent == home.parent,
    )

    async with Client(mcp) as client:
        created = await _data(client, "project_new", path=str(home))
        assert created["notices"] == []
        assert (await _data(client, "project_status"))["local_copy"] is True
        closed = await _data(client, "project_close")
        assert closed == {"status": "closed", "network_file": "written", "notices": []}

        opened = await _data(client, "project_open", path=str(home))
        assert opened["notices"] == []
        await _data(client, "project_create_group_address", address="1/1/1")
        shutil.copyfile(changed, home)
        closed = await _data(client, "project_close")
        assert closed["network_file"] == "conflict"
        assert str(home) in closed["notices"][0]

        with pytest.raises(ToolError, match=r"LocalCopyConflict.*on_conflict"):
            await client.call_tool("project_open", {"path": str(home)})
        status = await _data(client, "project_status")
        assert (status["open"], status["local_copy"]) == (False, False)

        opened = await _data(client, "project_open", path=str(home), on_conflict=choice)
        (kept,) = [p for p in home.parent.iterdir() if p != home]
        assert str(kept) in opened["notices"][0]
        assert [ga.address for ga in project.group_addresses] == [address]


def _on_a_drive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[FastMCP, ProjectService, Path]:
    """The server, the project and the path of a project file on a network drive."""
    mcp, project = _build(tmp_path)
    home, copies = tmp_path / "net" / "p.xknx", tmp_path / "copies"
    home.parent.mkdir()
    copies.mkdir()
    monkeypatch.setattr(project, "_mirror_dir", lambda: copies)
    monkeypatch.setattr(project, "_needs_mirror", lambda path: path == home)
    return mcp, project, home


async def test_the_building_of_a_new_project_is_named_after_the_file_on_the_drive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, _project, home = _on_a_drive(tmp_path, monkeypatch)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(home))
        assert (await _data(client, "project_status"))["local_copy"] is True
        (building,) = (await _data(client, "project_spaces"))["items"]
        assert building["name"] == home.stem


async def test_a_client_is_told_that_the_local_copy_is_damaged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, project, home = _on_a_drive(tmp_path, monkeypatch)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(home))
        copy = project.working_path
        assert copy is not None
        await _data(client, "project_close")
        damaged_page(copy)
        damaged = copy.read_bytes()
        opened = await _data(client, "project_open", path=str(home))
        status = await _data(client, "project_status")
    assert status["open"]
    (kept,) = [p for p in home.parent.iterdir() if p != home]
    assert kept.read_bytes() == damaged
    (notice,) = opened["notices"]
    assert "is damaged" in notice
    assert str(kept) in notice


async def test_a_damaged_local_copy_is_not_written_to_the_drive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, project, home = _on_a_drive(tmp_path, monkeypatch)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(home))
        copy = project.working_path
        assert copy is not None
        await _data(client, "project_close")
        intact = home.read_bytes()
        damaged_text(copy)
        with pytest.raises(
            ToolError, match=r"in the editor's log\. No project is open"
        ):
            await client.call_tool("project_open", {"path": str(home)})
        status = await _data(client, "project_status")
    assert not status["open"]
    assert home.read_bytes() == intact


async def test_a_client_is_told_which_file_could_not_be_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, project, home = _on_a_drive(tmp_path, monkeypatch)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(home))
        copy = project.working_path
        assert copy is not None
        await _data(client, "project_close")
        # The drive is gone, and the local copy is damaged.
        home.unlink()
        damaged_page(copy)
        with pytest.raises(ToolError) as caught:
            await client.call_tool("project_open", {"path": str(home)})
        assert str(caught.value) == (
            f"{home} could not be opened. The editor's local copy of it is damaged. "
            "No project is open now."
        )
        with pytest.raises(ToolError, match="cannot be read") as caught:
            await client.call_tool(
                "project_open", {"path": str(home), "on_conflict": "network"}
            )
    assert "No project is open" not in str(caught.value)
