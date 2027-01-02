# Monitor

**Monitor** (`monitor/`, panel "Monitor"):

- "Group Monitor": an address without a type in the project is written as one the user chooses (`widgets/type_choice.py`). Up and Down in the text fields of its command bar bring back the last 50 commands sent (`monitor/command_history.py`). A value that does not fit the type of today leaves the fields empty, and Write waits until something is entered.
- "Bus Monitor" (a real KNXnet/IP bus monitor tunnel, CRI layer 80h, via `packages/editor-app/src/xknxeditor/app/plugins/connection/busmonitor.py`, or a USB interface in bus monitor mode, `usb.UsbBusmonitorConnection`; not with routing or local device access; closes the normal connection while it runs, sending/downloads are refused).
- "Bus Activity" (the connection's communication other than group telegrams: every frame the app sends, hooked in `ObservableKNXIPInterface*.send_cemi`, plus every received frame that is not a group telegram and not a positive L_Data.con; Group Monitor + Bus Activity hold every frame of the normal connection).
- "Group Objects": sorted by a click on a header (`monitor/object_order.py`), only when something changed, and the rows keep their places while the mouse aims at one.

The values of main type 1, 2.001 to 2.012 and 20.102 are translated in `xknxeditor.app.value_texts` for all windows; over MCP they stay English. The values of an address without a data type are shown in the one type all its linked group objects have, here, in the Timeline and over MCP (`ProjectService.value_types`); what is sent never takes it. With a project open, a value the monitor tables cannot decode has the reason behind its octets (`monitor/raw_reason.py`, over MCP `raw_reason`); only a wrong length has the warning color.

## Recordings and Filters

Recordings are imported and exported as CommunicationLog XML (`http://knx.org/xml/telegrams/01`). Print (own PDF writer `monitor/pdf.py`: Helvetica where WinAnsi has every letter, else the used part of the bundled fonts, `monitor/pdf_fonts.py`) always has the same columns (`PRINT_COLUMNS`), Copy the shown ones. Copy takes the selected telegrams, also those a filter hides, else all shown.

- Double-click a row shows its source device in the Editor.
- The context menus of all tabs show a group address or device in the project (`monitor/address_menu.py`: gray with the reason when it cannot be shown, looked up in the project when the menu opens and again at the click, as the index of the tables can be behind an edit; additional addresses of tunnels count too).
- Filter via the shared `filter_box`, and by address with the context menu of a telegram (`packages/editor-app/src/xknxeditor/app/plugins/monitor/address_filter.py`, kept per monitor in its `Channel`, cleared with the project).

MCP `network_*` tools read/drive the Group Monitor + Bus Activity logs together (`apps/editor-mcp/src/editor_mcp/tools/network.py`); only `network_statistics` counts the Group Monitor alone.
