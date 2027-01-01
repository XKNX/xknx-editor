# editor-gui

## Required Reading

Before making changes, read these docs:
- `docs/architecture.md` - Template/instance pattern, data flow, key principles
- "Features" in the `AGENTS.md` of the main folder - for every change, bug fixes too: read the file in `docs/features/` (main folder) that it names for each feature you work on, if it names one. A feature may already exist, and some of these files explain why something works the way it does.

## Commands

- Run tests: `uv run pytest -n 4 apps/editor-gui/src/editor_gui/plugins/<name>` for a plugin, `uv run pytest -n auto apps/editor-gui` for all (most plugins keep their tests in `plugins/<name>/tests`; root `uv run pytest -n auto` covers the whole workspace)
- Run GUI: `uv run python -m editor_gui.main`
- Generate demo project: `uv run generate-demo`
- Generate catalog from knxprod: `uv run generate-catalog [files...]`
- Use `uv run` for all Python commands (not manual venv activation)

## Adding a user interface

Register `NAME = "package.module:INTERFACE"` under `[project.entry-points."xknx_editor.interfaces"]` in the package's `pyproject.toml`. Export an `xknxeditor.app.interfaces.Interface` with that stable name, a label translated when called, and `start(start: Start)`. Import the UI toolkit and services inside `start`, which runs until the interface closes.

The launcher sets up the host and languages. Each interface must show `Start.messages` to the user, honour `--no-connect` and `--no-bus-writes` in the checked `Start.argv`, and skip `Start.left_out` when opening projects. Settings > General selects the next interface. If it fails to start, `--interface=classic` opens the built-in interface for one start.

## Plugin architecture

