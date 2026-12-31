# Carel Modbus-KNX Gateway

**Carel Modbus-KNX gateway** (tab "Carel" of the device editor, `project/ui/carel.py`, edits in `packages/editor-app/src/xknxeditor/app/plugins/project/service_mixins/carel.py`, model in `xknxeditor.vendor.carel`): the configuration tool's general settings, datapoints (one per group object) and string tables, and the imported variable file (`.2cf`/`.2ct`, kept in the binary data `DcaCarel`).

- Parameters are written raw (inactive union members too, the application has no calculations).
- The group objects' flags, data point types, links, priorities, descriptions and texts belong to their datapoint: they move with it when an earlier one is deleted, and all but the links stay when its KNX type gets another size.
- Every `carel_*` operation is one undo step.
- The normal download programs it.
- Labels in the gettext domain `carel`.
- MCP `project_carel*`, batch op `edit_carel`.
- Recover reads it back (`packages/editor-app/src/xknxeditor/app/plugins/recover/carel.py`: the objects in use, cyclic sending and a register variable's size follow from the last object in use, the interval and the number of registers; texts and the crosstable chosen are not on the device).
