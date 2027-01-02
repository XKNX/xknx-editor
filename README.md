# XKNX Editor

XKNX Editor is a **multi-platform** desktop app (Windows, Linux, macOS) with native AI support for
KNX building-automation projects, based on KNX Standard Vol. 3. It builds on the open-source
[xknx](https://github.com/XKNX/xknx), [XKNXProject](https://github.com/XKNX/xknxproject),
[OpenKNXProducer](https://github.com/OpenKNX/OpenKNXproducer) and
[XKNXToolkit](https://github.com/XKNX/xknxtoolkit) libraries.

**What it does:**

- Import and export `.knxproj` projects, `.knxprod` and OpenKNX product files (also several at once or in a ZIP), and the older `.vd1`-`.vd5` product databases
- Program devices over a real KNX bus: System B, System 7, System 300 and BCU1, KNX Secure, more than 25 mask versions
- Recover a project straight from the bus, without a project file
- Integrated AI MCP server to organize a project, program devices and fetch device manuals
- DALI DCA support for DALI gateways (read, edit and commission over the bus), and displays that keep their setup in a blob (Busch-Jaeger Triton) with LVS `.prj` load and export
- Browser UI in Docker, with Unraid and TrueNAS templates
- Home Assistant integration: run it in the sidebar and work together with its KNX integration
- Gira X1: see the logic, data points and tiles of a Gira Project Assistant project beside the KNX project, give its data points the names of the KNX project, and let AI tools check and edit it

> [!WARNING]
> **Not affiliated with the KNX Association.** See
> [Disclaimer](#disclaimer) and [Purpose](#purpose-and-interoperability)
>
>XKNX Editor comes with no  guarantees. It is tested with real devices but still a download can leave a device unavailable until it
> is reprogrammed. Do not use it on a installation you cannot access directly and
> keep a ETS backup of any project before opening it here.
>
> Verified device coverage for downloading is good but not complete. Please report if you have issues with a device.

## Download

Prebuilt apps for **Windows, Linux, and macOS** are attached to every release — grab the latest from
the [Releases page](https://github.com/xknx/xknx-editor/releases/latest) and start it directly, or
run it on a server via its [Browser UI](#browser-ui). The Windows installer, macOS app and Linux
AppImage can update themselves in place when a new release is available.

On Windows, run `XKNX-Editor-windows-installer-x64.exe` (or `-arm64.exe` on Windows on ARM). It
installs for the current user without administrator rights, adds a Start menu entry (and one for
the [browser UI](#browser-ui)), a desktop shortcut and the `.xknx` file association (optionally also `.knxproj`, opened as an import), and
can be removed in Apps & Features. In a virtual
machine without a graphics driver, select "Software rendering" in the installer. The
`XKNX-Editor-windows-portable-*.zip` archives run without installation.

The macOS app needs a Mac with Apple Silicon and macOS 14 or later. It is not signed by Apple yet,
so the first launch is blocked:

<img src="docs/images/macwarning.png" alt="macOS Gatekeeper warning" width="200">

To allow it, open it once, then go to **System Settings → Privacy & Security**, scroll down, and
click **Open Anyway** (confirm on the next launch). Alternatively, remove the quarantine flag in a
terminal:

```bash
xattr -dr com.apple.quarantine "/Applications/XKNX-Editor.app"
```

To find KNX gateways, XKNX Editor needs access to the local network, which you can also allow later
in **System Settings → Privacy & Security → Local Network**.

On Linux, make the AppImage executable first (a double-click without this may open it in a
disk-image tool instead of launching):

```bash
chmod +x XKNX-Editor-x86_64.AppImage && ./XKNX-Editor-x86_64.AppImage
```

The Linux desktop app needs `which` and a file-dialog program (`zenity`, `kdialog`,
`matedialog` or `qarma`). On Debian 13, install them with
`sudo apt install zenity gnu-which`, then restart the editor. If they are missing, a
window shows what to install. The browser UI needs neither program.

On Linux, a KNX USB interface is used through its `/dev/hidraw*` device, which only root may open
by default. A udev rule gives the logged-in user access to it; `lsusb` shows its vendor and product
id (here those of a SpaceLogic interface):

```bash
echo 'KERNEL=="hidraw*", ATTRS{idVendor}=="16de", ATTRS{idProduct}=="008e", TAG+="uaccess"' \
  | sudo tee /etc/udev/rules.d/70-knx-usb.rules
sudo udevadm control --reload && sudo udevadm trigger
```

On Windows and macOS KNX USB interfaces need no driver or setting.

Started while XKNX Editor already runs (as a window or as the browser UI), it asks whether to
switch to the running one, which then opens a project given at the start, or to start another, e.g.
for a second project or another bus connection. `--new-instance` starts another without asking.
Opening a project another XKNX Editor has open asks first as well.

## Command Line

```
XKNX-Editor [options] [project file]
```

The project file given opens at the start: an `.xknx` project, or a `.knxproj` to import. Opening a
project from the file manager passes it the same way. For a password-protected `.xknx` project,
`--password-file` (or the environment variable `XKNX_PROJECT_PASSWORD`) gives the password, so the
editor is ready to use right after the start, e.g. in an autostart:

```bash
XKNX-Editor.exe --password-file=C:\Users\Me\xknx-password.txt C:\Projekte\Haus.xknx
```

| Option | Meaning |
|---|---|
| `--password-file=FILE` | The password of the project file given, from the first line of `FILE` (or `XKNX_PROJECT_PASSWORD`); a wrong one is asked for as usual |
| `--new-instance` | Start another editor without offering to switch to one that runs already |
| `--no-bus-writes` | Read from the bus only: Settings > Connection > Block Bus Writes stays on until the editor ends (downloads, address changes, restarts and group writes are refused, also for MCP clients) |
| `--no-connect` | Connect to no KNX interface at start, whatever Settings > Connection > Connect at Startup says |
| `--log-frames` | Log every frame sent to and received from the KNX interface, raw (for error reports). KNX Secure keys, access keys and authentication codes are shown as zeros; the rest stays readable, such as group values, addresses and device settings |
| `--interface=NAME` | Use an installed user interface for this start only, overriding Settings > General (default `classic`) |
| `--profile` | Print where the time went when the editor ends (for developers) |
| `-h`, `--help` | List all options and end |

The password is read from a file or the environment, never given on the command line itself, where
other programs could read it in the list of running processes. Keep the file readable for your user
only.

The options of the browser UI and those for a program that starts the editor are under
[Browser UI](#browser-ui).

## Reporting problems

Report a problem via **Help → Report a Bug**, which opens the
[issues page](https://github.com/xknx/xknx-editor/issues), and attach the log of the run in which
it happened. **Settings → Folders → Log Folder** opens the folder: every run writes its own
`xknx-editor_<date>_<time>_<process>.log`, and the last 10 runs are kept. The folder is
`%LOCALAPPDATA%\xknx-editor\xknx-editor\Logs` on Windows, `~/Library/Logs/xknx-editor` on macOS
and `~/.local/state/xknx-editor/log` on Linux.

## Features

**Project editor** — a tree for the installation (topology, group addresses, buildings and rooms), a
detail table, and a properties panel. Communication objects are linked to group addresses with live
compatibility checks, and every change has full undo/redo. The context menu of a linked group
address chooses the one an object sends on. Several selected group addresses are moved, copied,
deleted or given a data type together, and linked by dragging them from the tree onto a row of the
Group Objects tab; their menu programs the devices linked with them. The list below the tree shows, links, unlinks and opens the objects of a group address,
and a switch leaves only the group addresses without a link. The trees remember for each project
which branches are open. In the Group Objects tab, an arrow shows whether an object receives, sends
or does both; flags, priority and links of all checked objects are changed together, the menu of an
object lists the parameters that control it, and the searchable
Modules dropdown shows the product's channel and group-object folder hierarchy and can show
several groups together. Selecting a parent includes its subgroups. Select All modules to clear
the filter, or Without module for ungrouped objects. The search field above the table looks through
all its text columns, and the choice beside it shows only the objects with or without a link. Bulk
actions use only the selected, shown objects.
A coupler's context menu shows and exports (CSV) the group-address filter table it routes.
Group addresses used through a tunnel of an IP interface, for example by Home Assistant, are assigned
to it in the Device panel, so that the couplers let them through. Inside Home Assistant the editor
suggests those that are missing. In the Buildings view, "Suggest Functions…" suggests functions for
the lights and blinds the project controls, with their room, and a room's "Function from Group
Objects…" makes a switchable or dimmable light, a socket or a blind, its group addresses and links
from the group objects you choose.
**Extended Copy** (Tools) copies devices, building parts, trades, areas, lines, segments, groups or
group addresses many times with what is in them, linking the same group addresses, none, or new ones
per copy (central ones stay shared), numbered and renamed as you choose, also with a name for each
copy (Kitchen, Bath, Hall), with a preview.

![Project editor](docs/images/editor.png)

The same in the light theme:

![Project editor in the light theme](docs/images/editor-light.png)

**Import and export both work.** Open an existing project file and edit it, or export one that opens
in ETS. Exports bundle the required product data so the project is self-contained, are signed so ETS
accepts them. Based on [XKNXProject](https://github.com/XKNX/xknxproject) and [OpenKNXproducer](https://github.com/OpenKNX/OpenKNXproducer)

**A project file carries its product data.** An `.xknx` project stores the product data of each of its
devices, also of those added from the catalog. Opened on another computer, or in the editor inside
Home Assistant, the project imports the products that catalog lacks, so every device stays editable.
**Compact Project** removes the product data no device uses any more.

The **Open Project** dialog accepts three formats and routes each automatically: an XKNX project
(`.xknx`), an ETS project archive (`.knxproj`, imported into a new project), and an ETS group-address
export (`.xml`, `ga-export/01`). A group-address export carries only the group-address tree (main and
middle group folders with their addresses and datapoint types, no devices); it is imported into a new
project whose group-address tree mirrors the export.

<img src="docs/images/import-export.png" alt="Import and export" width="700">

**Product catalog** — import product files into a searchable catalog of manufacturers, hardware, and
applications, independent of any project, and add entries to the project as new devices, several of one
kind at once if needed. The products of imported projects are in it too. You can also browse the
online catalog, cached locally for offline use.

The **Alternative** tab searches [KNX Product Search Database](https://reko.x3muha.de)
with full product metadata and imports `.knxprod` files into the local catalog. The index is
cached for offline search and checked hourly for updates. Login and registration are available
directly in the editor.

<img src="docs/images/catalog.png" alt="Product catalog" width="598">

**Programming real devices** — commission a device end-to-end over a live connection (a KNX USB
interface, also a KNX RF one with its domain address set from a line, or the device a USB interface is
part of through its own USB port, or tunneling or routing with gateway discovery), including setting a new device's address (and a new KNX RF device's domain
address, also behind a TP/RF media coupler, with KNX RF Multi and with KNX Data Secure, and a new
KNX IP device's routing multicast address and backbone key), also through couplers that block
traffic as Security Proxy, which it opens for that time. A read-only **preflight**
and **Test Programming** read the device back and show the exact changes, by setting, link and byte, before anything is
written. **Programming Mode** lights the programming LED of the selected device, which shows which one it is in the distribution board. Longer timeouts in Settings > Connection let it work over slow connections such as a remote tunnel or a VPN. Configured Connections keep interfaces entered by their address, also in other networks, to connect through and to set as a project's Bus Connection; with Use the Project's Bus Connection, each project connects through the Bus Connection of its backbone line. Vendor-independent by design. On its first start, the editor asks before it connects to the bus. The USB Interface dialog can also run a KNXnet/IP server so other tools use the USB interface as a KNXnet/IP interface (USB to IP bridge, off unless turned on).

<img src="docs/images/programming.png" alt="Programming and preflight" width="384">

**DALI** — for DALI gateways (MDT, Eelectron, and the shared MDT/Theben/IPAS platform), read and edit the
gateway's DALI configuration — control gear, groups, scenes, time control and effects — in a table
view, and, over the bus, scan, address and commission the connected control gear from a **DALI
(Bus)** tab, including, for some gateways, automatic ECG replacement with updated project inventory. The tab also assigns the lamps found to the ECGs planned in the project. The scenes and the time control of some MDT, Eelectron and Schneider gateways are planned without the bus, with a color picker, also when the project has no DALI data yet. **Read Time Control** reads the gateway's templates and compares them with the project, **Program Time Control…** sends the saved ones. **Program Saved Scenes…** sends the scenes saved in the project. The Schneider SpaceLogic DALI Gateway Basic MTN6725-0004 is supported with application version 4.0 (of the writing, only the time control was tried on a real device). Other versions can only be read. Some Theben, Schneider, IPAS, Ekinex, Johnson Controls, Eelectron and Intesis gateways can only be read and recovered (not yet tested on a real device). IPAS e64 Pro, Theben P64 V2 and the MDT DALI Control Pro64 (SCN-DA641P.04S, application version 2.1, not yet tested on a real device) also support offline input assignments, bulk
descriptions, individual scene/effect/template XML exchange and read-only diagnostic reports.
Siemens N141/03 and N141/21 support DCA recovery and parameter downloads; supported N141/14 and N141/32 applications provide cached inventory, discovery, identification, physical address changes, live ECG status, brightness tests, and line 1 channel assignments for ECGs and DALI-2 sensors (untested on a real device; line 2 stays read-only until its channel numbering is confirmed from a project). Versions 02/03/30 also support color-temperature and RGBW tests.
Gira / Insta DALI gateways (C030/C031 v2.1/v2.2) and their siblings Jung 30064 and 30128 1S DA2 R, Hager TYFS671D and TYFS672D, Steinel DALI64 and DALI128 KNX-S, Feller 36163-01-A.REG and 36163-02-A.REG (all v2.1/v2.2), Elsner KNX DALI L1 (70584) and L2 (70583, v1.0/v1.1), and the ones of Insta, Stiliger, Blumotix and Casambi add a **DALI (Gira)** tab and MCP tools for live bus scan and sync, test/identify (brightness, color temperature, RGBW, scenes), offline `IBN.*` editing, and commissioning. The siblings are not yet tested on a real device.
Gira 1060 00 (C00C-13, C00C-14), 2180 00 DALI Gateway Plus (C00D-11 to C00D-1A), 2108 00 Tunable White Plus (C020-11 to C020-1A) and their siblings of Jung, Berker, Hager, Feller, Eelectron and Johnson Controls (not yet tested on a real device) add parameter pages, group/ECG and scene editing (plus effects on the Plus models), manufacturer XML exchange, printable reports, bus test sessions and recovery of stored configuration, with unavailable values reported as losses.
ABB and Busch-Jaeger DALI gateways (DG/S, DGN/S, DLR) are in the **ABB i-bus** tab (below).
Supported Gira, Jung, Hager, Steinel, Feller, Elsner, Insta, Stiliger, Blumotix and Casambi DALI applications exchange their complete offline parameters as `.dgwd` files.
Still maturing — verify against your own installation.

**ABB i-bus Tool devices**: for the ABB and Busch-Jaeger devices of ABB's i-bus Tool, the **ABB i-bus** tab and MCP read their state from the bus and run the tool's functions: DALI gateways and light controllers (DG/S, DGN/S, DLR, LR/S), switch, shutter and blind actuators (SA/S, SAH/S, JRA/S), dimmers (UD/S), analog inputs and outputs (AE/S, AA/A, AA/S), the weather station and time switch (WS/S, WZ/S), fan coil, heating and valve controllers (FCA/S, FCC/S, HCC/S, VC/S, BCI/S), energy meters (SE/S, EM/S), power supplies (SV/S), line couplers (LK/S) and gateways (EG/A, SUG/U). No i-bus Tool installation is needed; SA/S, SAH/S and the newer JRA/S x.x.x.2 read their device descriptions once from the i-bus Tool's installer (`.msi`) or DLLs. Not yet tested on real devices.

**Manufacturer apps** (`.etsapp`, experimental) open in the
[**ETSApp**](docs/features/config-app-host.md) tab in the browser UI and in a separate window on the
desktop. Review the changes to the device before applying them. Windows x64, Linux x64, macOS (Apple
Silicon) and both Docker images include the host. Windows ARM64 support depends on the release. Home
Assistant does not include it. The host is based on [six-seven](https://github.com/shabunin/six-seven)
(MIT) and needs no separate .NET installation.

**Displays without parameters** — some devices, such as the Busch-Jaeger Triton, keep their
configuration in a blob instead of classic parameters. Configure them in the **Plugin Config**
tab, choose the display type, and load or export the display's LVS project (`.prj`). The settings are
saved in the project only and a download does not send them: use **Export LVS Project (.prj)…** and the
manufacturer's program.

**PowerTool**: configure supported Busch-Jaeger devices in **Plugin Config**, with
import/export, undo/redo, preflight and full application programming through GUI and MCP.
No PowerTool installation is needed; edits update the stored PowerTool configuration, and
**Recover from the bus** reads it back from the device.
6108/01 and /02 programming has been tested on devices; other hardware behavior remains
unverified. Initial Powerline domain commissioning is not supported.

**Siemens plug-ins** are supported in **Plugin Config**; **Recover from the bus** reads a Generic Plug-in configuration back from the device.

**MDT DCAs**: edit Glass Touch Smart layouts (6" and 4"; 4" not yet tested on a real device) and Smart device symbols, or import/export VisuControl Plus configurations, through **Plugin Config** and MCP; recover stored DCA data from devices that allow it to be read. Read installed MDT firmware versions and compare compatible releases from the firmware catalog.

**Busch-Jaeger and ABB touch panels** (SmartTouch 7 and 10, IP-Touch 7 and 10, RoomTouch, FTS-Display): configure their pages, rooms, floors, controls, fault and alarm messages, logic functions, scene actuators, time programs, room temperature controllers and the RoomTouch's mounting position in **Plugin Config** and MCP, with copy and paste, favourite controls, the floors and rooms of the project's buildings, import and export of the tool's project files (`.stpl`) and the PID file for the panel's SD card; the navigation data of the Busch-Jaeger configuration tool is kept in step, so the tool shows the same structure. **Recover from the bus** reads a panel back from the device.

**Busch-Jaeger/ABB SMARTtouch (RCP)** (6136/6936, applications 1.0, 2.2 and 3.0): **Plugin Config** and MCP use your RCP tool files to create, edit, exchange and compile configurations, recover readable settings and preview downloads; full programming supports the qualified TP profiles with Busch-Jaeger or ABB product data.

**Gira SmartSensor** (3.00): configure its display, buttons, room temperature control, scenes, links and logic in **Plugin Config** and MCP, import and export the plug-in's configuration files (`.rbg`), compile and program it as the plug-in does (no firmware update), and read its configuration back with **Recover** or from a device image (`.x19`). It needs the plug-in's character set once, imported as product data from a project or `.rbg` export with a configured SmartSensor or from the plug-in's folder. Not yet tested on real devices.

**Carel Modbus-KNX gateway** (PCOS00KXN0): the **Carel** tab and MCP import the controller's variable file (`.2cf`, with its `.2ct` translations) and configure the general settings, the datapoints with their group objects and the string tables as Carel's configuration tool does; the normal download programs it, and Recover reads it back (without its texts). Not yet tested on a real device.

**Griesser actuators** (MSX-2, MSX-2F, MSX-6 and MGX-9): the **Griesser** tab and MCP choose each channel's facade product and motor from Griesser's library, which sets their settings as the manufacturer's plug-in does, and copy them to the other channels. Not yet tested on a real device.

**Griesser JAX actuators**: the **Griesser JAX** tab and MCP show the configuration made with Griesser's JAX app (channels with their functions, inputs, outputs and group objects) and whether the parameters still hold it; the normal download programs it, changes need the app. Not yet tested on a real device.

**B.E.G. DALI KNX gateways** (93302, 93338): the **B.E.G. DALI** tab and MCP show and change the configuration of B.E.G.'s DALI app (the DALI devices with their parameters, groups, scenes, device numbers and locations) and warn when the application's “Device” parameters do not match its device numbers; only the app programs it into the gateway. Not yet tested on a real device.

**Cockpit and health checks** — a site-wide device table with room and live status, where several
devices can be selected at once, plus a panel that flags issues (missing or duplicate addresses,
applications missing from the catalog, unlinked objects, group addresses without a type or sender,
lines whose power supplies give too little bus current), grouped by check with counts; hide checks
per project, export the list as CSV, and click a finding to jump to the device or line.

Devices with pending downloads have a download marker in the topology and building trees.
Hover or click it to see the missing parts. Health and the cockpit's needs-attention filter
show the same pending state, including flags imported with a project. MCP clients can use
`project_list_devices(download_pending_only=true)` or `project_health(category="download-pending")`.

The sender check counts active group objects with communication and transmit enabled on their
sending group address. Multiple transmitters are a hint to check the assignment, as shared
controls may be intentional. Read responders and known external senders also qualify as value
sources: Home Assistant, writes from outside the project seen in the Group Monitor, and group
addresses or groups marked "Written by Another Program". Missing product data does not produce a
false missing-source finding.

![Cockpit and health checks](docs/images/cockpit.png)

**Bus monitors and logs** — record and inspect bus traffic in the Group Monitor, Bus Monitor and Bus
Activity alongside a filterable application log; a right click on a telegram leads to its group
address or device in the project, shows only that one, or hides it;
with a project open, values are shown with the group address' name and decoded type, KNX Data Secure
telegrams are decrypted, and a value written to or read from a secured group address is sent by a
securely commissioned device that sends on it.

![Group Monitor](docs/images/monitor.png)

**Backups** — a backup of a project is one ZIP file with the complete project, made on request,
when the project is closed or at an interval, into a folder of your choice (a network drive or a
cloud folder keeps them off the computer). Compare a backup with the project in Project Diff,
where a filter finds a difference and a click opens it, or restore it; the state before a
restore, also of an older step in the history, and before an import, a new project or Save As
replaces a project file is kept as a backup too.

**Bus Diagram** — the installation drawn by its topology or by its buildings, and as links: which
devices send on each group address and which receive from it, for the whole project, a room, a
main group or one channel of a device. Click a device, channel or group address to follow it; the
arrow of a device lists its group objects under their channels.

<img src="docs/images/links.png" alt="Bus Diagram links" width="696">

**Recover from the bus** — reconstruct an installation without a project file by scanning an address
range and reading each device back read-only, then adding it to the project (an IP device under the name it holds).
With a project open, the scan also names its devices that did not answer, and shows which of the
devices found are in the project and run the same application.
Missing applications are also searched for in the alternative catalog. Uncertain values are
marked, and a read-only verify diffs the result against the device. Settings
a device keeps no copy of are searched for; a device whose result still differs from what was read
is marked incomplete and can be searched again with more effort, without the bus. A new scan
replaces the results of the last one (export a snapshot to keep them). Still maturing —
review a recovered project before relying on it.

<img src="docs/images/recover.png" alt="Recover from the bus" width="696">

**MCP server (LLM control)** — an embedded [Model Context Protocol](https://modelcontextprotocol.io)
server lets an LLM drive the editor in the same live session as the GUI (shared project, catalog, and
connection). Start it from **Tools → MCP Server**, or with the editor through `--mcp` (see
[Started by another program](#started-by-another-program)). **Settings → AI/MCP** shows how to add it
to ChatGPT with Codex, Grok Build (Cursor), VS Code and Claude Code, and example questions to try
it out. With **Read Only**, AI tools can look at everything but change nothing. For AI
models with a small context, **Tool Discovery: Search** lists only a search for its tools; **Tool catalog** adds a compact
inventory of every available tool. The `home_assistant_*` tools appear only inside Home Assistant,
except for `home_assistant_project_model`, which works everywhere. The `gira_*` tools read and edit the logic, data points and tiles of a Gira X1. Clients with `subscriptions/listen` can subscribe to
`xknx://editor/operations` for queue and progress updates and `xknx://editor/project`
for edits, undo, redo and project switches. The server can edit the
project and program hardware, so only expose it to clients you trust.

<img src="docs/images/mcp.png" alt="MCP server" width="560">

**Works with Home Assistant's KNX integration** — inside Home Assistant the open project becomes
the KNX project of its KNX integration. The editor sends the project over, turns the buildings into
Home Assistant's floors and areas and the building functions into entities (climate entities from
heating functions), hands over the time server and the project's keys, and takes Home Assistant's
floors, areas and group addresses back into the project. A group address shows what Home Assistant
does with it (an entity, an expose, the time server), and Home Assistant's telegrams appear in the
Group Monitor. A **Home Assistant** menu of its own collects it.

## Browser UI

The editor can also run without a window and be used in a web browser — on the same computer, or
on a server (mini PC, NAS, container) you reach from the house network. It is the same editor with
the same dialogs; the browser draws it itself (no video stream, so it stays sharp at any scaling).
Works in current Chrome, Edge, Opera, Firefox and Safari (WebGL 2). On a small server such as a
Raspberry Pi, **Settings → General → Memory Use** chooses how much stays loaded for quick switching
between devices (Automatic sizes it from the free memory).

Start the app with `--web` and open the address it prints:

| | Command |
|---|---|
| Windows | `XKNX-Editor.exe --web`, or the Start menu entry **XKNX Editor (Browser)** |
| macOS | `/Applications/XKNX-Editor.app/Contents/MacOS/XKNX-Editor --web` |
| Linux | `./XKNX-Editor-x86_64.AppImage --web` |
| From source | `uv run python -m editor_gui.main --web` |

By default it serves `http://localhost:8080/` on this computer only, opens the browser there (no
sign-in) and shows a tray icon with **Open in Browser** / **Stop XKNX Editor**. **Stop XKNX
Editor** or Ctrl+C ends it (the browser itself has no **File → Exit**). A project file can be given as usual (see [Command Line](#command-line)), e.g. `XKNX-Editor.exe --web Haus.xknx`.

To reach it from other devices, give an address and a password (or `--web-trust-proxy` behind a
proxy that signs users in itself; for HTTPS pass a certificate or terminate TLS in the proxy):

```bash
XKNX_WEB_PASSWORD='choose a password' ./XKNX-Editor-x86_64.AppImage --web=0.0.0.0:8080
```

With `--web-trust-proxy`, also name the proxy with `--web-proxy-ip`, or anyone who reaches the port
directly gets in without signing in.

| Option | Meaning |
|---|---|
| `--web[=[host:]port]` | Serve the browser UI (default `127.0.0.1:8080`; a port given must be free) |
| `--web-password-file=FILE` | Sign-in password from the first line of `FILE` (or `XKNX_WEB_PASSWORD`) |
| `--web-trust-proxy` | A proxy in front signs users in; no password |
| `--web-proxy-ip=IP[,IP...]` | Answer only connections from these addresses (the proxy in front). With a password, the proxy has to set or extend `X-Forwarded-For` itself, so that ten wrong passwords lock out one browser and not everyone behind the proxy (a hundred within 5 minutes do) |
| `--web-files=DIR` | Folder for uploaded, saved and exported files (default: `files` in the app's data folder) |
| `--web-idle=MINUTES` | Control passes to another browser after this much inactivity (default 10) |
| `--web-cert=FILE`, `--web-key=FILE` | Serve HTTPS with this certificate and key |
| `--web-no-browser` | Do not open the browser at start (an autostart, a service) |
| `--web-no-tray` | No tray icon |

Whoever may use the browser UI has the rights of the user the editor runs as, also for files outside
the `--web-files` folder.

`--help` lists all options.

### Started by Another Program

A program that starts the editor, like the Home Assistant integration, can set up its MCP server
and tell it that it runs inside Home Assistant:

| Option | Meaning |
|---|---|
| `--mcp=[host:]port` | Start the MCP server with the editor on this address (a port alone: `127.0.0.1`), with the bearer token from `XKNX_MCP_AUTH_TOKEN`; the editor then shows its status and address, not its settings |
| `--mcp-url=URL` | The address MCP clients use, shown in the editor (when a proxy is in front) |
| `--home-assistant` | Runs inside Home Assistant, started by its integration: Home Assistant updates the editor, so a new version is announced with its release notes and a hint to update the integration, not installed or downloaded |
| `--language=CODE` | The language of the program that starts the editor (e.g. `de`, `pt-BR`; the integration passes Home Assistant's): the editor's language, and with it the preferred product language, until one is chosen in the settings, in place of the system's; English if the editor lacks it |

Tablets and phones get a narrow layout (menus that do not fit in **☰**, parameter pages above the fields, button
rows wrap, wide tables scroll sideways); a tap clicks, hold+lift opens the context menu, hold+drag
drags. Each browser keeps its own zoom (two fingers, Ctrl+Plus/Minus/0, Ctrl+wheel, or
**View → Zoom**). One browser controls the editor at a time and keeps control across a reload;
another watches and can take over with **Take Control** (or automatically after the idle timeout).

Files go through the browser: **Open** uploads a file from your computer (or drop it on the page)
or picks one already on the server; **Save** and **Export** write into the server's file folder and
download the result to your computer when **Download to this computer** is ticked. A click on a
folder in the list goes into it. The buttons in a file's row download it or delete it (**x**) from the
server.

### Container and Unraid

On a server, the browser UI runs without installing anything else:

| | |
|---|---|
| Docker, Compose, … | the image [`ghcr.io/xknx/xknx-editor-web`](https://github.com/XKNX/xknx-editor/pkgs/container/xknx-editor-web), built for every release (amd64, arm64); see [docker/README.md](docker/README.md) |
| Unraid | the template in [unraid](unraid), for Community Applications |

### Home Assistant

The [XKNX Editor integration](https://github.com/XKNX/xknx-editor-ha-integration) runs the editor
on your Home Assistant server and shows it in the sidebar, signed in with Home Assistant. It works
with Home Assistant OS and Home Assistant Container.

1. Open **Settings** > **Marketplace** in Home Assistant, search for **XKNX Editor** and install
   it. With Home Assistant 2026.10, which has no Marketplace yet, install it from
   [HACS](https://hacs.xyz) instead.
2. Restart Home Assistant.
3. Add it under **Settings** > **Devices & services** > **Add integration** > **XKNX Editor**.

On its first start it installs the editor, which takes a few minutes; the panel shows the progress.
See the [integration's README](https://github.com/XKNX/xknx-editor-ha-integration#readme) for the
MCP server and the options.

Once it runs, the editor works together with Home Assistant's KNX integration: the open project
becomes Home Assistant's KNX project, buildings become its floors and areas, functions become
entities, and a **Home Assistant** menu drives it (see **Works with Home Assistant's KNX
integration** under [Features](#features)).

## Running from source

Only running from source is supported for now (developer-focused software).

```bash
uv sync
uv run python -m editor_gui.main
```

The app (distribution `xknxeditor-gui`, import package `editor_gui`) is a workspace member the root
project depends on, so a plain `uv sync` installs it and its `imgui-bundle` dependency.

## Packages

Standalone, typed Python libraries (the `xknxeditor` namespace), usable independently of the GUI:

| Package | Import | Description |
|---------|--------|-------------|
| `xknxeditor-namespaces` | `xknxeditor.namespaces` | XML schema bindings and version detection (foundation) |
| `xknxeditor-prod` | `xknxeditor.prod` | Reads and validates `.knxprod` product archives |
| `xknxeditor-catalog` | `xknxeditor.catalog` | Product catalog built from imported `.knxprod` archives |
| `xknxeditor-proj` | `xknxeditor.proj` | Project state management (incl. `.knxproj` import/export and offline signing) |
| `xknxeditor-datasecure` | `xknxeditor.datasecure` | Parses and serializes keyring XML (IP Secure keys) |
| `xknxeditor-download` | `xknxeditor.download` | Programs applications and individual addresses into real devices |
| `xknxeditor-recover` | `xknxeditor.recover` | Reconstructs a project by reading devices back from the bus |

## Development

```bash
uv sync                        # Install dependencies
uv run pytest -n auto          # Run all tests (or: uv run pytest packages/namespaces)
uv run ruff check              # Lint
uv run pyright                 # Type check
```

See `AGENTS.md` for architecture notes and conventions; it names the files with the rules for the GUI, the services and the MCP server.

To test unreleased `xknx` changes, clone it as a sibling and add a `[tool.uv.sources]` override in
`apps/editor-gui/pyproject.toml` (`xknx = { path = "../../../xknx", editable = true }`), then
`uv lock`; revert both files before committing.

## Requirements

- Python >= 3.13
- [uv](https://docs.astral.sh/uv/)

## Purpose and interoperability

XKNX Editor is an independent, open-source tool that aims to improve interoperability within the KNX
ecosystem: reading, editing and exchanging KNX project data (`.knxproj`) and programming KNX devices
over the bus, without being tied to a single vendor's toolchain.

The project is guided by the principle — reflected in EU law — that interoperability between
independently created software should be possible (Directive 2009/24/EC on the legal protection of
computer programs, Article 6), and that a strong market position should not be used to foreclose
competition (Article 102 TFEU). XKNX Editor seeks to broaden choice and interoperability in KNX
tooling in that spirit.

This is a statement of the project's aims and not a legal determination about any third party.

## Disclaimer

An independent, open-source project built on the [xknx](https://github.com/XKNX/xknx) library. **Not
affiliated with, endorsed by, or connected to** the KNX Association or its ETS software. "KNX" and
"ETS" are trademarks of the KNX Association, used here only to state this non-affiliation and to
describe interoperability with the published standard and file formats.

## Privacy

The editor has no telemetry and keeps your data on your computer; see [PRIVACY.md](PRIVACY.md) for
what it stores and which services it contacts.

## License

XKNX Editor is licensed under the **GNU General Public License v2.0 only** (`GPL-2.0-only`) — see
[LICENSE](LICENSE). Copyright (C) 2026 xknx

Based on [xknxtoolkit](https://github.com/XKNX/xknxtoolkit) by kewde.

The copyleft is inherited from [xknxproject](https://github.com/XKNX/xknxproject) (`GPL-2.0-only`),
used for `.knxproj` import: as a combined, distributed work XKNX Editor is therefore `GPL-2.0-only`.
Other bundled libraries are permissive (e.g. [xknx](https://github.com/XKNX/xknx), MIT).
