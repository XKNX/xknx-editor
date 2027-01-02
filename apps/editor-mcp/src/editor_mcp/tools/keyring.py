# The @mcp.tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""Keyring tools: load a password-protected KNX .knxkeys keyring, clear it, report status."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from editor_mcp.context import HostPath, McpContext, make_tool, writing
from xknxeditor.app.plugins.keyring.service import group_keys_in_project

if TYPE_CHECKING:
    from fastmcp import FastMCP


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    keyring = ctx.keyring

    @tool("destructive")
    def keyring_load(path: HostPath, password: str) -> dict[str, Any]:
        """Decrypt a .knxkeys file at path on the editor host and replace the keyring held in memory.
        Raises on a wrong password or invalid file. Returns {loaded: true, path}. This is runtime
        state, outside project_undo history; it is not stored in the project or written to the bus."""
        keyring.load(Path(path), password)
        return {"loaded": True, "path": str(keyring.path) if keyring.path else None}

    @tool("destructive")
    def keyring_export(path: HostPath, password: str) -> dict[str, Any]:
        """Export the loaded keyring to path on the editor host, re-encrypted and signed under
        password with the same key material. Requires a loaded keyring. An existing destination
        file is overwritten; this cannot be undone with project_undo. Returns {exported: true, path}.
        This writes a file without changing keys on bus devices."""
        with writing(path):
            keyring.export(Path(path), password)
        return {"exported": True, "path": path}

    @tool("destructive")
    def keyring_clear() -> dict[str, str]:
        """Discard the keyring held in memory. Returns {status: "cleared"}. The source file remains
        available for keyring_load; project_undo cannot restore runtime keyring state."""
        keyring.clear()
        return {"status": "cleared"}

    @tool("read")
    def keyring_status() -> dict[str, Any]:
        """Return {loaded, path, project, group_addresses} for the in-memory keyring. path is its
        editor-host source path or null; project is the project name stored in the keyring, or null;
        group_addresses are those it has a key for, as [{address, in_project}]: the address in the
        open project's style (three-level without a project) and whether it is secured in that
        project. Keys are never returned."""
        # Without a keyring the project is not read: this also answers while it is busy.
        return _status() if keyring.decrypted is None else ctx.run_locked(_status)

    def _status() -> dict[str, Any]:
        decrypted = keyring.decrypted
        project = ctx.api.project
        rows = (
            group_keys_in_project(
                decrypted, project.group_addresses, project.group_address_style
            )
            if decrypted is not None
            else []
        )
        return {
            "loaded": keyring.keyring is not None,
            "path": str(keyring.path) if keyring.path else None,
            "project": keyring.project_name or None,
            "group_addresses": [
                {"address": row.address, "in_project": row.in_project} for row in rows
            ],
        }
