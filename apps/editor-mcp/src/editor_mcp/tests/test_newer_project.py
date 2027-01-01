"""A project that a newer version of the editor has written: an MCP client is told, and chooses
between a copy and the project itself; a step it does not know is not undone."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.tests.server_support import _build, _data
from xknxeditor.app.plugins.project import local_copy
from xknxeditor.app.plugins.project.messages import S as PROJECT_S
from xknxeditor.app.plugins.project.service_mixins import project_file
from xknxeditor.proj import NewerProject, ProjectStorageError
from xknxeditor.proj.db import SCHEMA_VERSION, is_newer


def _made_newer(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")


async def test_a_client_opens_a_copy_or_the_project(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    path, other = tmp_path / "house.xknx", tmp_path / "other.xknx"
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(path))
        await _data(client, "project_create_group_address", address="1/1/1")
        await _data(client, "project_new", path=str(other))
        _made_newer(path)
        before = path.read_bytes()

        with pytest.raises(ToolError, match=r"NewerProject.*newer="):
            await client.call_tool("project_open", {"path": str(path)})
        assert project.path == other
        assert path.read_bytes() == before

        for name in ("house (copy).xknx", "house (copy) (2).xknx"):
            opened = await _data(client, "project_open", path=str(path), newer="copy")
            copy = tmp_path / name
            assert opened["path"] == str(copy)
            assert str(copy) in opened["notices"][0]
            assert [ga.address for ga in project.group_addresses] == ["1/1/1"]
            await _data(client, "project_create_group_address", address="1/1/2")
            assert path.read_bytes() == before
            assert is_newer(copy)

        opened = await _data(client, "project_open", path=str(path), newer="anyway")
        assert opened["path"] == str(path)
        assert opened["notices"] == []
        await _data(client, "project_close")


async def test_the_password_is_asked_for_before_a_copy_is_made(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    path = tmp_path / "house.xknx"
    project.new(path)
    project.set_project_password("secret")
    project.close()
    _made_newer(path)
    async with Client(mcp) as client:
        with pytest.raises(ToolError, match="password"):
            await client.call_tool("project_open", {"path": str(path), "newer": "copy"})
        assert list(tmp_path.glob("house*")) == [path]
        opened = await _data(
            client, "project_open", path=str(path), newer="copy", password="secret"
        )
        assert opened["path"] == str(tmp_path / "house (copy).xknx")
        await _data(client, "project_close")


def test_a_copy_that_cannot_be_made(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project open before stays open."""
    _mcp, project = _build(tmp_path)
    path, other = tmp_path / "house.xknx", tmp_path / "other.xknx"
    project.new(path)
    project.new(other)
    _made_newer(path)

    def full(*_args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(
        "xknxeditor.app.plugins.project.service_mixins.project_file.copy_atomic", full
    )
    with pytest.raises(ProjectStorageError, match="disk full"):
        project.open(path, newer="copy")
    assert project.path == other
    project.close()


def _left_by_a_crash(path: Path) -> None:
    """Leave ``path`` as a crash does in the middle of writing: with changed pages and the journal
    that takes them back."""
    whole = path.read_bytes()
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute("PRAGMA cache_size = 1")
        db.execute("PRAGMA cache_spill = 1")
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE half (x)")
        db.executemany("INSERT INTO half VALUES (?)", [(b"x" * 4000,)] * 200)
        torn, journal = path.read_bytes(), Path(f"{path}-journal").read_bytes()
        db.execute("ROLLBACK")
    assert torn != whole
    path.write_bytes(torn)
    Path(f"{path}-journal").write_bytes(journal)


def test_a_project_a_crash_left_half_written(tmp_path: Path) -> None:
    _mcp, project = _build(tmp_path)
    path = tmp_path / "house.xknx"
    project.new(path)
    project.create_group_address(address="1/1/1", name="Light")
    project.close()
    _made_newer(path)
    _left_by_a_crash(path)
    with pytest.raises(NewerProject):
        project.open(path, newer=None)
    before = path.read_bytes()
    project.open(path, newer="copy")
    assert [ga.address for ga in project.group_addresses] == ["1/1/1"]
    assert path.read_bytes() == before
    assert Path(f"{path}-journal").exists()
    project.close()


def test_another_editor_copies_at_the_same_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mcp, project = _build(tmp_path)
    path = tmp_path / "house.xknx"
    project.new(path)
    project.close()
    _made_newer(path)
    theirs = tmp_path / "house (copy).xknx"

    def copy_to_read(*args: Any, **more: Any) -> None:
        theirs.write_bytes(b"theirs")
        local_copy.copy_to_read(*args, **more)

    monkeypatch.setattr(project_file, "copy_to_read", copy_to_read)
    project.open(path, newer="copy")
    assert project.path == tmp_path / "house (copy) (2).xknx"
    assert theirs.read_bytes() == b"theirs"
    project.close()


@pytest.mark.parametrize("newer", [False, True])
def test_a_restored_backup_of_a_newer_version(tmp_path: Path, newer: bool) -> None:
    _mcp, project = _build(tmp_path)
    path, backup = tmp_path / "house.xknx", tmp_path / "backup.xknx"
    project.new(path)
    project.copy_to(backup)
    if newer:
        _made_newer(backup)
    project.take_notices()
    project.replace_with(backup, None)
    texts = [text for _kind, text in project.take_notices()]
    assert (PROJECT_S.NEWER_BACKUP in texts) is newer
    assert is_newer(path) is newer
    project.close()


async def test_a_step_of_a_newer_version_is_not_undone(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    path = tmp_path / "house.xknx"
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(path))
        start = (await _data(client, "project_history"))["items"]
        await _data(client, "project_create_group_address", address="1/1/1")
        await _data(client, "project_close")
        with closing(sqlite3.connect(path)) as db, db:
            ((step, data),) = db.execute(
                "SELECT id, data FROM events ORDER BY id DESC LIMIT 1"
            )
            db.execute(
                "UPDATE events SET data = ? WHERE id = ?",
                (json.dumps({**json.loads(data), "later": 1}), step),
            )
        await _data(client, "project_open", path=str(path))
        with pytest.raises(ToolError, match="newer version"):
            await client.call_tool("project_undo", {})
        with pytest.raises(ToolError, match="newer version"):
            await client.call_tool(
                "project_jump_to", {"event_id": start[0]["id"] if start else 0}
            )
        assert [ga.address for ga in project.group_addresses] == ["1/1/1"]
        # What is done here can be undone.
        await _data(client, "project_create_group_address", address="1/1/2")
        assert (await _data(client, "project_undo"))["undone"] is True
        await _data(client, "project_close")
