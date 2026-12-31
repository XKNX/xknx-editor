# Griesser Actuators

**Griesser actuators** (MSX-2/2F, MSX-6, MGX-9; tab "Griesser" of the device editor, `project/ui/griesser.py`, edits in `packages/editor-app/src/xknxeditor/app/plugins/project/service_mixins/griesser.py`, model and the product and motor library in `xknxeditor.vendor.griesser`): each channel's facade product (`PID_PROD_FASSADENPRODUKT#n`, `<library>\\<id>`, empty for GENERAL 2052) and motor (`PID_PR_MOTORID#n`), project-only parameters.

- Only the channels whose product parameter is active are listed.
- A choice writes the product's or motor's settings raw (also those the library hides, which do not count as changed), a copy the source channel's values, one undo step each (`griesser_set`, `griesser_copy`).
- Product names and the labels in the gettext domain `griesser`.
- MCP `project_griesser*`, batch op `set_griesser`.
