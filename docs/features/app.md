# App

**App**: XKNX window/app icon + bundled fonts under `src/editor_gui/assets/`.

- Welcome screen when no project is open (closing it starts an untitled project in `untitled/` of the data folder, listed in Recent files; Ctrl+S offers Save As for it). Once closed it is removed again if nothing was ever written to it, but not when it has a recording of the Group Monitor, when another editor has it open, or when it was worked on in a local copy.
- Recent files (File > Open Recent, persisted in `packages/editor-app/src/xknxeditor/app/settings.py` `app.recent_files`; the General setting Open Last Project on Startup, off by default, opens the most recent at the start, unless it is missing or another editor has it open).
- Determinate "opening project" progress bar (per-device, via `ProjectService.build_progress`).

## Settings Window

**Settings window** (`settings_window.py`; File > Settings…, Ctrl/Cmd+, , the gear at the menu bar's right end), searchable by name in the interface language and English. General stays first, the other pages follow by title; an integration such as Home Assistant can add its own (`IntegrationPlugin.settings_page`).

Each setting is a `Setting` (key, label, kind, get/set, choices, hint); plugins contribute theirs (e.g. `ConnectionPlugin.settings()`, `BackupsPlugin.settings()`), and MCP `settings_get`/`settings_set` use the same get/set, with two limits: of a `secret` MCP only tells whether it is set, and `mcp_may_set` leaves some values to the user.

The values stay in JSON files in the data folder of the user (`settings.config_dir()`).
