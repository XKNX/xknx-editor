"""MCP tools for the backups of the open project: settings, create, list, pin, check, export,
compare, restore and delete, as in File > Backups."""

from __future__ import annotations

import errno
import os
import re
import shutil
import sqlite3
from collections.abc import AsyncIterator, Generator
from contextlib import asynccontextmanager, closing, contextmanager
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data
from packages.proj.tests.project_model_fixture import knxproj_fixture
from xknxeditor.app import exit_notes
from xknxeditor.app import settings as app_settings
from xknxeditor.app.plugins.backups import service as service_mod
from xknxeditor.app.plugins.backups import settings as backup_settings
from xknxeditor.app.plugins.backups.store import read_backup, write_backup
from xknxeditor.app.plugins.backups.tests.damage import damage, halve_page
from xknxeditor.app.plugins.backups.tests.secure_device import (
    PASSWORD,
    SERIAL_NUMBERS,
    add_device,
    give_key,
    held,
    scan_certificates,
    scan_in_another_project,
)
from xknxeditor.app.plugins.project.service_mixins.project_file import DeviceWithKey
from xknxeditor.app.plugins.project.tests.filter_table_unloaded_devices_support import (
    _lose_product,
    _two_lines,
)

_needs_permissions = pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="permissions do not stop this user from writing",
)


@pytest.fixture(autouse=True)
def _config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "config"
    folder.mkdir()
    monkeypatch.setattr(app_settings, "config_dir", lambda: folder)
    monkeypatch.setattr(backup_settings, "config_dir", lambda: folder)


def _server(tmp_path: Path, *, with_backups: bool = True) -> tuple[Any, Any]:
    ctx = _build_ctx(tmp_path)
    if not with_backups:
        ctx.backups = None
    return build_server(ctx), ctx


async def _error(client: Client, tool: str, match: str, **args: Any) -> None:
    with pytest.raises(Exception, match=match):
        await client.call_tool(tool, args)


async def test_restore_tells_whose_keys_the_backup_does_not_have(
    tmp_path: Path,
) -> None:
    mcp, ctx = _server(tmp_path)
    project, path = ctx.api.project, tmp_path / "home.xknx"
    async with Client(mcp) as client:
        await _data(client, "backup_set_settings", folder=str(tmp_path / "backups"))
        await _data(client, "project_new", path=str(path))
        made = await _data(client, "backup_create")
        key = give_key(project, path)
        (device,) = project.unloaded_devices
        there = await _data(client, "backup_create")

        with pytest.raises(Exception, match="without_keys=true") as error:
            await client.call_tool(
                "backup_restore", {"path": made["path"], "password": PASSWORD}
            )
        label = f"{device.individual_address} Sensor (node_id {device.node_id})"
        assert label in str(error.value)
        assert key not in str(error.value)
        assert len((await _data(client, "backup_list"))["backups"]) == 2

        # A new key of a device the backup has is kept without a question.
        new = give_key(project, path)
        restored = await client.call_tool("backup_restore", {"path": there["path"]})
        assert held(project) == [new, key]
        assert new not in str(restored) and "enc1:" not in str(restored)

        await _data(client, "backup_restore", path=made["path"], without_keys=True)
        assert project.unloaded_devices == []
        backups = (await _data(client, "backup_list"))["backups"]
        assert (backups[0]["kind"], backups[0]["pinned"]) == ("restore", True)


async def test_restore_keeps_scanned_certificates(tmp_path: Path) -> None:
    mcp, ctx = _server(tmp_path)
    project = ctx.api.project
    async with Client(mcp) as client:
        await _data(client, "backup_set_settings", folder=str(tmp_path / "backups"))
        await _data(client, "project_new", path=str(tmp_path / "home.xknx"))
        made = await _data(client, "backup_create")
        scan_certificates(project)
        await _data(client, "backup_restore", path=made["path"])
        assert len(project.device_certificate_list()) == 2


