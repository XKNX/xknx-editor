# Signing

**Signing** (`signing/`, no dock panel; opened from Settings > General, the command palette and the export): the Signing Key dialog for `.knxproj` export. The key is extracted from the user's own ETS DLL or entered by hand. The built-in placeholder key is never shown.

The export flow shows the dialog on top of the Export Project window (`app/export_signing.py`: what the file is for, the ways of that ETS version from `app/export_ways.py`, and whether ETS opens the file from `xknxeditor.app.export_outcome`, which the summary and MCP say too).

The way through the installed version 6 can put the project into its project store instead of a file (`ets_local_add`, the helper's `--keep-in-ets`; MCP `project_export_via_ets(add_to_ets=True)`), never over another project. When asked (`replace=True`, `--replace-in-ets`, `replace_in_ets=True`), it replaces an earlier state of the same project (same ID and GUID) as a whole, in the work folder `.P-XXXX.xknxtmp` of `project_store_exchange`; what was changed in the store since is lost. It checks the GUID again after the first rename and stops while any work folder of the store holds `old` and `new`: that is the only copy of a project.