Features live under `src/editor_gui/plugins/<name>/`, one directory per plugin. Current plugins: `catalog`, `project`, `connection`, `monitor`, `keyring`, `signing`, `backups`, `recover`, `cockpit`, `health`, `bus_diagram`, `timeline`, `logger`, `home_assistant`, `gira_x1` (plus `base`, and the MCP server in `apps/editor-mcp`). (The old `proxy`, `virtual`, `cat` and `network` plugins were removed; the network capture is now the Monitor's Group Monitor + Bus Activity.) A plugin typically has:
- `plugin.py` — lifecycle class implementing the `Plugin` protocol (`packages/editor-app/src/xknxeditor/app/plugins/base/registry.py`): `__init__(self, api: PluginAPI)`, a `panels` property, `on_load`/`on_unload`
- `service.py` — plugin logic decoupled from imgui, sometimes exposed to other plugins as a shared service on `PluginAPI` (e.g. `connection`, `catalog`, `project`, `log`)
- `strings.py` — user-facing strings for this plugin's i18n domain (see below)
- `ui.py` — panel rendering, when the plugin owns a dockable panel

Plugins are instantiated and wired directly in `app/wiring.py::WiringMixin.__init__` (menus, panels, shutdown order); there is no dynamic discovery.

Plugins that need to interact (e.g. the Monitor listening to the CEMI frames of the KNX connection) only do so through a shared service on `PluginAPI`, never by holding a reference to another plugin instance directly.

Give each integration a package under `packages/` like `packages/home-assistant` with the service, locales and MCP tools. Only the GUI depends on it. Use the same name for its Python module and GUI plugin under `editor_gui/plugins/`. Include the package in `test_import_layers.py`, `test_translations.py` and `test_text_properties.py` and match its `messages.py` to the plugin’s `strings.py`. List its service, window and MCP registration function together in `INTEGRATIONS` in `editor_gui/app/integrations.py`. Import the tools inside that function so they load only when the server starts. An integration without a menu returns no `menu_label`; one that belongs to a device adds a tab to the device editor (`device_tab`, `render_device_tab`).

An integration can supply a `program_socket` factory on `GuiIntegration` that takes the wake callback and returns a `ProgramSocket` with its path, enabled check and handler. The web server owns the route and all access checks and passes only an accepted websocket to the handler.

## Conventions

- Add new `KnxGuiApp` members to the matching module in `editor_gui/app/`. Declare the attributes and methods they use from other app modules in `Declared` under `TYPE_CHECKING`.
- `ProjectService` is split into topic mixins in `packages/editor-app/src/xknxeditor/app/plugins/project/service_mixins/`. Add new members to the matching module or create a new one. Declare the service members each mixin uses from the others in `Declared` (`service_mixins/_declared.py`) under `TYPE_CHECKING`.
- Import from the modules of `packages/editor-app/src/xknxeditor/app/plugins/connection`, not the package: it imports nothing, as `cemi_diagnostics` builds on `xknx_server.compat`.
- `packages/editor-app/src/xknxeditor/app/plugins/connection/xknx_usb/` is a copy of `xknx.io.usb` (see `docs/features/usb.md` in the main folder): change it in the xknx fork first, then in the copy. Drop the copy for `xknx.io.usb` once an xknx release has it.
- MCP tools access the project and the catalog only through `McpContext.run_locked` or a helper that uses it.
- A new program-wide setting belongs in the Settings window (`settings_window.py`), not in a menu.
- A new menu item belongs in the menu and in the command palette (`menu_actions()`, `widgets/menu_action.py`), which `src/editor_gui/tests/test_palette_menus.py` checks.
- New filters use the shared `editor_gui.widgets.filter_box` and find rows with `xknxeditor.app.word_search`: each word anywhere in the row or the groups above it, in any order.
- Drop-downs use `combo`, or `begin_combo` with each entry drawn by `combo_entry` (`editor_gui.widgets.combo`), not `imgui.selectable`.
- A new dependency must have musllinux wheels for Home Assistant's Python (x86_64 and aarch64): the editor is installed there without building.
- Do NOT `set_assets_folder` to a dir without `fonts/`, or the default font breaks.
- All user-facing strings must be defined in each plugin's `strings.py` (or the `src/editor_gui/strings/` package for app-wide strings, `widgets/strings.py` for shared widgets) for i18n support
- Start a worker thread the user would miss when the app exits (an import, an export, a backup) with `xknxeditor.app.running_tasks.start` (or `running` around the work, `run_background` does it): exiting asks about it first and then cancels it or waits for it.
- Panels hold their own internal state; shared state is accessed via dependency-injected callbacks
- A view that reads the whole project only to tell something (Health, Device Overview, monitor names, status bar) follows an edit through `PluginAPI.late_view` (`late_views.py`): one per frame, after the frame that shows the edit, keeping its old content until then. What an action uses (an export, a value sent, an edit) is read anew when it runs
- Catalog stores immutable templates; project stores device instances with overrides
- Catalog search results must distinguish file and application variants directly in the table: show filename, program number/version, mask version, size and update date alongside name, manufacturer and order numbers. Expose all remaining metadata in selectable details.
- Alternative catalog columns start with a header-width manufacturer column, then name, order number, a header-width "Version" column, filename, followed by the remaining metadata. Give columns explicit initial widths and change the table ID when an incompatible column layout would otherwise restore unusable saved widths.
- Alternative catalog program versions are hexadecimal bytes. Display them through `application_version_text(int(value, 16))` (23 becomes 2.3, 2A becomes 2.10), keeping the raw value in metadata.
- Catalog text search ranks manufacturer matches before incidental matches in hexadecimal application IDs; never let normalization match across adjacent metadata fields. Reset the table scroll position when the search changes. Size the manufacturer column to its header, not its longest cell.
- Local catalog search results must remain fully accessible in the GUI. Render only visible rows instead of imposing an arbitrary result limit; keep clipped table rows a uniform height.
- ImGui collapsing headers do not create an ID scope. Give their contents a `push_id` scope when a button can have the same translated label as the header; test forms with all sections open.
- Visibility (visible_com_objects, visible_parameters) computed at runtime, never baked into templates
- Use one mapping and native provider per plugin family; keep profile and codec decisions in the provider. The exception is the Busch-Jaeger SmartTouch: its configuration is the application's parameters and its group objects come from the product's module objects, so it uses `ProjectService.smarttouch_*` operations instead of a provider.
- Select saved plugin configurations automatically; reading them must not change original blobs or group links.
- Copies of a device get its plug-in data (`packages/editor-app/src/xknxeditor/app/plugins/project/service_mixins/plugin_copy.py`). Data that holds what is one device's own (its address or id, devices found on its bus, group addresses) needs a rule there or in the provider's `data_for`; what a copy does not get is told through `on_lost`.
- Validate native images before bus access, with no placeholder fallback. Keep preflight read-only and full programming enabled for valid, implemented profiles.

## Browser UI (`--web`)

The same app also runs without a window: `--web` serves it to web browsers (`src/editor_gui/web/`). The app then runs on a server (a mini PC, a NAS, Home Assistant), and the user sits at another computer, tablet or phone. Every new feature has to work in both modes. `web.active_hub is not None` tells the browser mode.

**Files and folders on the user's computer.** In the browser UI the app cannot reach the user's computer directly. Its file system is the server's, and files reach the user only through the browser. So:

- **File dialogs:** use `editor_gui.file_dialogs` (`open_file`, `save_file`, `select_folder`), never `portable_file_dialogs` or other OS dialogs directly. In the browser UI they become the app's own dialogs in `web/dialogs.py`, working on the server's file folder:
  - *Open* uploads files from the user's computer (file picker or drag and drop) or picks files already in the file folder. Pass `pfd.opt.multiselect` where several files make sense.
  - *Save* writes into the file folder and then downloads the file to the user's computer when "Download to this computer" is ticked. Every caller of `save_file` tells with `file_dialogs.saved(path)` what it wrote, only after it was written completely (never after a cancel or a failure), and with `file_dialogs.renamed` when it saves under another name than the dialog returned (`with_extension` does that itself).
  - All three go into the subfolders of the file folder, never above it. Take a folder or file there only through `FileFolder` (`web/files.py`), which refuses hidden ones and links that lead outside. *Save* starts in the folder of the open project (`beside_project=False` for a file that does not belong to it, such as a new project), the others in the folder used last.
  - *Open* and *Save* download a file of the file folder with the button in its row (the open project as a complete copy, `WebHub.copy_project`) and delete one with the "x", after a confirmation; never a file of the open project (`WebHub.file_in_use`). MCP: `web_files_list`, `web_file_delete`.
  - *Select folder* takes the folder shown or names one in it, in the server's file folder, never one on the user's computer; `offer_download=True` for a folder the app writes. A feature that reads a whole local folder needs a file-based way in the browser UI, e.g. Load Products from URL or Folder offers "Choose Files…" there.
- **Opening files, folders and links:** use `editor_gui.os_open` (`open_path`, `open_url`) for files and links. They open in the user's browser, or download, instead of in an application on the server. Folders are listed in the app with downloadable files (`WebHub.show_folder`, see `KnxGuiApp._open_folder`).
- **Messages:** don't show OS message boxes or notifications. In the browser UI they would appear on the server or nowhere. Use the app's own dialogs (`widgets/dialog.py`) and toasts. Warning and error toasts are logged by themselves; what is logged in other words already gets the text of its toast as `told=` instead of `shown=`.
- **Paths:** paths the user sees or types are server paths. Don't offer a path field as the only way to choose a file.

**Screens and input.**

- **Clipboard:** the clipboard reaches the browser through ImGui's clipboard functions. Use `imgui.set_clipboard_text` / `get_clipboard_text`, not OS clipboard libraries.
- **Narrow screens:** tablets and phones get narrow layouts. Let button rows wrap (`widgets/flow.py`), use `begin_data_table` for tables, and `begin_dialog` for dialogs.
- **Touch:** touch screens have no hover and no modifier keys. Anything reachable only by hovering, by Shift/Ctrl+click or by a keyboard shortcut also needs a click, a button or a context-menu entry. A long press is the right click.
- **Shared state:** all connected browsers share one UI state, and one of them controls it. State that should differ per browser (like the zoom) is held by the page.

Tests: `src/editor_gui/tests/test_web.py`, `src/editor_gui/tests/test_touch.py`. Try a change with `uv run python -m editor_gui.main --web` (add `--web-no-browser` to keep the browser closed).

## Inside Home Assistant (`editor_gui.host`)

Home Assistant runs the editor in its browser mode. `host.home_assistant()` returns whether it runs inside Home Assistant (False: standalone). Before you change anything that differs there, read `docs/features/home-assistant.md` in the main folder: updates, exit, the MCP server, its KNX integration, language and packages.