@pytest.mark.parametrize("damaged", [False, True])
async def test_restore_tells_the_certificates_it_leaves_out(
    tmp_path: Path, damaged: bool
) -> None:
    """Of a project that was imported over the one of the backup."""
    mcp, ctx = _server(tmp_path)
    project, path = ctx.api.project, tmp_path / "home.xknx"
    async with Client(mcp) as client:
        await _data(client, "backup_set_settings", folder=str(tmp_path / "backups"))
        await _data(client, "project_new", path=str(path))
        made = await _data(client, "backup_create")
        scan_in_another_project(project, path)
        arguments: dict[str, Any] = {"path": made["path"]}
        if damaged:
            project.close()
            damage(path, "function_group_addresses")
            project.open(path, PASSWORD)
            arguments["over_damaged"] = True
        with pytest.raises(Exception, match="without_keys=true") as error:
            await client.call_tool("backup_restore", arguments)
        told = str(error.value)
        assert (
            f"device certificates of the serial numbers: {', '.join(SERIAL_NUMBERS)}"
            in told
        )
        assert "KNX Secure keys of" not in told and "node_id" not in told
        assert len(project.device_certificate_list()) == 2

        await _data(client, "backup_restore", **arguments, without_keys=True)
        assert project.device_certificate_list() == []
        assert project.project_password is None
        if not damaged:
            newest = (await _data(client, "backup_list"))["backups"][0]
            assert (newest["kind"], newest["pinned"]) == ("restore", True)


async def test_restore_does_not_name_the_node_id_another_device_has(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, ctx = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "backup_set_settings", folder=str(tmp_path / "backups"))
        await _data(client, "project_new", path=str(tmp_path / "home.xknx"))
        made = await _data(client, "backup_create")
        lost = [
            DeviceWithKey(41, "", "Old", "00FA00000001", id_reused=True),
            DeviceWithKey(42, "1.1.6", "Sensor"),
        ]
        monkeypatch.setattr(ctx.api.project, "keys_lost_by", lambda *_: lost)
        with pytest.raises(Exception, match="without_keys=true") as error:
            await client.call_tool("backup_restore", {"path": made["path"]})
        assert "Old (00FA00000001) (removed), 1.1.6 Sensor (node_id 42)" in str(
            error.value
        )
        assert "41" not in str(error.value).replace(made["path"], "")


@pytest.mark.parametrize("table", ["function_group_addresses", "project_origins"])
async def test_restore_over_a_damaged_project(tmp_path: Path, table: str) -> None:
    mcp, ctx = _server(tmp_path)
    project, path = ctx.api.project, tmp_path / "home.xknx"
    async with Client(mcp) as client:
        await _data(client, "backup_set_settings", folder=str(tmp_path / "backups"))
        await _data(client, "project_new", path=str(path))
        made = await _data(client, "backup_create")
        await _data(client, "project_set_name", name="Changed")
        project.close()
        damage(path, table)
        project.open(path)
        content = path.read_bytes()

        with pytest.raises(Exception, match=r"project file .* is damaged") as error:
            await client.call_tool("backup_restore", {"path": made["path"]})
        assert "The backup is intact, and nothing was changed" in str(error.value)
        assert "over_damaged=true" in str(error.value)
        assert "without_keys" not in str(error.value)
        assert path.read_bytes() == content
        assert len((await _data(client, "backup_list"))["backups"]) == 1

        restored = await _data(
            client, "backup_restore", path=made["path"], over_damaged=True
        )
        assert Path(restored["damaged_file_kept"]).read_bytes() == content
        assert restored["devices_to_download"] == []
        assert restored["devices_to_download_complete"] is False
        assert project.get_project_metadata().name != "Changed"

        # It is not damaged any more: over_damaged changes nothing then.
        await _data(client, "project_set_name", name="Changed")
        again = await _data(
            client, "backup_restore", path=made["path"], over_damaged=True
        )
        assert again["damaged_file_kept"] is None
        assert again["devices_to_download_complete"] is True
        assert len((await _data(client, "backup_list"))["backups"]) == 2


@pytest.mark.parametrize("readable", [True, False])
async def test_restore_over_a_damaged_project_with_keys(
    tmp_path: Path, readable: bool
) -> None:
    mcp, ctx = _server(tmp_path)
    project, path = ctx.api.project, tmp_path / "home.xknx"
    async with Client(mcp) as client:
        await _data(client, "backup_set_settings", folder=str(tmp_path / "backups"))
        await _data(client, "project_new", path=str(path))
        made = await _data(client, "backup_create")
        key = give_key(project, path)
        damage(path, "function_group_addresses" if readable else "devices")
        told = r"Sensor \(node_id" if readable else "keys in the damaged file cannot be"

        for arguments, needed in (
            ({}, "pass over_damaged=true and without_keys=true, only"),
            ({"over_damaged": True}, "pass without_keys=true, only"),
            ({"without_keys": True}, "pass over_damaged=true, only"),
        ):
            with pytest.raises(Exception, match=told) as error:
                await client.call_tool(
                    "backup_restore", {"path": made["path"], **arguments}
                )
            assert needed in str(error.value)
            assert key not in str(error.value)

        await _data(
            client,
            "backup_restore",
            path=made["path"],
            over_damaged=True,
            without_keys=True,
        )
        assert project.unloaded_devices == []


