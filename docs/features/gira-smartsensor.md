# Gira SmartSensor

**Gira SmartSensor** (provider `packages/editor-app/src/xknxeditor/app/plugin_providers/gira_lkext.py`, model, compiler and download in `xknxeditor.vendor.lkext.smartsensor`): Plugin Config shows the plug-in data `244_Info` as a tree of sections with Add/Delete/Move actions (the plug-in's questions as `PluginConfirmation`, Yes/No in the panel), the internal group addresses, the background picture library (actions with a file: `PluginAction.open_filters`/`save`) and a read-only Resources section computed with the project's links (`StatusSectionProvider`, added by `ProjectService.plugin_sections`).

## Links, Flags and Priority

Edits see the project's links as the plug-in does (`LinkedEditProvider`, `ProjectService.group_links_for`, also without an individual address), and the objects are keyed by their record handle, so an object the plug-in creates again loses its links.

The data holds the objects' flags (the plug-in never writes the read-on-init flag to the project, so only flags the project changes are stored) but no priority (`fixed_priority`: Low is shown and downloaded, another one refused) and gets the project's links at compile, `.rbg` and `.knxproj` export (`plugin_export.binary_data_for_export`).

## Character Set

The character set is product data in `config_dir()/gira_smartsensor_charset.ezs`.

## Recover and Import

Recover reads the device back (`read_device`/`recover`, `smartsensor.recover`: what the device does not keep comes from a new configuration, `with_framework`).

Import Project… takes the plug-in's configuration export (`.rbg`) and a compiled image (`.x19`).

An import whose group addresses the project lacks asks to create them (`ProjectService.import_plugin_project(group_addresses=)`, `MissingGroupAddresses`, for every provider) or to import without links (only a provider with `PluginCapabilities.import_without_links`).

## Texts and MCP

Labels in the gettext domain `lkext` (`catalog.labels()`).

MCP `gira_smartsensor_*`, `project_gira_smartsensor_*`, batch op `edit_gira_smartsensor`.
