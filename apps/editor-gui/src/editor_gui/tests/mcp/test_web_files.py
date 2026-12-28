from __future__ import annotations

from pathlib import Path

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client

from editor_gui.web.server import WebHub


@pytest.fixture
def hub(tmp_path: Path) -> WebHub:
    hub = WebHub(tmp_path / "files")
    hub.file_in_use = lambda path: path.name == "Haus.xknx"
    for name in ("export.knxproj", "Haus.xknx"):
        (hub.files.root / name).write_bytes(b"data")
    return hub


async def test_the_files_are_listed_and_deleted(tmp_path: Path, hub: WebHub) -> None:
    ctx = _build_ctx(tmp_path)
    ctx.browser_files = lambda: hub
    async with Client(build_server(ctx)) as client:
        listed = await _data(client, "web_files_list")
        assert listed["folder"] == str(hub.files.root)
        files = {f["name"]: f for f in listed["files"]}
        assert files["export.knxproj"]["size"] == 4
        assert not files["export.knxproj"]["in_use"]
        assert files["Haus.xknx"]["in_use"]
        assert await _data(client, "web_file_delete", name="export.knxproj") == {
            "deleted": "export.knxproj"
        }
        with pytest.raises(Exception, match="belongs to the open project"):
            await client.call_tool("web_file_delete", {"name": "Haus.xknx"})
        with pytest.raises(Exception, match="no file"):
            await client.call_tool("web_file_delete", {"name": "../export.knxproj"})
    assert [e.name for e in hub.files.files()] == ["Haus.xknx"]


async def test_folders_are_listed_and_their_files_deleted(
    tmp_path: Path, hub: WebHub
) -> None:
    house = hub.files.root / "Customers" / "House"
    house.mkdir(parents=True)
    (house / "old.knxproj").write_bytes(b"data")
    (house / "Haus.xknx").write_bytes(b"data")
    ctx = _build_ctx(tmp_path)
    ctx.browser_files = lambda: hub
    async with Client(build_server(ctx)) as client:
        # As before without a folder.
        assert set(await _data(client, "web_files_list")) == {"folder", "files"}
        top = await _data(client, "web_files_list", folder="")
        assert top["folders"] == ["Customers"] and len(top["files"]) == 2
        listed = await _data(client, "web_files_list", folder="Customers/House")
        assert listed["folder"] == str(house) and listed["folders"] == []
        assert {f["name"]: f["in_use"] for f in listed["files"]} == {
            "old.knxproj": False,
            "Haus.xknx": True,
        }
        for folder in ("Garage", "..", "Customers/../..", "/etc"):
            with pytest.raises(Exception, match="no folder"):
                await client.call_tool("web_files_list", {"folder": folder})
        name = "Customers/House/old.knxproj"
        assert await _data(client, "web_file_delete", name=name) == {"deleted": name}
        with pytest.raises(Exception, match="belongs to the open project"):
            await client.call_tool(
                "web_file_delete", {"name": "Customers/House/Haus.xknx"}
            )
        with pytest.raises(Exception, match="no file"):
            await client.call_tool("web_file_delete", {"name": "Customers/House"})
    assert [e.name for e in hub.files.files(house)] == ["Haus.xknx"]


@pytest.mark.parametrize("name", ["~", "~/export.knxproj", "~/files/export.knxproj"])
async def test_the_home_folder_is_no_way_around_the_file_folder(
    tmp_path: Path, hub: WebHub, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    outside = tmp_path / "export.knxproj"
    outside.write_bytes(b"outside")
    ctx = _build_ctx(tmp_path)
    ctx.browser_files = lambda: hub
    async with Client(build_server(ctx)) as client:
        with pytest.raises(Exception, match="no file"):
            await client.call_tool("web_file_delete", {"name": name})
    assert outside.exists()
    assert len(hub.files.files()) == 2
