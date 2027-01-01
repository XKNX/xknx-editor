# Backups

**Backups** (`backups/`, File → Backups; also opened from Project Diff): backups as self-contained ZIPs (`<name>.xknx` + `backup.json`) in a folder per project (`<name> (<guid8>)`) under the backup folder.

- Made by hand, on close (`ProjectService` emits `closing`/`closed` in `_teardown_current`) and at an interval, only when `ProjectService.state_key()` changed.
- Written through a temp file and checked (SQLite `integrity_check`, ZIP CRC).
- Pin = `<zip>.pinned`.
- Old automatic ones expire, but for the newest of each project file (`BackupInfo.source`; Save As and a second import share the GUID and so the folder).

## Imports That Replace a Project

An import (.knxproj, group address table), a new project (also from recovered devices) and Save As that replace a project file save the project in it first, open or not (`back_up_replaced`, called by `_place_project` and `save_as` through `_keep_replaced`; no backup, no replacement; Save As to the project's own file is a plain save); as that file can hold another GUID afterwards, the list and the expiry also take the backups made from the open file (`backups_of_project`).

## Restore

Restore saves the current state first and carries what the devices hold into the restored project, so what was loaded since shows as pending and their KNX Secure keys and serial numbers stay (`replace_with`, `xknxeditor.proj.core.carry_loaded`, `carry_keys`); scanned certificates stay too, all of them unless another project was imported since.

Keys of devices the backup lacks and certificates left out raise `KeysLost`, which asks first.

## Restore One Device

`BackupService.unpacked` gives the project of a backup in a temporary file for `devices_in` and `restore_device`, without a window so far (MCP `backup_list_devices`, `backup_restore_device`). `service_mixins/device_restore.py` makes the one undo step, core `proj.core.device_restore` reads the device and finds the same one in the open project: by its id while that tells (`reused_ids`, the same origin), else by its address and product. A backup of a newer version (`is_newer`) is refused, as what this version does not know would be missing in the device.

- A device the project has keeps what belongs to the physical one: address, KNX Secure keys, serial number, IP settings. Only the parts something changed in count as not loaded.
- One it has no more gets the keys and the serial number both projects know of it (`carry_keys`, as a whole restore does), as the device may hold a key loaded after the backup. All of it counts as not loaded.
- Nothing is created for it but the device: links to missing group addresses are left out and told, without its line it is refused.

## Errors, Settings and MCP

What fails while the editor ends (a backup, the write back to a network drive) is noted (`packages/editor-app/src/xknxeditor/app/exit_notes.py`) and told at the next start.

Settings in `backups.json` (`packages/editor-app/src/xknxeditor/app/plugins/backups/settings.py`).

Project Diff reads a backup `.zip`. MCP `backup_*`.
