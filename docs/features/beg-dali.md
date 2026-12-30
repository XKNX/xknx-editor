# B.E.G. DALI KNX Gateways

**B.E.G. DALI KNX gateways** (93302/93338, applications 7401/7405; tab "B.E.G. DALI" of the device editor, `project/ui/beg_dali.py`, edits in `packages/editor-app/src/xknxeditor/app/plugins/project/service_mixins/beg_dali.py`, model in `xknxeditor.dali.beg`): the configuration B.E.G.'s DALI app keeps in the binary data `BegDaliKnxGateway` (gateway name and description, the DALI devices with short address, device number (`max_device_number`: 0 to 63, 0 to 15 for a control device on hardware 2.0), location, groups, a lamp's 16 scene levels and the parameters with a field per kind: choice, switch, level, number), and the application's "Device n"/"Device Type n" parameters checked against the device-number binding (`ets.binding_mismatches`, for the four known application versions).

- Without stored data the first change starts the app's empty configuration (`editing.new_project`).
- Every `beg_dali_set_*` operation is one undo step (`persist_device_blob`) and writes the gateway's individual address into it as the app does.
- `beg_dali` is cached by revision, the panel makes its texts once per summary.
- Offline only: the app programs the gateway and its DALI devices, `manufacturer_tool` coverage partial with a note of its own.
- The app's texts in the gettext domain `beg` (7 languages, else English), the tab's in `beg_dali`.
- MCP `project_beg_dali` (read), `project_beg_dali_edit`, batch op `edit_beg_dali`.
