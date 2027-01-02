# Device Overview (Cockpit)

**Cockpit** (`cockpit/`, MainDockSpace): site-wide device table (address/name/room/product/loaded/status, last download and serial number hidden at first; column settings are stored by table id and position, so a changed column order needs a new id), "needs attention" filter + per-device issue tooltip, click-to-open; several selected with Ctrl/Shift+click, Ctrl+A or the row's menu (touch), which is the project's one selection (`set_multi_selection`, as in the Topology tree).

Rows cached by `ProjectService.generation` and `revision`.

Bulk program/test actions not yet wired.
