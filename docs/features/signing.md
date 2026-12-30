# Signing

**Signing** (`signing/`, no dock panel; opened from Settings > General, the command palette and the export): the Signing Key dialog for `.knxproj` export. The key is extracted from the user's own ETS DLL or entered by hand. The built-in placeholder key is never shown.

The export flow shows the dialog on top of the Export Project window (`app/export_signing.py`: what the file is for, the ways of that ETS version from `app/export_ways.py`, and whether ETS opens the file from `xknxeditor.app.export_outcome`, which the summary and MCP say too).
