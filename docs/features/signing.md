# Signing

**Signing** (`signing/`, menu entry, no dock panel): the Signing Key dialog for `.knxproj` export (view/edit/save, extract it from the installed DLL).

The export flow shows it on top of the Export Project window (`app/export_signing.py`: what the file is for, the ways of that ETS version from `app/export_ways.py`, and whether ETS opens the file from `xknxeditor.app.export_outcome`, which the summary and MCP say too).

The way through the installed version 6 can put the project into its project store instead of a file (`ets_local_add`, the helper's `--keep-in-ets`; MCP `project_export_via_ets(add_to_ets=True)`), never over a project with the same ID or GUID.
