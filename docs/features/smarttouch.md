# Busch-Jaeger/ABB Touch Panels

**Busch-Jaeger/ABB touch panels** (SmartTouch 7/10, IP-Touch 7/10, RoomTouch, FTS-Display; `packages/editor-app/src/xknxeditor/app/plugins/project/smarttouch.py`, edits in `packages/editor-app/src/xknxeditor/app/plugins/project/service_mixins/smarttouch.py`, panel `project/ui/smarttouch.py` in Plugin Config): what differs per family (grid, page channels, limits, function lists, control types, main homepage rule, RoomTouch mounting) is the `Profile` of `xknxeditor.vendor.smarttouch.profile` (`family_of` by application number and version).

Tree of start pages, rooms, floors, fault and alarm messages, logic functions, scene actuators, time programs, RTCs and settings, the page's control grid, and the selected item's parameters (its hidden blocks shown, `ProjectService.smarttouch_item_parameters`/`_channel_parameters`).

Every `smarttouch_*` operation is one undo step and keeps the configuration tool's navigation blob in step (`_persist_param_changes`).

A toolbar for the tool's project files (`.stpl`, `smarttouch_export_project`/`_import_project`), the SD card image (`smarttouch_pid`), Clear All, Repair, copy/cut/paste (`smarttouch_paste`), favourite controls (kept in the blob) and the building structure (`smarttouch_import_building`).

Several-step operations on the live device through `smarttouch.Live`.

Model in `xknxeditor.vendor.smarttouch`.

MCP `project_smarttouch*` and the batch op `edit_smarttouch`.

Recover reads a panel back through its function table (`packages/editor-app/src/xknxeditor/app/plugins/recover/smarttouch.py`, `xknxeditor.vendor.smarttouch.recover`).
