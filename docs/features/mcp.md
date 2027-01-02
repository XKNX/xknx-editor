# MCP Server

**MCP** (`apps/editor-mcp/src/editor_mcp`, `McpServerPlugin`): embedded FastMCP server over Streamable HTTP at `/mcp`, run by uvicorn on its own thread inside the editor (a package of its own, but no subprocess), sharing the live project, catalog and connection.

- Tools in `apps/editor-mcp/src/editor_mcp/tools` run on the UI thread via `McpContext.run_locked`, which refuses with "project busy" while a background task holds the project; `run_on_ui` is only for what touches neither the project nor the catalog.
- Optional bearer token; without one, an address other computers reach only gives a warning in the log. The Host/Origin guard keeps web pages in the user's browser from using a local server.
- Started/stopped from the MCP Server menu or with `--mcp` (settings incl. the token in `mcp.json` under `settings.config_dir()`; with `--mcp` nothing of it is stored). A server that ran is started again with the editor, but not when its stored token cannot be read. Tool discovery and read-only access are in `mcp_tools.json`; when that is damaged, clients may only read.
