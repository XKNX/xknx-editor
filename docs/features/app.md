# App

**App**: XKNX window/app icon + bundled fonts under `src/editor_gui/assets/`.

- Welcome screen when no project is open (closing it starts an untitled project in `untitled/` of the data folder, listed in Recent files, removed again when it was never changed; Ctrl+S offers Save As for it).
- Recent files (File > Open Recent, persisted in `packages/editor-app/src/xknxeditor/app/settings.py` `app.recent_files`; the General setting Open Last Project on Startup, off by default, opens the most recent at the start).
- Shortcuts Ctrl+N/O/S.
- Determinate "opening project" progress bar (per-device, via `ProjectService.build_progress`).

## Settings Window

**Settings window** (`settings_window.py`; File > Settings…, Ctrl/Cmd+, , the gear at the menu bar's right end): pages General, Connection, Backups, AI/MCP, Folders, searchable by name in the interface language and English.

Each setting is a `Setting` (key, label, kind, get/set, choices, hint); plugins contribute theirs (`ConnectionPlugin.settings()`, `BackupsPlugin.settings()`), and MCP `settings_get`/`settings_set` use the same get/set.

The values stay in JSON under `config/`.
