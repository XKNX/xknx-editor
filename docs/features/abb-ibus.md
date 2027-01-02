# ABB i-bus Tool Devices

**ABB i-bus Tool devices** (tab "ABB i-bus" of the device editor, `project/ui/abb_ibus.py`, glue `packages/editor-app/src/xknxeditor/app/programming_abb_ibus.py`): one generic tab for every module of `xknxeditor.vendor.ibus` (one per i-bus Tool extension, found by `device_for(app_id)`; pages of values, tables and actions declared with `ibus.model`, their labels translated in the gettext domain `ibus`, collected by `ibus.labels()`).

- Every read or action first checks the application the device runs (`Device.identify`) and goes through `ConnectionService.run_abb_ibus`.
- Actions that change the installation need "Allow Changes". Reading a page counts as a write as well (`Operation.writes`): every request is written into a property of the device, so Block Bus Writes stops it too.
- SA/S, SAH/S and the newer JRA/S need ABB's device descriptions, read statically from the i-bus Tool's `.msi` or DLLs (`ibus.read_descriptions`) and kept in `config_dir()/ibus_descriptions.zip` (restored at start).
- MCP `connection_abb_ibus_*`.
