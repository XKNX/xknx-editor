# AGENTS.md

This file provides guidance to AI coding agents when working with code in this repository. `CLAUDE.md` only refers to this file, so keep all instructions here.

**Before you plan or change anything in `apps/editor-gui`, `packages/editor-app`, `apps/editor-mcp` or `packages/home-assistant`, read `apps/editor-gui/AGENTS.md`, unless your instructions already include it.** Not every agent loads it by itself. It holds the rules for the GUI, the services (connection, project, backups, Home Assistant, …) and the MCP server.

## What Matters

Users trust the editor with real buildings. Never lose or silently change project data. The editor must not write to a device while it is uncertain what belongs there. Mark guesses as guesses, also about ETS.

- **Do what was asked, not more:** a clear request is enough to start. The tests, translations and MCP access required below belong to it, refactoring and extras do not. If your change already holds more, tell the developer first and let them decide, before you commit it or write the pull request. If nobody can answer, take it out.
- **Cause before UI:** prefer a better default to a new setting, dialog or warning, unless it was asked for or prevents harm to data or devices.
- **Real bus:** connect, write or download only when asked to. Otherwise start the editor only with `--new-instance --no-connect --no-bus-writes`, as it may connect by itself.
- **Files:** experiment on copies of project files. Never commit, discard or overwrite others' changes. Keep keys and private projects out of commits and public texts.
- **`.xknx` format:** after a change, test that a project in the old format opens and its history can be undone.
- **Say plainly** what gets slower, changes by default or reaches devices differently, and what was not tried.

## Features

What ALREADY exists. Before every change to one of these features, bug fixes too, read the file its line names, if it names one: it tells why something works the way it does. Before you build a feature, assume it may already exist: look here and grep first.

A folder without `apps/` or `packages/` before it, such as `monitor/`, is a plugin: its window is in `apps/editor-gui/src/editor_gui/plugins/`, its service mostly in `packages/editor-app/src/xknxeditor/app/plugins/`. Short paths in the files start in `apps/editor-gui/src/editor_gui/`, its `plugins/` or the feature's own folder.

