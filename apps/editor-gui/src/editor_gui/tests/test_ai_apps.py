"""What the AI/MCP settings page tells to do in each AI app."""

from __future__ import annotations

import base64
import json
import shlex
import tomllib
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from editor_gui.app.ai_apps import AiApp, ai_apps

_URL = "http://127.0.0.1:8765/mcp"
# With characters that JSON, TOML, Base64 and links treat in their own way.
_TOKEN = 'a"b\\c+/=&ä'


def _apps(token: str, *, links: bool = True) -> dict[str, AiApp]:
    return {app.name: app for app in ai_apps(_URL, token, links=links)}


def _headers(token: str) -> dict[str, Any]:
    return {"headers": {"Authorization": f"Bearer {token}"}} if token else {}


@pytest.mark.parametrize("token", ["", _TOKEN])
def test_cursor(token: str) -> None:
    app = _apps(token)["Grok Build (Cursor)"]
    entry = {"url": _URL, **_headers(token)}
    assert json.loads(app.snippet) == {"mcpServers": {"xknx-editor": entry}}
    assert app.link is not None
    link = urlsplit(app.link)
    assert (link.scheme, link.netloc, link.path) == (
        "cursor",
        "anysphere.cursor-deeplink",
        "/mcp/install",
    )
    query = parse_qs(link.query, strict_parsing=True)
    assert query["name"] == ["xknx-editor"]
    assert json.loads(base64.b64decode(query["config"][0], validate=True)) == entry


@pytest.mark.parametrize("token", ["", _TOKEN])
def test_vs_code(token: str) -> None:
    app = _apps(token)["VS Code"]
    entry = {"type": "http", "url": _URL, **_headers(token)}
    assert json.loads(app.snippet) == {
        "mcpServers": {"xknx-editor": {**entry, "tools": ["*"]}}
    }
    assert app.link is not None
    start, _, config = app.link.partition("?")
    assert start == "vscode:mcp/install"
    assert json.loads(unquote(config)) == {"name": "xknx-editor", **entry}


def test_chatgpt_and_codex_share_a_file_for_the_token() -> None:
    app = _apps(_TOKEN)["ChatGPT (Codex)"]
    assert "~/.codex/config.toml" in app.text
    assert app.command == ""
    assert tomllib.loads(app.snippet) == {
        "mcp_servers": {
            "xknx-editor": {
                "url": _URL,
                "http_headers": {"Authorization": f"Bearer {_TOKEN}"},
            }
        }
    }


def test_without_a_token() -> None:
    apps = _apps("")
    chatgpt = apps["ChatGPT (Codex)"]
    assert chatgpt.snippet == _URL
    assert chatgpt.command == f"codex mcp add xknx-editor --url {_URL}"
    assert "Authorization" not in "".join(app.snippet for app in apps.values())


def test_claude_code_knows_the_server_in_every_folder() -> None:
    command = _apps("secret")["Claude Code"].snippet
    assert "--scope user" in command
    assert command.endswith(f'{_URL} --header "Authorization: Bearer secret"')


def test_a_shell_does_not_change_the_token() -> None:
    for token in ("pa$$w0rd", "ab!cd", "a`b`", 'a"b', "a'b$c", "a\\b", "plain-1._~+/="):
        command = _apps(token)["Claude Code"].snippet
        assert shlex.split(command)[-1] == f"Authorization: Bearer {token}"
        # Double quotes only where a shell leaves everything in them alone.
        assert command.endswith('"') is (token == "plain-1._~+/=")


def test_the_file_notes() -> None:
    apps = _apps(_TOKEN)
    assert all("%USERPROFILE%" in apps[n].note for n in ("ChatGPT (Codex)", "VS Code"))
    # Only a JSON file has one list of servers that others may be in.
    assert "mcpServers" in apps["VS Code"].note
    assert "mcpServers" not in apps["ChatGPT (Codex)"].note
    assert _apps("")["ChatGPT (Codex)"].note == ""


def test_without_links_the_file_is_the_way() -> None:
    for name, app in _apps("x", links=False).items():
        assert app.link is None
        assert "button" not in app.text, name
