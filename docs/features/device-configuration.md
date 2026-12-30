# Device Configuration

**Device configuration** (`project/ui/configure.py`, the "Configure"/editor panel, MainDockSpace):

- Device panel, **Additional Individual Addresses** (`_render_additional_addresses`): the tunnel addresses of an IP interface, and the group addresses assigned to each tunnel or USB port (`ui/tunnel_group_addresses.py`, `ProjectService.bus_interfaces`/`change_bus_interface_group_addresses`; MCP `project_get_bus_interfaces`, `project_change_bus_interface_group_addresses`). The dialog shows how many group addresses each coupler routes before and after the change (`ProjectService.coupler_routing`, MCP `project_preview_bus_interface_group_addresses`). Inside Home Assistant, "Suggest from Home Assistant…" opens it with what the tunnel lacks of the group addresses Home Assistant uses (`HomeAssistantService.addresses_for_tunnel`, MCP `home_assistant_suggest_tunnel_group_addresses`)
- Device panel, **Update Application Program Version** and **Update Results…** (`ui/update_loss.py`): what each update did since the project was opened, kept in the service only (`ProjectService.application_update_results`, MCP `project_application_update_results`), with whether its undo step is in effect; Save As keeps it, never written to the project file
- **Reset All Parameters…** (`ui/parameter_reset.py`, device menus of Topology and Buildings; `service_mixins/parameter_reset.py`; MCP `project_preview_reset_parameters`, `project_reset_parameters`): the device gets the values, module instances and group objects of one added new, by one step (`ResetDeviceParameters`) that takes all stored values away, those of modules switched off too, instead of setting each to its default; gray with the reason (`ResetRefusal`), e.g. for a device with a `manufacturer_tool` tab or plug-in data
- tab **Group Objects**: `widgets/group_objects_widgets.py::GroupObjectsTable` — "Controlled by Parameters" in a row's menu lists the visible parameters that decide about the object (`xknxeditor.app.controlling_parameters`, MCP `controlled_by` in `project_get_com_object`), a click opens one on its page (`widgets/parameter_jump.py`)
- **Programming/Download**: what a download with `DownloadScope.PARTIAL` loads is decided by `partial_scope` before anything is loaded.

## Creating and Filtering Group Objects

**Group Objects tab**: "Create Group Addresses (N)" for the checked objects takes free addresses (from a start address on, when one is entered) with the data type of the object, and links each as its sending address.

All / Linked / Without link beside the search (`LinkFilter`, MCP `linked_only`/`unlinked_only`): an object linked meanwhile stays in the list until the choice or the device changes; Health's unlinked finding opens it with "Without link" (`ProjectService.request_objects_without_link`). The list can have more objects than Health counts, which leaves out those without the Communication flag; a line below says so.
