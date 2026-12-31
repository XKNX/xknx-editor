"""How the AI apps get to know the editor's MCP server: what the AI/MCP settings page shows."""

import base64
import json
import shlex
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from editor_gui.strings import S

# The name the server has in the AI apps.
SERVER_NAME = "xknx-editor"


@dataclass(frozen=True)
class AiApp:
    """``text`` says what to do with ``snippet``, the address, command or configuration to copy.
    ``link`` opens the app and asks there whether to add the server, ``command`` does the same as
    ``text`` in a terminal, ``note`` tells more about the file the snippet goes into."""

    name: str
    text: str
    snippet: str
    link: str | None = None
    command: str = ""
    note: str = ""


def ai_apps(url: str, token: str, *, links: bool = True) -> list[AiApp]:
    """The AI apps with what each needs for the server at ``url`` (``token``: its bearer token, or
    ""), those without a terminal first. ``links=False`` leaves out the links, as when ``token``
    only stands for the user's own."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    entry: dict[str, Any] = {"url": url} | ({"headers": headers} if headers else {})
    vs_code: dict[str, Any] = {"type": "http", **entry}
    config = base64.b64encode(json.dumps(entry, separators=(",", ":")).encode())
    cursor_link = (
        "cursor://anysphere.cursor-deeplink/mcp/install"
        f"?name={SERVER_NAME}&config={quote(config, safe='')}"
    )
    vs_code_link = "vscode:mcp/install?" + quote(
        json.dumps({"name": SERVER_NAME, **vs_code}, separators=(",", ":")), safe=""
    )
    claude_command = (
        f"claude mcp add --scope user --transport http {SERVER_NAME} {url}"
        + (f" --header {_quoted(f'Authorization: Bearer {token}')}" if token else "")
    )
    return [
        _chatgpt(url, token),
        _file_app(
            "Grok Build (Cursor)",
            "~/.cursor/mcp.json",
            entry,
            cursor_link if links else None,
        ),
        _file_app(
            "VS Code",
            "~/.copilot/mcp-config.json",
            {**vs_code, "tools": ["*"]},
            vs_code_link if links else None,
        ),
        AiApp("Claude Code", S.MCP_APP_COMMAND, claude_command),
    ]


def _file_app(name: str, file: str, entry: dict[str, Any], link: str | None) -> AiApp:
    text = S.MCP_APP_FILE if link is None else S.MCP_APP_LINK
    snippet = json.dumps({"mcpServers": {SERVER_NAME: entry}}, indent=2)
    note = f"{S.MCP_APP_FILE_NOTE} {S.MCP_APP_JSON_NOTE.format(name=SERVER_NAME)}"
    return AiApp(name, text.format(file=file), snippet, link, note=note)


def _quoted(text: str) -> str:
    """``text`` for a command: in double quotes, which every shell on Windows knows too, unless it
    has characters that other shells change in them."""
    return shlex.quote(text) if set(text) & set('"$`!\\') else f'"{text}"'


def _chatgpt(url: str, token: str) -> AiApp:
    """The ChatGPT app has Codex in it, and shares its settings with Codex in the terminal and in
    other editors. With a token only their file is left: neither the app nor the command takes
    one."""
    name = "ChatGPT (Codex)"
    if not token:
        return AiApp(
            name,
            S.MCP_APP_CHATGPT.format(name=SERVER_NAME),
            url,
            command=f"codex mcp add {SERVER_NAME} --url {url}",
        )
    # A JSON string is a TOML string too.
    snippet = (
        f"[mcp_servers.{SERVER_NAME}]\n"
        f"url = {json.dumps(url)}\n"
        f'http_headers = {{ "Authorization" = {json.dumps(f"Bearer {token}")} }}'
    )
    text = S.MCP_APP_FILE.format(file="~/.codex/config.toml")
    return AiApp(name, text, snippet, note=S.MCP_APP_FILE_NOTE)
