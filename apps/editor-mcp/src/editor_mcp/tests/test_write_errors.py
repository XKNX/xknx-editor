"""A project file that cannot be written or read: the MCP client gets a message it can use."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.tests.server_support import _build, _data
from xknxeditor.app.plugins.project.tests._damage import (
    damaged_page,
    damaged_text,
    garbage,
    undecodable_schema,
)
from xknxeditor.app.plugins.project.tests._missing_drive import CODES, drive_gone


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps an open file in its place")
async def test_change_that_cannot_be_written(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    path = tmp_path / "p.xknx"
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(path))
        path.unlink()
        with pytest.raises(ToolError) as caught:
            await client.call_tool("project_create_group_address", {"address": "1/1/1"})
        batch = await _data(
            client,
            "project_batch",
            operations=[{"op": "create_group_address", "params": {"address": "1/1/1"}}],
        )
    for text in (str(caught.value), batch["results"][0]["error"]):
        assert f"the project file {path} was renamed, moved or deleted" in text
        assert "File > Save As…" in text
        assert "SQL" not in text
    assert project.is_open


@pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="permissions do not stop this user from writing",
)
async def test_write_protected_project_is_told_on_opening(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    path = tmp_path / "p.xknx"
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(path))
        assert (await _data(client, "project_status"))["read_only"] is None
        project.close()
        path.chmod(0o444)
        opened = await _data(client, "project_open", path=str(path))
        status = await _data(client, "project_status")
    assert "is write-protected" in opened["read_only"]
    assert status["read_only"] == opened["read_only"]


@pytest.mark.parametrize(
    ("damage", "reason"),
    [
        (garbage, "damaged or is not a project file"),
        (damaged_page, "damaged or is not a project file"),
        (damaged_text, "The reason is in the editor's log"),
    ],
)
async def test_a_damaged_project_is_told_and_does_not_stay_open(
    tmp_path: Path, damage: Callable[[Path], None], reason: str
) -> None:
    mcp, project = _build(tmp_path)
    path = tmp_path / "p.xknx"
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(path))
        await _data(client, "project_new", path=str(tmp_path / "other.xknx"))
        damage(path)
        with pytest.raises(ToolError) as caught:
            await client.call_tool("project_open", {"path": str(path)})
        status = await _data(client, "project_status")
    text = str(caught.value)
    assert str(path) in text
    assert reason in text
    for raw in ("sqlite3", "SQL", "sqlalche.me"):
        assert raw not in text
    assert "No project is open now." in text
    assert not status["open"]
    assert not project.is_open


async def test_an_intact_project_is_not_called_damaged_without_its_suffix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, project = _build(tmp_path)

    def fail() -> None:
        raise ValueError("no product data")

    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        project.close()
        monkeypatch.setattr(project, "_import_product_data", fail)
        with pytest.raises(ToolError) as caught:
            await client.call_tool("project_open", {"path": str(tmp_path / "p")})
    assert str(caught.value) == (
        f"{tmp_path / 'p.xknx'} could not be opened. The reason is in the editor's log. "
        "No project is open now."
    )


async def test_the_open_project_stays_when_a_damaged_one_fails_before_it_is_closed(
    tmp_path: Path,
) -> None:
    mcp, _ = _build(tmp_path)
    path, other = tmp_path / "p.xknx", tmp_path / "other.xknx"
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(path))
        await _data(client, "project_new", path=str(other))
        undecodable_schema(path)
        with pytest.raises(ToolError) as caught:
            await client.call_tool("project_open", {"path": str(path)})
        status = await _data(client, "project_status")
    assert str(caught.value) == (
        f"{path} could not be opened. The file is damaged or is not a project file."
    )
    assert status["path"] == str(other)


async def test_a_missing_or_wrong_password_is_told_as_such(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    path, other = tmp_path / "p.xknx", tmp_path / "other.xknx"
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(path))
        project.set_project_password("geheim")
        await _data(client, "project_new", path=str(other))
        with pytest.raises(ToolError, match="ProjectPasswordRequired"):
            await client.call_tool("project_open", {"path": str(path)})
        with pytest.raises(ToolError, match="InvalidProjectPassword"):
            await client.call_tool(
                "project_open", {"path": str(path), "password": "falsch"}
            )
        status = await _data(client, "project_status")
    assert status["path"] == str(other)


@pytest.mark.parametrize("code", CODES)
async def test_a_missing_drive_is_told_like_in_the_window(
    tmp_path: Path, code: int
) -> None:
    mcp, project = _build(tmp_path)
    path = tmp_path / "p.xknx"
    texts: list[str] = []
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(path))
        await _data(client, "project_create_group_address", address="1/1/1")
        with drive_gone(project, code):
            for tool, arguments in (
                ("project_create_group_address", {"address": "1/1/2"}),
                ("project_list_group_addresses", {}),
                ("project_undo", {}),
            ):
                with pytest.raises(ToolError) as caught:
                    await client.call_tool(tool, arguments)
                texts.append(str(caught.value))
    for text in texts:
        assert text == (
            f"ProjectUnreachableError: The project file {path} cannot be reached. Connect its "
            "drive again, then open the project again."
        )


async def test_a_drive_gone_while_a_project_is_opened_leaves_none_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, project = _build(tmp_path)
    path = tmp_path / "p.xknx"

    def fail() -> None:
        with drive_gone(project):
            assert project.group_addresses

    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(path))
        project.close()
        monkeypatch.setattr(project, "_import_product_data", fail)
        with pytest.raises(ToolError, match="could not be opened"):
            await client.call_tool("project_open", {"path": str(path)})
    assert not project.is_open


async def test_a_new_project_that_cannot_take_its_place_is_told(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, project = _build(tmp_path)

    def refuse(*_: object) -> None:
        raise PermissionError("in use")

    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "before.xknx"))
        with monkeypatch.context() as patch:
            patch.setattr(
                "xknxeditor.app.plugins.project.service_mixins.project_file.os.replace",
                refuse,
            )
            with pytest.raises(ToolError) as caught:
                await client.call_tool(
                    "project_new", {"path": str(tmp_path / "Haus 2.0")}
                )
    named = str(tmp_path / "Haus 2.0.xknx")
    assert str(caught.value) == f"cannot write {named!r}: in use"
    assert project.path == tmp_path / "before.xknx"


async def test_names_with_a_dot_get_their_extension(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        made = await _data(client, "project_new", path=str(tmp_path / "Haus 2.0"))
        assert made["path"] == str(tmp_path / "Haus 2.0.xknx")
        project.create_group_address(address="1/2/3", name="Licht")
        exported = await _data(
            client, "project_export_group_addresses", dest=str(tmp_path / "GA 2.0")
        )
        assert exported["dest"] == str(tmp_path / "GA 2.0.xml")
        assert (tmp_path / "GA 2.0.xml").is_file()
        # Saved without it by an earlier version.
        project.close()
        (tmp_path / "Haus 2.0.xknx").rename(tmp_path / "Haus 2.0")
        opened = await _data(client, "project_open", path=str(tmp_path / "Haus 2.0"))
    assert opened["path"] == str(tmp_path / "Haus 2.0")