async def test_restore_over_a_damaged_project_with_a_part_of_the_keys(
    tmp_path: Path,
) -> None:
    mcp, ctx = _server(tmp_path)
    project, path = ctx.api.project, tmp_path / "home.xknx"
    async with Client(mcp) as client:
        await _data(client, "backup_set_settings", folder=str(tmp_path / "backups"))
        await _data(client, "project_new", path=str(path))
        made = await _data(client, "backup_create")
        give_key(project, path, "First")
        add_device(project, path, *(f"Plain {i}" for i in range(60)))
        give_key(project, path, "Last")
        halve_page(path, "devices", "First")

        arguments = {"path": made["path"], "over_damaged": True}
        with pytest.raises(Exception, match="cannot be read completely") as error:
            await client.call_tool("backup_restore", arguments)
        assert "pass without_keys=true, only" in str(error.value)
        assert "Last (node_id" in str(error.value)
        assert "First" not in str(error.value)

        await _data(client, "backup_restore", **arguments, without_keys=True)
        assert project.unloaded_devices == []


async def test_settings_are_read_and_changed(tmp_path: Path) -> None:
    mcp, _ctx = _server(tmp_path)
    async with Client(mcp) as client:
        settings = await _data(client, "backup_settings")
        assert settings["folder"] == ""
        assert settings["on_close"] is False
        assert settings["interval"] is False
        assert settings["expire"] is True
        assert settings["effective_folder"] == settings["default_folder"]

        folder = str(tmp_path / "backups")
        changed = await _data(
            client,
            "backup_set_settings",
            folder=folder,
            on_close=True,
            interval_minutes=0,
            keep_newest=5,
        )
        assert changed["folder"] == folder
        assert changed["effective_folder"] == folder
        assert changed["on_close"] is True
        assert changed["interval_minutes"] == 5
        assert changed["keep_newest"] == 5
        assert changed["expire_days"] == 90
        assert (await _data(client, "backup_settings"))["on_close"] is True


async def test_backups_are_made_used_and_deleted(tmp_path: Path) -> None:
    mcp, ctx = _server(tmp_path)
    async with Client(mcp) as client:
        await _error(client, "backup_list", "no project is open")
        await _data(client, "backup_set_settings", folder=str(tmp_path / "backups"))
        await _data(client, "project_new", path=str(tmp_path / "home.xknx"))
        assert (await _data(client, "backup_list"))["backups"] == []

        made = await _data(client, "backup_create", comment="  First  ")
        assert made["kind"] == "manual"
        assert made["comment"] == "First"
        assert made["source"] == str(tmp_path / "home.xknx")
        assert made["of_open_file"] is True
        listed = await _data(client, "backup_list")
        assert [b["path"] for b in listed["backups"]] == [made["path"]]
        assert listed["folder"] == str(Path(made["path"]).parent)

        # One made by hand is never deleted automatically: it is not pinned.
        await _error(client, "backup_pin", "needs no pin", path=made["path"])
        assert (await _data(client, "backup_pin", path=made["path"], pinned=False))[
            "pinned"
        ] is False
        automatic = ctx.backups.create(kind="close").future.result(timeout=60)
        pinned = await _data(client, "backup_pin", path=str(automatic.path))
        assert pinned["pinned"] is True
        await _data(client, "backup_delete", path=str(automatic.path))
        assert await _data(client, "backup_check", path=made["path"]) == {
            "ok": True,
            "problem": "",
        }

        dest = tmp_path / "exported.xknx"
        assert (
            await _data(client, "backup_export", path=made["path"], dest=str(dest))
        )["exported"] == str(dest)
        assert dest.exists()
        # A dot in the name is no extension.
        named = tmp_path / "Haus 2.0"
        assert (
            await _data(client, "backup_export", path=made["path"], dest=str(named))
        )["exported"] == str(tmp_path / "Haus 2.0.xknx")
        assert (tmp_path / "Haus 2.0.xknx").exists() and not named.exists()
        await _error(
            client,
            "backup_export",
            "open project",
            path=made["path"],
            dest=str(tmp_path / "home.xknx"),
        )

        # A backup is another project for Project Diff.
        diff = await _data(client, "project_compare_projects", path=made["path"])
        assert diff["devices"] == []

        await _data(client, "backup_delete", path=made["path"])
        assert (await _data(client, "backup_list"))["backups"] == []
        await _error(client, "backup_pin", "no backup", path=made["path"])


