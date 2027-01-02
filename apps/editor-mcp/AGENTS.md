# editor-mcp

The rules for the MCP server and its tools, also for the tools of an integration (`mcp_tools.py`).

## Tools

- **Read and write:** whatever the user can see in the GUI, an MCP client can read; whatever the user can change, it can change too. Add or extend the tools in `apps/editor-mcp/src/editor_mcp/tools` or the integration’s own `mcp_tools.py`, plus a `project_batch` op where bulk edits are likely.
- **Same behaviour as the GUI:** use the service methods the GUI uses, so every edit is one undo step with the same checks and messages.
- **Documented and tested:** describe parameters and results in the tool's docstring (the client only sees that), and test the tools in `apps/editor-mcp/src/editor_mcp/tests` or the integration’s tests. Run `ToolChecks` from `editor_mcp.tests.tool_checks` with the integration registered.
- **Kind declared:** register each tool with `@tool("read")`, `@tool("write")` or `@tool("destructive")`, plus `open_world=True` when it reaches the bus, the network or the internet; the kinds are defined at `ToolKind` in `apps/editor-mcp/src/editor_mcp/context.py` and reach the client as MCP tool annotations. The setting Read Only refuses every tool that is not `"read"`, except a call with `dry_run=true`, so neither may change anything.
- **Addressing:** a tool on a device takes `node_id` OR `device_address`, a tool on a group address `group_address_id` OR `group_address` (its printed address); a list takes the ids and/or the addresses (`node_ids` / `device_addresses`), a second device a prefixed pair (`template_node_id` / `template_device_address`). `ToolChecks` checks every tool.
- MCP tools access the project and the catalog only through `McpContext.run_locked` or a helper that uses it.
