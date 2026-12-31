# MCP Server

**MCP** (`apps/editor-mcp/src/editor_mcp`, `McpServerPlugin`): embedded FastMCP (`fastmcp>=4.2.0`) server over Streamable HTTP at `/mcp`, run by uvicorn on its own thread inside the editor (no subprocess, no separate package), sharing the live project, catalog and connection.

- Tools in `apps/editor-mcp/src/editor_mcp/tools` run on the UI thread via `McpContext.run_locked`.
- Optional bearer token.
- Started/stopped from the MCP Server menu or with `--mcp` (settings incl. the token in `mcp.json` under `settings.config_dir()`).
- Status shown in the status bar.
