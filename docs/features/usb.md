# KNX USB Interfaces

**KNX USB interfaces** (`packages/editor-app/src/xknxeditor/app/plugins/connection/usb.py`): cEMI, else EMI2/EMI1 converted to cEMI.

The scan lists the known interfaces plus any HID device of the KNX USB vendors in `KNX_USB_VENDOR_IDS`.

Without a bus connection the interface is open but its link is down; with Data Secure the tables are in place during its setup (while its individual address is unknown, Data Secure telegrams are not sent).

## Individual Address

Gateway menu > USB Interface… (MCP `connection_set_usb_interface_address`, `connection_check_individual_address`) sets the interface's individual address by opening the connection again with it (written only when it differs; a failed write reconnects without it) and checks with "Address Free?" whether a device uses an address.

## KNX RF

The domain address of a KNX RF interface (`USBInterfaceInfo.medium`, from its mask version, else from its cEMI server) is set in the same dialog, also from one of the project's RF lines, or with MCP `connection_set_usb_interface_domain_address`. Unlike the individual address it is written on the open connection, which stays open.

The editor does not store it. When the interface is unplugged and comes back while the connection is open, the one set last on this connection is written again if the interface has another one. A new connection, also after a restart of the editor, only reads what the interface has.

Its frames carry RF medium information the interface completes, and the bus monitor decodes raw RF frames (`busmonitor.parse_rf_frame`).

- A download to a device on an RF line first gives the RF interface the line's domain address (`usb.ensure_rf_domain_address`, set on the open connection).
- A new RF device gets it with its individual address by system broadcasts (`xknxeditor.download.rf_commissioning`, standing in for XKNX/xknx#2039), secured by serial number when the device has Data Secure keys (`secure_addresses_by_serial_number`).
- An RF interface on an RF line of another domain keeps its domain address, and its own line's coupler routes the services, sent as broadcasts.

## Couplers on the Way

The couplers on the way (`xknxeditor.download.communication_path`) are prepared for every bus operation on a device (the `management_session` hook) and for the address commissioning (`broadcast_path`), from the project's couplers (`ProjectService.route_couplers`, given to the connection in `ConnectionService.run_async`):

- TP/RF media couplers route broadcasts onto RF (PID_RF_SBC_CONTROL, system broadcasts towards a new RF device) and use KNX RF Multi towards RF Multi devices (PID 79/114, `ProjectService.rf_device_modes` from the catalog's `rf_capabilities`; an RF Multi USB interface on the device's own domain switches itself, `usb.rf_multi_switch`).
- KNXnet/IP routers route system broadcasts onto IP (PID_IP_SBC_CONTROL).
- Couplers that block traffic as Security Proxy get a Temporary Unicast White List and temporary broadcast routing (PID 83/84, reached with their own tool key and the project's access key).

The routing and the white list are set every 30 s again, as the temporary ones end after 60 s, and set back when nothing needs them. The RF mode (PID 79/114) is neither repeated nor set back: it stays as it was set last.

## New KNX IP Devices

A new KNX IP device addressed by serial number gets its routing multicast address, with the backbone key secured (`ProjectService.device_ip_domain_address`, `rf_commissioning.ip_addresses_by_serial_number`); a coupler that stops secured system broadcasts makes the addresses go in the clear, the backbone key never (`SecureSystemBroadcastBlocked`).

## Interfaces That Forget Their Individual Address

Interfaces that forget their individual address when unplugged (`VOLATILE_ADDRESS_USB_INTERFACES`, the Siemens OCI700) get the one they had set again on connect (`usb_interface_addresses` in the connection settings). This is not done for the domain address, see "KNX RF".

## Local Device Access

Local device access (setting `usb_local_device` in the connection settings, also the USB Interface… checkbox, MCP `connection_set_usb_local_device`) connects through the cEMI Transport Layer to the interface's own device: `ConnectionService.local_device` is set then, and its guards (`local_device_refused`, `take_refusal`) refuse operations on other devices, group telegrams, broadcasts and the bus monitor up front; an individual address download is written as the interface's own address (`set_local_address_writer`).

## KNXnet/IP Server

The USB Interface dialog's "KNXnet/IP Server" section runs a KNXnet/IP tunnelling server in front of the USB connection (`packages/editor-app/src/xknxeditor/app/plugins/connection/ip_server.py`, the copy `packages/editor-app/src/xknxeditor/app/plugins/connection/xknx_server/` of `xknx.io.server` (XKNX/xknx#2042) with `compat.py` for what xknx 4.1.1 lacks: the cEMI handler hooks, which `DiagnosticCEMIHandler` derives from, and fixes of KNXnet/IP and cEMI frames; settings `ip_server`, off by default; started on connect, stopped on disconnect, not with local device access; MCP `connection_ip_server` / `connection_set_ip_server`).

## Copy of `xknx.io.usb`

`packages/editor-app/src/xknxeditor/app/plugins/connection/xknx_usb/` is a copy of `xknx.io.usb` (xknx fork: XKNX/xknx#2025, #2029, #2043 for KNX RF and #2044 for the cEMI Transport Layer; its `__init__.py` names the branches and commits), identical but for the imports, the connection type, the editor-only parts and `compat.py` (what xknx 4.1.1 lacks).