async def test_a_backup_still_being_written_after_the_timeout_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.backups.service import BackupJob

    mcp, ctx = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "backup_set_settings", folder=str(tmp_path / "backups"))
        await _data(client, "project_new", path=str(tmp_path / "home.xknx"))
        job = BackupJob("manual")
        monkeypatch.setattr(ctx.backups, "create", lambda comment="": job)
        await _error(
            client,
            "backup_create",
            r"^the backup was not written within 0\.1 s; it is still being written$",
            timeout=0.1,
        )


async def test_restore_brings_a_state_back(tmp_path: Path) -> None:
    mcp, ctx = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "backup_set_settings", folder=str(tmp_path / "backups"))
        await _data(client, "project_new", path=str(tmp_path / "home.xknx"))
        ctx.api.project.set_project_password("old")
        made = await _data(client, "backup_create")
        ctx.api.project.set_project_password("new")
        await _data(client, "project_set_name", name="Changed")

        await _error(client, "backup_restore", "another password", path=made["path"])
        await _error(
            client, "backup_restore", "wrong password", path=made["path"], password="x"
        )
        restored = await _data(
            client, "backup_restore", path=made["path"], password="old"
        )
        assert restored["restored"] is True
        assert restored["devices_to_download"] == []
        info = ctx.api.project.get_project_metadata()
        assert info is not None
        assert info.name != "Changed"
        kinds = [b["kind"] for b in (await _data(client, "backup_list"))["backups"]]
        assert sorted(kinds) == ["manual", "restore"]


async def test_restore_keeps_the_steps_undone_before(tmp_path: Path) -> None:
    mcp, ctx = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "backup_set_settings", folder=str(tmp_path / "backups"))
        await _data(client, "project_new", path=str(tmp_path / "home.xknx"))
        made = await _data(client, "backup_create")
        await _data(client, "project_set_name", name="Changed")
        ctx.api.project.undo()

        await _data(client, "backup_restore", path=made["path"])
        assert not ctx.api.project.can_redo()
        backups = (await _data(client, "backup_list"))["backups"]
        [before] = [b for b in backups if b["kind"] == "restore"]

        await _data(client, "backup_restore", path=before["path"])
        assert ctx.api.project.redo()
        info = ctx.api.project.get_project_metadata()
        assert info is not None and info.name == "Changed"


@pytest.mark.parametrize("product_missing", [False, True])
async def test_restore_lists_the_devices_that_hold_something_else(
    tmp_path: Path, product_missing: bool
) -> None:
    lines = _two_lines(tmp_path)
    if product_missing:
        _lose_product(lines.path, lines.outside)
    (tmp_path / "c.xknxcatalog").rename(tmp_path / "catalog.xknxcatalog")
    mcp, ctx = _server(tmp_path)
    project = ctx.api.project
    async with Client(mcp) as client:
        await _data(client, "backup_set_settings", folder=str(tmp_path / "backups"))
        await _data(client, "project_open", path=str(lines.path))
        # What waited for a download already is not listed.
        project.record_download(lines.coupler, "unload")
        made = await _data(client, "backup_create")
        project.record_download(lines.inside, "unload_all")
        project.record_interrupted_download(lines.outside, "grp")

        restored = await _data(client, "backup_restore", path=made["path"])

        everything = [
            "individual_address",
            "application_program",
            "parameters",
            "group_communication",
            "medium_config",
        ]
        devices = sorted(restored["devices_to_download"], key=lambda d: d["node_id"])
        assert devices == [
            {
                "node_id": lines.inside,
                "individual_address": "1.1.5",
                "name": "Device 5",
                "parts": everything,
            },
            {
                "node_id": lines.outside,
                "individual_address": "1.2.7",
                "name": "Device 7",
                "parts": ["application_program", "group_communication"],
            },
        ]
        listed = await _data(client, "project_list_devices", download_pending_only=True)
        pending = {d["node_id"]: d["pending_download_parts"] for d in listed["items"]}
        assert pending.keys() == {lines.coupler, lines.inside, lines.outside}
        assert all(pending[d["node_id"]] == d["parts"] for d in devices)
    project.close()


