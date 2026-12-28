# The @mcp.tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""The browser UI's file folder: the files its file dialogs list (uploads, saved projects,
exports), listed and deleted as the dialogs' delete buttons do. Only in the browser UI
(``--web``): the desktop app has no such folder."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError

from editor_mcp.context import McpContext, make_tool
from xknxeditor.app.browser_files import BrowserFiles, FileInUseError

if TYPE_CHECKING:
    from fastmcp import FastMCP


def _browser_files(ctx: McpContext) -> BrowserFiles:
    files = ctx.browser_files()
    if files is None:
        raise ToolError("the file folder exists only in the browser UI (--web)")
    return files


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)

    @tool("read")
    def web_files_list(folder: str | None = None) -> dict[str, Any]:
        """The files of the browser UI's file folder on the server, newest first, as its file
        dialogs list them: uploads, saved projects and exports.

        ``folder``: list a folder inside it instead, written with "/" from the file folder on
        ("Customers/House"); "" is the file folder itself, with the names of its folders.

        Returns ``{"folder": path, "files": [{name, size, modified, in_use}]}``: ``size`` in
        bytes, ``modified`` as ISO 8601 (UTC), ``in_use`` true for a file of the open project
        (it cannot be deleted). With ``folder`` also ``"folders"``: the names of the folders in
        it. Hidden files and links that lead outside are left out. Only in the browser UI
        (``--web``)."""
        browser_files = _browser_files(ctx)
        try:
            path, entries = browser_files.list_files(folder or "")
            folders = None if folder is None else browser_files.list_folders(folder)
        except FileNotFoundError:
            raise ToolError(
                f"no folder {folder!r} in the file folder; see web_files_list"
            ) from None
        files = [
            {
                "name": entry.name,
                "size": entry.size,
                "modified": datetime.fromtimestamp(entry.modified, UTC).isoformat(),
                "in_use": entry.in_use,
            }
            for entry in entries
        ]
        result: dict[str, Any] = {"folder": str(path), "files": files}
        if folders is not None:
            result["folders"] = folders
        return result

    @tool("destructive")
    def web_file_delete(name: str) -> dict[str, Any]:
        """Delete a file of the browser UI's file folder, as the delete button of a file dialog
        does; it cannot be undone.

        ``name`` is the file's name as ``web_files_list`` gives it; for a file in a folder of the
        file folder with that in front ("Customers/House/House.xknx").
        Refused for a file not in the folder and for a file of the open project. Returns
        ``{"deleted": name}``. Only in the browser UI (``--web``)."""
        files = _browser_files(ctx)
        try:
            files.delete_file(name)
        except FileInUseError:
            raise ToolError(
                f"{name!r} belongs to the open project and is not deleted"
            ) from None
        except FileNotFoundError:
            raise ToolError(
                f"no file {name!r} in the file folder; see web_files_list"
            ) from None
        except OSError as exc:
            raise ToolError(f"{name!r} could not be deleted: {exc}") from None
        return {"deleted": name}
