# Filter Fields and Drop-Downs

## Filter Fields

**All search/filter fields** use the shared `editor_gui.widgets.filter_box` (input + clear button): Topology, Group Addresses, Buildings, Catalog (local+online), Parameters (label and shown value, then behind one line at the end of the page tree what only an option not chosen has, `option_pages`; `packages/editor-app/src/xknxeditor/app/parameter_search.py`, also used by the MCP tools), Group Objects, Group Monitor, Bus Monitor, Logs (Logs also has a level dropdown).

**Filter widget location**: `editor_gui/widgets/filter_box.py`.

## Drop-Downs

**Drop-downs** (`editor_gui/widgets/combo.py`): `combo`, or `begin_combo`/`end_combo` with each entry drawn by `combo_entry` (a rule in `apps/editor-gui/AGENTS.md`): typing moves to the matching entry, the chosen one is in view, up to 20 rows.

A list with a filter field of its own draws its entries itself.