async def test_the_list_tells_whether_a_backup_is_of_the_open_file(
    tmp_path: Path,
) -> None:
    mcp, ctx = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "backup_set_settings", folder=str(tmp_path / "backups"))
        await _data(client, "project_new", path=str(tmp_path / "home.xknx"))
        own = await _data(client, "backup_create")
        read = read_backup(Path(own["path"]))
        assert read is not None
        folder = Path(own["path"]).parent
        for hours, source in ((1, r"C:\knx\home.xknx"), (2, "")):
            older = read.info.created - timedelta(hours=hours)
            info = replace(read.info, created=older, source=source)
            write_backup(ctx.api.project.path, folder, info)
        listed = (await _data(client, "backup_list"))["backups"]
        assert [(b["source"], b["of_open_file"]) for b in listed] == [
            (str(tmp_path / "home.xknx"), True),
            (r"C:\knx\home.xknx", False),
            ("", None),
        ]
        # One of another file is restored all the same.
        restored = await _data(client, "backup_restore", path=listed[1]["path"])
        assert restored["restored"] is True

        tools = {tool.name: tool for tool in await client.list_tools()}
        assert "of_open_file" in (tools["backup_restore"].description or "")


async def test_restore_tells_where_a_newer_network_file_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, ctx = _server(tmp_path)
    copies, net = tmp_path / "copies", tmp_path / "net"
    copies.mkdir()
    net.mkdir()
    project = ctx.api.project
    monkeypatch.setattr(project, "_mirror_dir", lambda: copies)
    monkeypatch.setattr(project, "_needs_mirror", lambda path: Path(path).parent == net)
    changed = tmp_path / "changed.xknx"
    project.new(changed)
    project.create_group_address(address="2/2/2", name="theirs")
    project.close()
    async with Client(mcp) as client:
        await _data(client, "backup_set_settings", folder=str(tmp_path / "backups"))
        await _data(client, "project_new", path=str(net / "home.xknx"))
        made = await _data(client, "backup_create")
        shutil.copyfile(changed, net / "home.xknx")
        restored = await _data(client, "backup_restore", path=made["path"])
    (kept,) = [p for p in net.iterdir() if p.name != "home.xknx"]
    assert str(kept) in restored["notices"][0]


async def test_without_the_backups_service(tmp_path: Path) -> None:
    mcp, _ctx = _server(tmp_path, with_backups=False)
    async with Client(mcp) as client:
        await _error(client, "backup_settings", "not available")


# --- when a step fails ---------------------------------------------------------------------


@dataclass
class _Home:
    """An open project "Changed" with a backup of it as "Home"."""

    client: Client
    ctx: Any
    folder: Path
    path: Path
    backup: Path

    def name(self) -> str:
        info = self.ctx.api.project.get_project_metadata()
        assert info is not None
        return info.name

    def files(self) -> dict[str, bytes]:
        """The files of the backup folder with their content."""
        return {
            str(p.relative_to(self.folder)): p.read_bytes()
            for p in self.folder.rglob("*")
            if p.is_file()
        }

    def damage(self) -> None:
        """Change bytes of the project in the backup; it stays in the list."""
        data = bytearray(self.backup.read_bytes())
        middle = len(data) // 2
        data[middle : middle + 16] = bytes(b ^ 0xFF for b in data[middle : middle + 16])
        self.backup.write_bytes(data)


@asynccontextmanager
async def _home(tmp_path: Path, kind: str = "manual") -> AsyncIterator[_Home]:
    mcp, ctx = _server(tmp_path)
    folder, path = tmp_path / "backups", tmp_path / "home.xknx"
    async with Client(mcp) as client:
        await _data(client, "backup_set_settings", folder=str(folder))
        await _data(client, "project_new", path=str(path))
        await _data(client, "project_set_name", name="Home")
        made = ctx.backups.create(kind=kind).future.result(timeout=60)
        await _data(client, "project_set_name", name="Changed")
        yield _Home(client, ctx, folder, path, made.path)


@contextmanager
def _write_protected(folder: Path) -> Generator[None]:
    folder.chmod(0o555)
    try:
        yield
    finally:
        folder.chmod(0o755)


def _disk_full(*_args: object, **_kwargs: object) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


async def test_a_damaged_backup_is_told_and_changes_nothing(tmp_path: Path) -> None:
    async with _home(tmp_path) as home:
        home.damage()
        before, path = home.files(), str(home.backup)
        checked = await _data(home.client, "backup_check", path=path)
        assert checked["ok"] is False
        assert checked["problem"]
        # A message about the backup, not an internal error of the tool.
        reason = r"^(?!Error calling tool).*(CRC|damaged|decompressing)"
        await _error(home.client, "backup_restore", reason, path=path)
        dest = tmp_path / "exported.xknx"
        dest.write_bytes(b"another project")
        await _error(home.client, "backup_export", reason, path=path, dest=str(dest))
        diff = await _data(home.client, "project_compare_projects", path=path)
        assert diff["error"]
        assert diff["needs_password"] is False

        assert dest.read_bytes() == b"another project"
        assert home.name() == "Changed"
        assert home.files() == before


