# User Interfaces

What holds for every user interface of the editor, whatever it is built with. The rules for the built-in one (ImGui, `--web`) are in `apps/editor-gui/AGENTS.md`, those for its texts under "UI Texts" in the main `AGENTS.md`.

## Adding One

Register `NAME = "package.module:INTERFACE"` under `[project.entry-points."xknx_editor.interfaces"]` in the package's `pyproject.toml`. Export an `xknxeditor.app.interfaces.Interface` with that stable name, a label translated when called, and `start(start: Start)`. Import the UI toolkit and services inside `start`, which runs until the interface closes.

The launcher sets up the host and languages. Each interface must show `Start.messages` to the user, honour `--no-connect` and `--no-bus-writes` in the checked `Start.argv`, and skip `Start.left_out` when opening projects. Settings > General selects the next interface. If it fails to start, `--interface=classic` opens the built-in interface for one start.

Build the runtime with the integrations in `RuntimeOptions.integrations`, and pass their MCP registration functions to `McpServerPlugin.attach` as `integration_tools`. MCP tools that only this interface needs go in the same way, without a change to `apps/editor-mcp`.

## What Users Expect

- **Search:** a filter finds rows with `xknxeditor.app.word_search`: each word anywhere in the row or the groups above it, in any order.
- **Catalog results:** every result can be reached. Loading them in parts is fine, an arbitrary limit is not.
- **Application versions:** they are hexadecimal bytes. Show them through `application_version_text` (`xknxeditor.app.device_info`): 23 becomes 2.3, 2A becomes 2.10.
- **Touch:** touch screens have no hover and no modifier keys. Anything reachable only by hovering, by Shift/Ctrl+click or by a keyboard shortcut also needs a click, a button or a context-menu entry.

## Reading and Editing the Project

Use the methods of the services, which the built-in interface and the MCP server use too. How to read while the project is busy, and how to make an edit that is refused or fails halfway, is under "Calling the services" in `packages/editor-app/AGENTS.md`.
