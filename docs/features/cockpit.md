# Device Overview (Cockpit)

**Cockpit** (`cockpit/`, MainDockSpace): site-wide device table (address/name/room/product/loaded/status, last download and serial number hidden at first; column settings are stored by table id and position, so a changed column order needs a new id), "needs attention" filter + per-device issue tooltip, click-to-select.

Rows cached by `ProjectService.revision`.

Bulk program/test actions not yet wired.