async def test_export_writes_the_project_of_the_backup(tmp_path: Path) -> None:
    async with _home(tmp_path) as home:
        dest = tmp_path / "exported.xknx"
        dest.write_bytes(b"replaced")
        await _data(home.client, "backup_export", path=str(home.backup), dest=str(dest))
        with closing(sqlite3.connect(dest)) as db:
            assert db.execute("SELECT name FROM projects").fetchone()[0] == "Home"


async def test_a_backup_folder_that_cannot_be_used(tmp_path: Path) -> None:
    async with _home(tmp_path) as home:
        before = home.files()
        blocked = tmp_path / "file"
        blocked.write_bytes(b"not a folder")
        await _data(home.client, "backup_set_settings", folder=str(blocked))
        assert (await _data(home.client, "backup_list"))["backups"] == []
        # Windows names the file, macOS and Linux the folder that would be made in it.
        await _error(
            home.client,
            "backup_create",
            rf"^\[(Errno|WinError) .*{re.escape(repr(str(blocked))[:-1])}",
        )
        # A backup of another folder is not the open project's any more.
        await _error(home.client, "backup_restore", "no backup", path=str(home.backup))
        assert blocked.read_bytes() == b"not a folder"
        assert home.name() == "Changed"
        assert home.files() == before

        # "" is the default folder.
        changed = await _data(home.client, "backup_set_settings", folder="")
        assert changed["effective_folder"] == changed["default_folder"]
        made = await _data(home.client, "backup_create")
        assert Path(made["path"]).is_relative_to(changed["default_folder"])


async def test_a_full_disk_is_told_and_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _home(tmp_path) as home:
        before, path = home.files(), str(home.backup)
        full = r"^\[Errno \d+\] No space left on device$"
        with monkeypatch.context() as patch:
            patch.setattr(os, "replace", _disk_full)
            await _error(home.client, "backup_create", full)
            # The state before is not kept, so nothing is restored.
            await _error(home.client, "backup_restore", full, path=path)
            dest = tmp_path / "exported.xknx"
            await _error(home.client, "backup_export", full, path=path, dest=str(dest))
        assert not dest.exists()
        assert home.name() == "Changed"
        assert home.files() == before


async def test_a_restored_project_that_cannot_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _home(tmp_path) as home:
        with monkeypatch.context() as patch:
            patch.setattr(shutil, "copyfile", _disk_full)
            await _error(
                home.client,
                "backup_restore",
                r"^\[Errno \d+\] No space left on device$",
                path=str(home.backup),
            )
        assert home.name() == "Changed"


@_needs_permissions
async def test_a_write_protected_folder_is_told_and_changes_nothing(
    tmp_path: Path,
) -> None:
    async with _home(tmp_path, kind="close") as home:
        before, path = home.files(), str(home.backup)
        denied = r"^\[Errno \d+\] Permission denied"
        with _write_protected(home.backup.parent):
            await _error(home.client, "backup_create", denied)
            await _error(home.client, "backup_restore", denied, path=path)
            await _error(home.client, "backup_pin", denied, path=path)
            await _error(home.client, "backup_delete", denied, path=path)
            dest = str(home.backup.with_name("exported.xknx"))
            await _error(home.client, "backup_export", denied, path=path, dest=dest)
        assert home.name() == "Changed"
        assert home.files() == before


async def test_only_backups_of_the_open_project_are_taken(tmp_path: Path) -> None:
    async with _home(tmp_path) as home:
        other = tmp_path / "other.zip"
        shutil.copyfile(home.backup, other)
        for tool in ("backup_restore", "backup_pin", "backup_delete", "backup_check"):
            await _error(home.client, tool, "no backup of the open", path=str(other))
        assert other.exists()

        await _data(home.client, "project_close")
        path = str(home.backup)
        for tool in ("backup_restore", "backup_pin", "backup_delete", "backup_check"):
            await _error(home.client, tool, "no project is open", path=path)
        await _error(home.client, "backup_create", "no project is open")
        assert home.backup.exists()


async def test_status_tells_what_failed_at_the_last_exit(tmp_path: Path) -> None:
    mcp, _ctx = _server(tmp_path)
    async with Client(mcp) as client:
        assert (await _data(client, "status"))["problems_at_last_exit"] == []
        home = tmp_path / "home.xknx"
        exit_notes.add("not_written", home, "the drive is away")
        exit_notes.add("backup", home, "disk full", tmp_path / "nas")
        written, backup = (await _data(client, "status"))["problems_at_last_exit"]
        assert str(home) in written and "the drive is away" in written
        assert str(home) in backup and str(tmp_path / "nas") in backup
        assert "disk full" in backup
    # Asking does not confirm it for the user.
    assert len(exit_notes.load()) == 2