- **App** (`apps/editor-gui/src/editor_gui/app`): welcome screen, recent files, shortcuts, settings window — [app.md](docs/features/app.md)
- **Command Palette** (`apps/editor-gui/src/editor_gui/app`): menus, settings and elements by name — [command-palette.md](docs/features/command-palette.md)
- **Filters and Drop-Downs** (`apps/editor-gui/src/editor_gui/widgets`): the shared fields — [widgets.md](docs/features/widgets.md)
- **Localization** (`packages/editor-app/src/xknxeditor/app`): UI and product languages — [localization.md](docs/features/localization.md)
- **Project** (`project/`): topology, buildings, functions, group addresses, history, import and export — [project.md](docs/features/project.md)
- **Device Configuration** (`project/`): parameters, group objects, updates, download — [device-configuration.md](docs/features/device-configuration.md)
- **Product Data** (`project/`): product data in the project, Compact Project, KNX master data — [product-data.md](docs/features/product-data.md)
- **Project Tools** (`project/ui/`): `tools.py` (Project Diff, Extended Copy), `device_compare.py`, `mass_linker.py`, `program_queue.py` (Operations)
- **DALI** (`packages/dali`): gateways; `project/ui/`: `dali_commissioning.py`, `gira_dali.py`, `siemens_dali.py`, `siemens_dali2.py`, `e64pro.py`
- **B.E.G. DALI Gateways** (`packages/dali/src/xknxeditor/dali/beg`): device tab, offline — [beg-dali.md](docs/features/beg-dali.md)
- **Catalog** (`catalog/`): local products and the online catalog — [catalog.md](docs/features/catalog.md)
- **Connection** (`connection/`): tunneling, routing, timeouts, protected addresses, Data Secure — [connection.md](docs/features/connection.md)
- **KNX USB** (`connection/`): interfaces, RF, couplers on the way, KNXnet/IP server — [usb.md](docs/features/usb.md)
- **Monitor** (`monitor/`): group and bus monitor, recordings — [monitor.md](docs/features/monitor.md)
- **Timeline** (`timeline/`): BottomSpace: plots decoded numeric group-value telegrams over time (fed by the Monitor's telegrams)
- **Logger** (`logger/`): BottomSpace log table with filter
- **Bus Diagram** (`bus_diagram/`): lines, rooms and who talks to whom — [bus-diagram.md](docs/features/bus-diagram.md)
- **Device Overview (Cockpit)** (`cockpit/`): table of all devices and what they need — [cockpit.md](docs/features/cockpit.md)
- **Health** (`health/`): checks of the project — [health.md](docs/features/health.md)
- **Backups** (`backups/`): backups of the project, restore — [backups.md](docs/features/backups.md)
- **Keyring** (`keyring/`): KNX Secure keys, import and export — [keyring.md](docs/features/keyring.md)
- **Signing** (`signing/`): signing key for the `.knxproj` export — [signing.md](docs/features/signing.md)
- **Recover** (`recover/`): rebuild a project from the devices on the bus — [recover.md](docs/features/recover.md)
- **MCP Server** (`apps/editor-mcp/src/editor_mcp`): the editor for AI tools — [mcp.md](docs/features/mcp.md)
- **Home Assistant** (`packages/home-assistant`): what differs inside it, its integration — [home-assistant.md](docs/features/home-assistant.md)
- **ABB i-bus Tool** (`packages/vendor/src/xknxeditor/vendor/ibus`): device tab — [abb-ibus.md](docs/features/abb-ibus.md)
- **Busch-Jaeger/ABB Touch Panels** (`packages/vendor/src/xknxeditor/vendor/smarttouch`): Plugin Config — [smarttouch.md](docs/features/smarttouch.md)
- **Carel Gateway** (`packages/vendor/src/xknxeditor/vendor/carel`): device tab — [carel.md](docs/features/carel.md)
- **Gira SmartSensor** (`packages/vendor/src/xknxeditor/vendor/lkext`): Plugin Config — [gira-smartsensor.md](docs/features/gira-smartsensor.md)
- **Griesser Actuators** (`packages/vendor/src/xknxeditor/vendor/griesser`): device tab — [griesser.md](docs/features/griesser.md)
- **Griesser JAX** (`packages/vendor/src/xknxeditor/vendor/griesser/jax`): device tab, read only — [griesser-jax.md](docs/features/griesser-jax.md)
- **Other Manufacturers' Tools** (`packages/vendor`, `plugin_providers/` in `packages/editor-app`): PowerTool, MDT, SMARTtouch (RCP), Siemens, triton

A new feature adds one line of at most about 150 characters here. Write details into `docs/features/` only where the code does not show them: reasons, special cases, what must never happen.

## Commands

```bash
uv sync                             # Install dependencies
uv run pytest -n 4 packages/download    # Run the tests of what you changed (a package, folder or file)
uv run pytest -n auto               # Run all tests (many minutes; CI does this for every pull request)
uv run ruff check                   # Lint
uv run ruff format                  # Format
uv run pyright                      # Type check (strict mode)
```

All Python commands must use `uv run` — do not activate the venv manually.

## Architecture

UV monorepo: `packages/` holds nine core libraries, the editor's services and the Home Assistant integration; `apps/` holds the GUI and the MCP server.

**Package dependency order** (bottom to top):
- `xknxeditor-namespaces` — foundation: KNX XML dataclass bindings for versions 10–14 and 20–23 (`files/`), one version-independent intermediate model (`intermediate/`) with `adapters` converting each version into it, plus `detect_version()`, `load_xml()`, `serialize_xml()`
- `xknxeditor-prod` — reads `.knxprod` archives (ZIP files), validates structure, parses manufacturer/catalog/hardware/application XMLs into the intermediate model; parameter visibility (`DynamicUI`), the JScript/VBScript runtimes, OpenKNX and `.vd1`–`.vd5` conversion; depends on namespaces
- `xknxeditor-catalog` — SQLite catalog of imported `.knxprod` hardware/applications, depends on prod
- `xknxeditor-proj` — project state management (event-sourced SQLite `.xknx`, `.knxproj` import/export and signing, group-address export), depends on namespaces and xknxproject
- `xknxeditor-datasecure` — parses/serializes KNX keyring XML and decrypts, re-encrypts and signs it, depends on namespaces
- `xknxeditor-download` — programs applications and individual addresses into real devices (load procedures, memory images, preflight, KNX Secure) over xknx, depends on namespaces and prod
- `xknxeditor-dali` — commissioning of DALI gateways over KNX (MDT, Theben/IPAS, Siemens DALI-2; classic Siemens scan), depends on prod and download
- `xknxeditor-vendor` — reproduces manufacturers' configuration tools (PowerTool, SmartTouch, ABB i-bus Tool, MDT, Carel, Griesser, …), which set up a device beyond its ETS parameters, depends on namespaces, prod and download
- `xknxeditor-recover` — reconstructs devices by reading them back from the bus, depends on namespaces, prod, catalog and download
- `xknx-editor-app` (`packages/editor-app`) — the editor's services without a user interface (project editing, connection, monitor, backups, recover, integrations interface, …), used by both apps; depends on all packages above
- `xknx-editor-mcp` (`apps/editor-mcp`) — the MCP server; depends on the services
- `xknxeditor-home-assistant` (`packages/home-assistant`) — Home Assistant service, host link and MCP tools, depends on the services, MCP and proj
- `apps/editor-gui` — project editor GUI app; consumes all packages; see `apps/editor-gui/AGENTS.md` (also for the browser UI, `--web`, which every GUI feature has to support)

**Import paths** use the `xknxeditor` namespace package (src layout):
- `from xknxeditor.namespaces import ...`
- `from xknxeditor.prod import ...`
- `from xknxeditor.catalog import ...`
- `from xknxeditor.proj import ...`
- `from xknxeditor.datasecure import ...`
- `from xknxeditor.download import ...`
- `from xknxeditor.dali import ...`
- `from xknxeditor.vendor import ...`
- `from xknxeditor.app import ...` (the services)
- `from xknxeditor.home_assistant import ...`
- `from xknxeditor.recover import ...`

**Outside `packages/` and `apps/`:** `scripts/build_ets_helpers.py` builds the .NET export helpers into `proj/core/_prebuilt/` (CI, before PyInstaller); `scripts/check_ha_xknxproject.py` checks daily that the editor writes project data for the xknxproject Home Assistant pins; `tools/` holds Windows-only generators whose output is committed (`jscript_oracle`, `vbscript_oracle`: golden results for the script runtimes in `packages/prod/tests/script`; `dotnet_regex_oracle`: .NET's answers for the text patterns in `packages/prod/tests/text_pattern`; `xknx_sans`: the bundled font and line-break table) and `download_cases` (local test cases from ETS recordings of downloads, compared offline); `docker/` and `unraid/` the browser-UI container image and its Unraid template.

**Generated code** lives under `**/files/` and `**/intermediate/` (e.g. `xknxeditor.namespaces.files`) — never edit these directly. Both are excluded from linting and type checking.

## Code Style

- Pyright strict mode; all public APIs must be fully typed
- Ruff rules: E, W, F, I, UP, B, SIM, RUF — double quotes, 4-space indent, LF line endings
- For display sorting, prefer standard-library natural sorting and a small character mapping. Do not add a collation dependency for perfect locale matching unless explicitly required.
- Keep README changes brief and user-facing; omit fixes and minor behavior changes unless requested. For small features, one short sentence is enough; prefer updating an existing sentence over adding a paragraph. Keep AGENTS.md limited to essential, lasting rules.

## Tests

- Test coverage is measured in CI and should keep growing. Whenever you change code, check the code you touched and the code around it (the rest of the function, class or module) for behaviour no test covers, and add tests where they are useful — also when the change itself needed none.
- While developing, run only the tests of the code you changed and of what uses it, with `-n 4`, and leave the full suite to CI: several sessions often test on the same machine, and full runs slow each other down.
- Outside `packages/prod` and `packages/namespaces`, the root `conftest.py` parses the same application XML only once per test process. `load()` still returns objects of its own on every call, so a test can change them without `deepcopy`.
- Prefer tests of behaviour over tests of implementation details; GUI code can be tested headless with an imgui context (see `apps/editor-gui/src/editor_gui/widgets/tests/test_dialog_placement.py`) or by calling methods on a stub (see `apps/editor-gui/src/editor_gui/tests/test_exit.py`).

- Code that keeps data per xknx object (`XKNX`, its interface, management, …) is tested with the real object, not a stand-in: they use `__slots__` (no weak references, no extra attributes), which a `MagicMock` or a plain class hides.
- Keep large capture fixtures optional, Git-ignored and excluded from distributions.

## UI Texts

These rules apply to every English text the GUI shows (the msgids in each `strings.py`):

- **Title case** for window and dialog titles, menu and context-menu items, buttons, tab names, section headers and separator texts, table column headers, and labels beside or above fields.
  - Capitalize every major word.
  - Keep minor words in lower case unless they are the first or last word: a, an, the, and, but, or, nor, as, at, by, for, from, in, into, of, off, on, onto, per, to, via, with.
  - Write abbreviations and names as they are spelled: URL, KNX, OpenKNX, .knxprod.
  - Examples: "Load Products from URL or Folder…", "Choose Folder…", "Restore Default Layout", "Replace with (Template)", "Index of Access Identification Code".
- **Sentence case** for everything else: option texts in radio buttons and drop-downs, checkbox texts, hints, tooltips, messages, toasts and log texts. They start with an upper case letter, and the rest stays as written ("Not accepted", "Nothing new imported (already in the catalog)").
- **Ellipsis:** a button or menu item that opens a dialog or a file picker ends with "…" (the single character U+2026, not three dots), e.g. "Save…", "Load KNX Product (.knxprod/.vd1-.vd5)…".
- **Texts from data** (KNX master data, xknx field names) shown as labels go through `editor_gui.widgets.dpt_value.title_case`.
- **Counts:** a text with a number in it uses the right singular or plural word, in English and in every language, never a suffix like "device(s)" or "Gerät(e)". It goes through the translator's plural form (gettext `msgid_plural`, one `msgstr[n]` per form the language's `Plural-Forms` has, e.g. three in Czech, Polish and Russian, one in Japanese and Chinese). A sentence with several counts is put together from parts, each with its own count. A count that only stands beside a label ("Parameters (12)", "3/20") needs no plural form.
- **Translations** (`locales/<language>`, one folder per UI language in `xknxeditor.app.languages`) follow the conventions of their own language, not these rules.
  - When a msgid changes, update the entry in the `.po` file of every language and compile them to `.mo` again.
  - Compile with Babel, which needs no gettext installation (same on Windows, Linux and macOS): `uv run --with babel pybabel compile -d <locales dir> -D <domain>` compiles every language of a domain, `-l <language>` only one. The domain is the name of the `.po` file, e.g. `project` in `packages/editor-app/src/xknxeditor/app/plugins/project/locales`, or `editor_gui` in `packages/editor-app/src/xknxeditor/app/locales`.
  - `apps/editor-gui/tests/test_translations.py` checks that every msgid is translated; `test_text_properties.py` that every text can be shown in every language, keeps the `{placeholders}` of the English text, and that a label per field (a dict) has no label twice.

## MCP

Every new UI feature gets MCP access in the same change:
- **Read and write:** whatever the user can see in the GUI, an MCP client can read; whatever the user can change, it can change too. Add or extend the tools in `apps/editor-mcp/src/editor_mcp/tools` or the integration’s own `mcp_tools.py`, plus a `project_batch` op where bulk edits are likely.
- **Same behaviour as the GUI:** use the service methods the GUI uses, so every edit is one undo step with the same checks and messages.
- **Documented and tested:** describe parameters and results in the tool's docstring (the client only sees that), and test the tools in `apps/editor-mcp/src/editor_mcp/tests` or the integration’s tests. Run `ToolChecks` from `editor_mcp.tests.tool_checks` with the integration registered.
- **Kind declared:** register each tool with `@tool("read")`, `@tool("write")` or `@tool("destructive")`, plus `open_world=True` when it reaches the bus, the network or the internet; the kinds are defined at `ToolKind` in `apps/editor-mcp/src/editor_mcp/context.py` and reach the client as MCP tool annotations. The setting Read Only refuses every tool that is not `"read"`, except a call with `dry_run=true`, so neither may change anything.
- **Addressing:** a tool on a device takes `node_id` OR `device_address`, a tool on a group address `group_address_id` OR `group_address` (its printed address); a list takes the ids and/or the addresses (`node_ids` / `device_addresses`), a second device a prefixed pair (`template_node_id` / `template_device_address`). `ToolChecks` checks every tool.

## Command-Line Options

Every new command-line option of the editor is documented in the same change: in `editor_gui.cli` (the `--help` text) and in the options tables of `README.md` ("Command Line" for general options such as `--password-file`, the browser UI's, or "Started by Another Program" for options a launcher such as the Home Assistant integration passes); options of `editor_gui.host` also in `docs/features/home-assistant.md`.

## Adding a New Package

1. Create `packages/<name>/` with `pyproject.toml` (`name = "xknxeditor-<name>"`), `src/xknxeditor/<name>/__init__.py`, `src/xknxeditor/<name>/py.typed`, and `tests/`
2. In the root `pyproject.toml`, add `"xknxeditor-<name>"` to the dependencies and `[tool.uv.sources]`, and `packages/<name>/src` to `[tool.coverage.run]`; add it to `pyrightconfig.json` and to the list under "Architecture" too
3. Run `uv sync`
