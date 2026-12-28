"""An import over MCP that fails changes nothing and says why, and no edit gets lost while an import
runs in the window."""

from __future__ import annotations

import threading
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from packages.proj.tests.project_model_fixture import knxproj_fixture, knxproj_variant
from xknxeditor.proj.core import knxproj_import


@pytest.fixture
def ctx(tmp_path: Path) -> McpContext:
    return _build_ctx(tmp_path)


@pytest.fixture
async def client(ctx: McpContext, tmp_path: Path) -> AsyncIterator[Client[Any]]:
    """A client with project A open, which has the group address 1/1/1."""
    async with Client(build_server(ctx)) as made:
        await _data(made, "project_new", path=str(tmp_path / "A.xknx"))
        await _data(made, "project_create_group_address", address="1/1/1", name="mine")
        yield made
        ctx.api.project.close()


async def _names(client: Client[Any]) -> list[str]:
    found = await _data(client, "project_list_group_addresses")
    return [item["name"] for item in found["items"]]


@pytest.mark.parametrize(
    ("kind", "password", "reason"),
    [
        ("damaged", None, "Not a readable .knxproj archive"),
        ("foreign", None, "contains no ETS project"),
        ("missing", None, "is missing"),
        ("protected", None, "Password required"),
        ("protected", "wrong", "Invalid password"),
        ("itself", None, "Choose another name"),
    ],
)
async def test_a_failed_import_says_why_and_changes_nothing(
    client: Client[Any], tmp_path: Path, kind: str, password: str | None, reason: str
) -> None:
    source, dest = tmp_path / "source.knxproj", tmp_path / "new.xknx"
    if kind == "damaged":
        source.write_bytes(b"This is a letter.")
    elif kind == "foreign":
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("readme.txt", "no project")
    elif kind == "protected":
        knxproj_variant(source, password="secret")
    elif kind == "itself":
        # An archive with the extension of a project, else the project gets a name of its own.
        source = dest = knxproj_variant(tmp_path / "source.xknx")
    before = source.read_bytes() if source.exists() else None
    arguments = {"source": str(source), "dest": str(dest), "password": password}
    with pytest.raises(ToolError, match=reason):
        await client.call_tool("project_import_knxproj", arguments)
    assert (source.read_bytes() if source.exists() else None) == before
    assert not (tmp_path / "new.xknx").exists()
    status = await _data(client, "project_status")
    assert status["path"] == str(tmp_path / "A.xknx")
    assert await _names(client) == ["mine"]


async def test_edits_while_the_window_imports_are_refused(
    ctx: McpContext,
    client: Client[Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reached, go_on = threading.Event(), threading.Event()
    build = knxproj_import._build  # pyright: ignore[reportPrivateUsage]

    def held(*args: Any, **kwargs: Any) -> None:
        reached.set()
        assert go_on.wait(60)
        build(*args, **kwargs)

    monkeypatch.setattr(knxproj_import, "_build", held)
    dest = tmp_path / "new.xknx"
    worker = threading.Thread(
        target=ctx.api.project.import_knxproj, args=(knxproj_fixture(), dest)
    )
    worker.start()
    try:
        assert reached.wait(60)
        address = {"address": "1/1/2", "name": "late"}
        for tool, arguments in (
            ("project_create_group_address", address),
            (
                "project_batch",
                {"operations": [{"op": "create_group_address", **address}]},
            ),
            ("project_undo", {}),
            ("project_close", {}),
            ("project_new", {"path": str(tmp_path / "other.xknx")}),
            (
                "project_import_knxproj",
                {"source": str(knxproj_fixture()), "dest": str(tmp_path / "B.xknx")},
            ),
        ):
            with pytest.raises(ToolError, match="project busy"):
                await client.call_tool(tool, arguments)
    finally:
        go_on.set()
        worker.join(60)
    # None of them came through later, neither in the new project nor in the one before.
    assert ctx.api.project.path == dest
    imported = await _names(client)
    assert len(imported) == 7
    assert "late" not in imported
    assert not (tmp_path / "other.xknx").exists()
    assert not (tmp_path / "B.xknx").exists()
    await _data(client, "project_open", path=str(tmp_path / "A.xknx"))
    assert await _names(client) == ["mine"]


async def test_mcp_switches_update_open_recent(
    client: Client[Any], tmp_path: Path
) -> None:
    from xknxeditor.app.settings import load_settings

    first = str(tmp_path / "A.xknx")
    second = str(tmp_path / "B.xknx")
    await _data(
        client, "project_import_knxproj", source=str(knxproj_fixture()), dest=second
    )
    await _data(client, "project_close")
    assert load_settings("app")["recent_files"][:2] == [second, first]
    await _data(client, "project_open", path=first)
    with pytest.raises(ToolError):
        await client.call_tool("project_open", {"path": str(tmp_path / "gone.xknx")})
    assert load_settings("app")["recent_files"][:2] == [first, second]