async def _named(client: Client, tmp_path: Path) -> list[int]:
    """A new project named "One", "Two" and "Three" in turn: the ids of these steps."""
    await _data(client, "backup_set_settings", folder=str(tmp_path / "backups"))
    await _data(client, "project_new", path=str(tmp_path / "home.xknx"))
    for name in ("One", "Two", "Three"):
        await _data(client, "project_set_name", name=name)
    items = (await _data(client, "project_history"))["items"]
    return [item["id"] for item in reversed(items[:3])]


async def test_a_jump_back_keeps_the_later_steps(tmp_path: Path) -> None:
    mcp, ctx = _server(tmp_path)
    async with Client(mcp) as client:
        one, two, three = await _named(client, tmp_path)
        revision = ctx.api.project.project_revision
        jumped = await _data(
            client,
            "project_jump_to",
            event_id=two,
            expected_project_revision=revision,
        )
        assert jumped["event_id"] == str(two)
        kept = jumped["later_steps_backup"]
        # The same later steps are saved once.
        jumped = await _data(client, "project_jump_to", event_id=one)
        assert jumped["later_steps_backup"] == kept
        await _data(client, "project_set_name", name="Other")
        (backup,) = (await _data(client, "backup_list"))["backups"]
        assert (backup["path"], backup["kind"]) == (kept, "history")

        await _data(client, "backup_restore", path=kept)
        info = ctx.api.project.get_project_metadata()
        assert info is not None and info.name == "Three"
        ctx.api.project.undo()
        jumped = await _data(client, "project_jump_to", event_id=three)
        assert jumped["later_steps_backup"] is None


async def test_a_jump_back_without_a_backup_has_to_be_confirmed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, ctx = _server(tmp_path)
    monkeypatch.setattr(service_mod, "check_project_file", lambda _path: "damaged")
    async with Client(mcp) as client:
        one, _two, three = await _named(client, tmp_path)
        await _error(client, "project_jump_to", "without_backup=true", event_id=one)
        assert ctx.api.project.cursor == three
        jumped = await _data(
            client, "project_jump_to", event_id=one, without_backup=True
        )
        assert jumped["later_steps_backup"] is None
        assert ctx.api.project.cursor == one


async def test_a_batch_rolled_back_leaves_no_backup(tmp_path: Path) -> None:
    mcp, ctx = _server(tmp_path)
    async with Client(mcp) as client:
        await _named(client, tmp_path)
        ctx.api.project.undo()
        applied = await _data(
            client,
            "project_batch",
            operations=[
                {"op": "create_group_address", "params": {"address": "1/1/1"}},
                {"op": "create_group_address", "params": {"address": "99/1/1"}},
            ],
        )
        assert applied["rolled_back"]
        assert ctx.api.project.can_redo()
        assert (await _data(client, "backup_list"))["backups"] == []


@pytest.mark.parametrize("opened", [True, False])
@pytest.mark.parametrize(
    "tool",
    ["project_import_knxproj", "project_new_from_group_addresses", "project_new"],
)
async def test_the_backup_of_a_project_that_is_replaced_is_named(
    tmp_path: Path, tool: str, opened: bool
) -> None:
    mcp, ctx = _server(tmp_path)
    table = tmp_path / "table.csv"
    table.write_text("Name;Address\nLamp;1/0/1\n", encoding="utf-8")
    source = knxproj_fixture() if tool == "project_import_knxproj" else table
    files = {"source": str(source), "dest": str(tmp_path / "home.xknx")}
    if tool == "project_new":
        files = {"path": files["dest"]}
    async with Client(mcp) as client:
        await _data(client, "backup_set_settings", folder=str(tmp_path / "backups"))
        assert (await _data(client, tool, **files))["replaced_backups"] == []
        ctx.api.project.create_group_address("9/1/1", "mine")
        if not opened:
            await _data(client, "project_close")

        result = await _data(client, tool, **files)
        [path] = result["replaced_backups"]
        assert any(path in notice for notice in result["notices"])
        [backup] = (await _data(client, "backup_list"))["backups"]
        assert (backup["path"], backup["kind"]) == (path, "import")
        assert backup["of_open_file"] is True
        await _data(client, "backup_restore", path=path)
        assert "mine" in [ga.name for ga in ctx.api.project.group_addresses]

        # Without a backup nothing is replaced, and the reason is told.
        blocked = tmp_path / "blocked"
        blocked.write_text("a file", encoding="utf-8")
        await _data(client, "backup_set_settings", folder=str(blocked))
        await _error(client, tool, "was not replaced", **files)
        assert "mine" in [ga.name for ga in ctx.api.project.group_addresses]
    ctx.api.project.close()


