# Signing

**Signing** (`signing/`, no dock panel; opened from Settings > General, the command palette and the export): the Signing Key dialog for `.knxproj` export. The key is extracted from the user's own ETS DLL or entered by hand. The built-in placeholder key is never shown.

The export flow shows the dialog on top of the Export Project window (`app/export_signing.py`: what the file is for, the ways of that ETS version from `app/export_ways.py`, and whether ETS opens the file from `xknxeditor.app.export_outcome`, which the summary and MCP say too).

The way with a dongle writes the project store itself (`project_store_serialize`), and less than the `.knxproj` export does. `left_out_of_store` in `project_store_left_out.py` (package `proj`, also `StoreStreams.left_out`) counts what a project has of the rest; the editor lists it before the export, which can be cancelled, and again in the result. Left out are:

- **Devices:** those on no line; serial number, last download and what is loaded, keys and passwords of KNX Secure, bus interfaces, installation hints, channel names, radio settings, descriptions and comments of additional individual addresses.
- **Topology:** descriptions and comments of areas and lines, names of segments, domain addresses, additional group addresses and bus access of a line, the multicast address and key of the IP routing.
- **Project:** functions, trades, completion status (except the project's own), the BCU key (the store always gets the same fixed one), point-to-point links, device certificates, attached files, project and contract number, end date, tags, to-do and history entries.

Left out without being announced: the default line of the installation and attributes the editor only carries along, such as the timing of the IP routing. Nobody has checked yet what ETS makes of such a project; writing more needs a project written by ETS 6 as a reference. Do not guess element names: ETS can drop a whole area on a mistake. What the writer learns to write has to go from the list.

The way through the installed version 6 can put the project into its project store instead of a file (`ets_local_add`, the helper's `--keep-in-ets`; MCP `project_export_via_ets(add_to_ets=True)`), never over another project. When asked (`replace=True`, `--replace-in-ets`, `replace_in_ets=True`), it replaces an earlier state of the same project (same ID and GUID) as a whole, in the work folder `.P-XXXX.xknxtmp` of `project_store_exchange`; what was changed in the store since is lost. It checks the GUID again after the first rename and stops while any work folder of the store holds `old` and `new`: that is the only copy of a project.
