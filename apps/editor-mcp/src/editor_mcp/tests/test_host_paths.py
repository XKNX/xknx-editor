"""The paths of files and folders the MCP tools take: "~/…" is in the home folder, and the tools
return the full path of what they wrote."""

from __future__ import annotations

import inspect
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any, get_args, get_type_hints

import pytest
from fastmcp import Client
from pydantic import AfterValidator

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app import settings as app_settings
from xknxeditor.app.file_names import full_path
from xknxeditor.app.plugins.backups import settings as backup_settings
from xknxeditor.app.plugins.backups.settings import BackupSettings

# Parameters with the name of a path that are none, and the backup folder, which is refused when it
# is not a full path.
_NO_PATHS = {
    # In the file folder of the browser UI, not from the root of the server.
    ("web_files_list", "folder"),
    ("project_get_extended_copy_options", "source"),
    ("backup_set_settings", "folder"),
}


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home folder of the test's own; the editor was started from ``tmp_path / "here"``."""
    config, here, folder = (tmp_path / name for name in ("config", "here", "home"))
    for path in (config, here, folder):
        path.mkdir()
    monkeypatch.setattr(app_settings, "config_dir", lambda: config)
    monkeypatch.setattr(backup_settings, "config_dir", lambda: config)
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("USERPROFILE", str(folder))
    monkeypatch.chdir(here)
    return folder


def _takes_full_paths(hint: Any) -> bool:
    if isinstance(hint, AfterValidator):
        return hint.func is full_path
    return any(
        _takes_full_paths(part)
        for part in (*get_args(hint), *getattr(hint, "__metadata__", ()))
    )


async def test_every_path_a_tool_takes_is_made_full(tmp_path: Path) -> None:
    found: list[str] = []
    wrong: list[str] = []
    for tool in await build_server(_build_ctx(tmp_path)).list_tools():
        fn = inspect.unwrap(tool.fn)  # type: ignore[attr-defined]
        hints = get_type_hints(fn, include_extras=True)
        for name in inspect.signature(fn).parameters:
            if not re.search(r"(^|_)(paths?|dest|source|folder|file|files)$", name):
                continue
            if (tool.name, name) in _NO_PATHS:
                continue
            found.append(tool.name)
            if not _takes_full_paths(hints[name]):
                wrong.append(f"{tool.name}.{name}")
    assert not wrong
    assert {"project_new", "keyring_load", "rcp_product_data_import"} <= set(found)


async def test_files_in_the_home_folder(home: Path) -> None:
    async with Client(build_server(_build_ctx(home.parent))) as client:
        made = await _data(client, "project_new", path="~/Desktop/House")
        file = home / "Desktop" / "House.xknx"
        assert made["path"] == str(file)
        assert file.is_file()
        await _data(
            client, "project_create_group_address", address="1/1/1", name="Light"
        )
        written = await _data(client, "project_export_group_addresses", dest="~/ga")
        assert written["dest"] == str(home / "ga.xml")
        assert (home / "ga.xml").is_file()
        await _data(client, "project_new", path="~/Other")
        again = await _data(client, "project_import_group_addresses", source="~/ga.xml")
        assert again["added"] == 1
        opened = await _data(client, "project_open", path="~/Desktop/House.xknx")
        assert opened["path"] == str(file)
    assert not list((home.parent / "here").iterdir())


async def test_a_relative_path_is_returned_in_full(home: Path) -> None:
    here = home.parent / "here"
    async with Client(build_server(_build_ctx(home.parent))) as client:
        assert (await _data(client, "project_new", path="House"))["path"] == str(
            here / "House.xknx"
        )
        await _data(client, "project_create_group_address", address="1/1/1", name="L")
        written = await _data(client, "project_export_group_addresses", dest="ga")
        assert written["dest"] == str(here / "ga.xml")
        keys = await _data(
            client, "project_export_keyring", dest="keys", password="made-up"
        )
        assert keys["path"] == str(here / "keys.knxkeys")


@pytest.mark.parametrize(
    "op",
    [
        "import_mdt_visucontrol",
        "import_mdt_symbol_library",
        "import_mdt_default_library",
    ],
)
async def test_a_batch_reads_from_the_home_folder(
    home: Path, monkeypatch: pytest.MonkeyPatch, op: str
) -> None:
    (home / "file").write_bytes(b"made up")
    ctx = _build_ctx(home.parent)
    project = ctx.api.project
    read: list[bytes] = []

    def take(_node_id: int, data: bytes, **_options: object) -> list[Any]:
        read.append(data)
        return []

    # Only what the file is read as matters here, not the device.
    monkeypatch.setattr(
        project, "find_device_by_node_id", lambda node: SimpleNamespace(node_id=node)
    )
    monkeypatch.setattr(project, op, take)
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path="~/House")
        done = await _data(
            client,
            "project_batch",
            operations=[{"op": op, "params": {"node_id": 1, "path": "~/file"}}],
        )
    assert done["applied"] == 1
    assert read == [b"made up"]


async def test_the_backup_folder(home: Path) -> None:
    async with Client(build_server(_build_ctx(home.parent))) as client:
        kept = await _data(client, "backup_set_settings", folder="~/Backups")
        assert kept["folder"] == kept["effective_folder"] == str(home / "Backups")
        assert "folder_notice" not in kept
        await _data(client, "project_new", path="~/House")
        backup = await _data(client, "backup_create")
        assert Path(backup["path"]).is_relative_to(home / "Backups")
        exported = await _data(
            client, "backup_export", path=backup["path"], dest="~/copy"
        )
        assert exported["exported"] == str(home / "copy.xknx")

        with pytest.raises(Exception, match="relative/folder is not a full path"):
            await client.call_tool(
                "backup_set_settings", {"folder": "relative/folder", "on_close": True}
            )
        # Nothing of the refused call is kept.
        assert await _data(client, "backup_settings") == kept


async def test_a_folder_of_an_earlier_version_is_told(home: Path) -> None:
    ctx = _build_ctx(home.parent)
    assert ctx.backups is not None
    ctx.backups.set_settings(BackupSettings(folder="~/Backups"))
    async with Client(build_server(ctx)) as client:
        told = await _data(client, "backup_settings")
        assert told["effective_folder"] == str(home / "Backups")
        old = str(home.parent / "here" / "~" / "Backups")
        assert old in told["folder_notice"]
        await _data(client, "project_new", path="~/House")
        assert old in (await _data(client, "backup_list"))["folder_notice"]
