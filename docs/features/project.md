# Project

**Project** (`project/`): the service in `packages/editor-app/src/xknxeditor/app/plugins/project/` (one mixin per topic in `service_mixins/`), the window in `apps/editor-gui/src/editor_gui/plugins/project/` (`ui/topology.py`, `ui/spaces.py`, `ui/group_addresses.py`).

- The General setting "Show the description of a device before its name" for the device rows of Topology and Buildings (`widgets/description.py::described_row_label`).
- Several devices selected with Ctrl/Shift+click, Ctrl+Space or, for touch, the items of their menu (`ui/selection_items.py`, shared with Group Addresses and its linked objects).

## Building Functions

- "Used For" in the menu of a group address of a function chooses its role, else it is derived (`FunctionGroupAddressInfo.effective_role`, as the export writes it), MCP `project_set_function_group_address_role`.
- The details of a group address link to those it is in (`functions_of_group_address`, over MCP in `project_get_element`).
- The details of a function, and of a group address selected below one, list the linked group objects with their direction (`ui/linked_object_rows.py`, `ProjectService.function_group_objects`/`linked_group_objects`, the direction by `link_direction` as in the Bus Diagram; over MCP in `project_get_element` of the function).
- Lights and blinds are suggested from the links of the actuators with "Suggest Functions…" in the menu of "Buildings" (`ui/function_suggestions.py`) and through MCP (`project_suggest_functions`, `project_accept_suggested_functions`), searched on a copy of the project beside the window (`packages/editor-app/src/xknxeditor/app/plugins/project/function_search.py`, `ProjectService.function_candidates`/`accept_function_candidates`).
- A switchable or dimmable light, a socket or a blind made from chosen group objects with "Function from Group Objects…" in the "Add" menu of a room (`ui/light_from_objects.py`, MCP `project_preview_function`, `project_apply_function_preview`): `ProjectService.preview_function` shows what it would be (core `proj.core.function_preview`), `apply_function_preview` makes exactly that as one undo step, or refuses when the project changed since.

## Group Addresses

- A new main or middle group gets the first free number of its level unless one is asked for. The Free style has neither (`create_group_range` returns `None`), the two-level style no middle groups.
- Deleting a group deletes the group addresses below it and their links, as one undo step. A group object that loses its sending address gets another of its addresses for it (`_append_keeping_senders`).
- "Link Group Objects…" above the list of linked objects and in the menu of one address links ticked objects of several devices (`ui/link_objects_dialog.py`, listing what the Mass Linker lists, linked through `mass_link_group_addresses`; MCP `project_link_group_addresses`).

## Project of a Newer Version

A file whose number (`PRAGMA user_version`) is higher than `SCHEMA_VERSION` is asked about on opening (`NewerProject`, like `LocalCopyConflict`; over MCP `newer` of `project_open`): a copy beside it, or the project itself. Restoring a backup of a newer version does not ask, as the backup stays, but tells it.

- The number is never lowered: else the next older version does not ask, and the newer one takes the file for one it has to convert.
- When to raise it: at `SCHEMA_VERSION` in `proj/db.py`. Versions up to 0.19.1 do not ask and lower it.
- A step this version does not know (`UnreadableStep`) is told by itself, without the number, and only when it is to be undone or redone.

## Local Copy of a Project on a Network Drive

`local_copy.py` explains how the file on the drive and the copy are compared.

- What is read from the drive is the last complete state: with the journal a crash left there, which stays where it is (`copy_whole`). Its digest is that of this state, not of the half-written file.
- A damaged copy is never written back, also when the file on the drive is gone (`DamagedCopy`); the message names the copy.

## Copies and Open Fields

A comment is stored when its field loses the focus. What copies the project at the user's request (a backup, an export, a download in the browser) calls `store_open_edits` first, on the UI thread, where the fields are drawn. Automatic backups do not: each would end the undo step being typed.

## Project Log

**Project Log** (`ui/project_log.py`) shows the `ProjectInformation/ProjectTraces` of an imported project. Their comments are encrypted and stored and exported as they came. They are only decrypted for display, with a key the editor does not ship: the user extracts it from the `Knx.Ets.Common.dll` of an own ETS (`packages/editor-app/src/xknxeditor/app/trace_key.py`), and until then they are shown as encrypted.

## Export

A `.knxproj` can be written by the editor, with or without a certificate from MyKNX, or by an installed ETS, or go into the project store of ETS 6 (`apps/editor-gui/src/editor_gui/app/export_ways.py`, see [signing.md](signing.md)).

## Filter Table of a Coupler

A coupler's context menu has **Show Filter Table…** (`ui/filter_table.py`): the group addresses it routes (computed as for a download, `ProjectService.coupler_filter_table`/`is_coupler`), shown in a dialog and exportable as CSV; MCP `coupler_filter_table`.

## Renaming with F2

**Renaming with F2** (`project/ui/name_focus.py`, `project/ui/tree_rows.py`): F2 in a tree goes to the name in the details; Enter and Escape give the tree the keyboard back, and the first Down/Up goes to the row that was beside the element before its new name sorted it elsewhere or a filter hid it.

Every row of these trees is told to `TreeRows.row` before and `keyboard_moved_here` (`widgets/tree.py`) after it is drawn. Rows out of view that are not drawn are told together with `TreeRows.rows`, but for the selected one and those `TreeRows.needed` and `TreeRows.wants` name.

## Open Branches of the Trees

**Open branches of the trees** (`project/ui/tree_branches.py`): which branches of Topology, Buildings and Group Addresses the user opened or closed, kept per project GUID in `tree_branches/` of the data folder, only where they differ from the first start. imgui keeps what is open while the editor runs; what a filter or a jump opened (`reveal`) is never stored. A new kind of branch belongs into the `_all_branches` of its panel, else its state is forgotten.