async def test_one_device_is_restored_by_its_address_in_the_backup(
    tmp_path: Path,
) -> None:
    mcp, _ctx = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "backup_set_settings", folder=str(tmp_path / "backups"))
        await _data(client, "project_new", path=str(tmp_path / "home.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        (product, *_) = (await _data(client, "catalog_list_products"))["items"]
        node_id = (
            await _data(
                client,
                "project_add_device",
                product_ref_id=product["product_ref_id"],
                name="Buttons",
            )
        )["node_id"]
        objects = await _data(client, "project_list_com_objects", node_id=node_id)
        ref = next(co for co in objects["items"] if co["linkable"])["ref_id"]
        for address in ("1/1/1", "1/1/2"):
            await _data(client, "project_create_group_address", address=address)
            await _data(
                client,
                "project_link_com_object",
                node_id=node_id,
                com_object_ref_id=ref,
                group_address=address,
            )
        made = await _data(client, "backup_create")

        listed = await _data(client, "backup_list_devices", path=made["path"])
        assert listed["created"] == made["created"]
        (device,) = listed["devices"]
        address = device["individual_address"]
        assert (device["node_id"], device["project_node_id"]) == (node_id, node_id)
        assert (device["name"], device["room"]) == ("Buttons", None)
        assert device["order_number"] and device["application_program"]

        await _data(client, "project_rename_device", node_id=node_id, name="Changed")
        restored = await _data(
            client, "backup_restore_device", path=made["path"], node_id=node_id
        )
        assert (restored["name"], restored["created"]) == ("Buttons", False)
        assert restored["changed"] and restored["skipped_links"] == []

        await _data(client, "project_remove_device", node_id=node_id)
        await _data(client, "project_remove_group_address", group_address="1/1/2")
        listed = await _data(client, "backup_list_devices", path=made["path"])
        assert listed["devices"][0]["project_node_id"] is None
        revision = (await _data(client, "project_status"))["project_revision"]
        restored = await _data(
            client,
            "backup_restore_device",
            path=made["path"],
            device_address=address,
            expected_project_revision=revision,
        )
        assert (restored["created"], restored["individual_address"]) == (True, address)
        (link,) = restored["skipped_links"]
        assert (link["group_address"], link["reason"]) == ("1/1/2", "deleted")
        assert link["com_object_name"] and link["com_object_number"] is not None
        assert "parameters" in restored["parts_to_download"]
        links = await _data(client, "project_list_links", node_id=restored["node_id"])
        assert len(links["items"]) == 1
        assert (await _data(client, "project_undo"))["undone"]
        assert (await _data(client, "project_list_devices"))["items"] == []


async def test_one_device_is_not_restored_from_what_does_not_fit(
    tmp_path: Path,
) -> None:
    mcp, ctx = _server(tmp_path)
    project, path = ctx.api.project, tmp_path / "home.xknx"
    async with Client(mcp) as client:
        await _data(client, "backup_set_settings", folder=str(tmp_path / "backups"))
        await _data(client, "project_new", path=str(path))
        give_key(project, path)
        (device,) = project.unloaded_devices
        made = await _data(client, "backup_create")
        project.set_project_password("another")
        revision = project.project_revision
        tool, there = "backup_restore_device", made["path"]
        node_id = device.node_id
        for name, given in (
            (tool, {"node_id": node_id}),
            ("backup_list_devices", {}),
        ):
            await _error(client, name, "pass password", path=there, **given)
            await _error(
                client, name, "wrong password", path=there, password="x", **given
            )
        known = {"path": there, "password": PASSWORD}
        await _error(client, tool, "either node_id or device_address", **known)
        await _error(
            client,
            tool,
            "either node_id or device_address",
            node_id=node_id,
            device_address="1.1.1",
            **known,
        )
        await _error(client, tool, "no device 9.9.9", device_address="9.9.9", **known)
        await _error(client, tool, "no device 99", node_id=99, **known)
        assert project.project_revision == revision
        restored = await client.call_tool(tool, {"node_id": node_id, **known})
        assert restored.data["changed"] is False
        assert "enc1:" not in str(restored)

        data = bytearray(Path(there).read_bytes())
        data[len(data) // 2 : len(data) // 2 + 100] = bytes(100)
        Path(there).write_bytes(data)
        await _error(client, tool, "", node_id=node_id, **known)
        assert project.project_revision == revision
