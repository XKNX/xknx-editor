# Connection

**Connection** (`connection/`):

- **Startup** (`autostart()`): on the first start nothing is searched or connected before the user has answered whether to; later Connect at Startup decides, and `--no-connect` always prevents it. It takes the interface used last, else the gateway clicked last, else the first one found. When the last one was a USB interface, no gateway takes its place.
- **Settings**: `packages/editor-app/src/xknxeditor/app/plugins/connection/settings_store.py` reads and writes them, without applying them to the open connection.
- **Another connection in use**: while the project's Bus Connection or a connection opened for an operation replaces the one set in Settings, the settings show and save the user's own choice. It is used afterwards; the open connection is not touched. A connection the user chose after opening the project stays open when the project is closed.
- **Missing keys**: a loaded keyring without the key of a device is told for the device an operation is for, never for the couplers on the way.

## Timeouts

**Timeouts** (Settings > Connection: L_Data.con confirmation, T_Ack, response; `xknxeditor.download.timeouts` sets xknx's module waits, so they apply program-wide).

## Protected Group Addresses

**Protected Group Addresses** (Settings > Connection, `write_guard.set_protected`): addresses or main/middle groups (`7/`, `7/0/`), parsed with `GroupAddress` and compared by raw value, so every spelling is caught.

Nothing is sent to them, reads included, checked in the CEMI handler, the interfaces' `send_cemi`, `ConnectionService._send_through_device` (a device sends a secured one), the Monitor (also through Home Assistant's connection, before a replay, Read/Write disabled with the reason) and the MCP monitor tools.

MCP may add to the list, never remove.

An interface once connected with **KNX IP Secure** (`packages/editor-app/src/xknxeditor/app/plugins/connection/secured.py`, saved by address and port, routing by multicast group and a digest of the backbone key) is not connected without it until the user chooses Connect Without KNX IP Secure in the Gateway menu (MCP only shows the state), except after its own download when the project no longer secures it; the start takes no other interface in its place.

## KNX Data Secure

**KNX Data Secure** of the connection (`ConnectionService.data_secure`, `group_security.ConnectionDataSecure`): the keys of every project group address that has one, else the keyring's.

- Plain telegrams are always taken, secured ones decrypted (also from senders not known yet).
- A read or write on a group address secured in every domain it takes part in, or on one secured in some domains only when secured in the domain of the connection's own line (through an RF interface: of the RF segment with its domain address), is sent by a device commissioned securely that sends on it (`ProjectService.secure_group_sender`, Group Object Diagnostics `xknxeditor.download.group_object_diagnostics`; refused when none can, `secure_sender_refusal`).
- With only a keyring the connection secures it itself.
- MCP `project_get_group_address_security` explains a group address's security per domain.
