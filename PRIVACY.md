# Privacy Policy

XKNX Editor is an open-source desktop application, published by the XKNX project. This policy
explains what data it stores, what it sends over the internet, and how you can delete it. It
applies to every way the editor is distributed: the Windows installer (including WinGet), the
portable builds, the container image and the Home Assistant integration.

## Summary

- The XKNX project runs no server for the editor. It collects no data about you and receives none.
- The editor has no telemetry, analytics, advertising or crash reporting.
- Your projects, the product catalog, backups, logs and settings stay on your computer, in the
  folders described below.
- The editor contacts internet services only for the features listed below. Each request is
  anonymous: no account, user ID or device ID is sent unless you sign in to a service yourself.
  Like any internet request, it reveals your IP address to the service contacted.

## Requests over the Internet

### Automatic Requests

- **Update check:** when the editor starts, it asks GitHub (`api.github.com`) for the list of
  editor releases and compares it with its own version on your computer. Your version is not sent.
  You can turn this off in the settings ("Check for Updates on Startup").
- **KNX master data:** at startup, and when a project is exported as `.knxproj`, the editor
  downloads the public KNX master data file from the KNX Association (`update.knx.org`) if its
  local copy is missing or older than seven days. Nothing besides the request for that file is
  sent.
- **Alternative catalog index:** once you have opened the alternative catalog tab, the editor
  reloads its public index from the alternative catalog service (by default `reko.x3muha.de`, a
  service not run by the XKNX project) every hour while it runs.

### Requests You Start

- **KNX online catalog** (`onlinecatalog.knx.org`, run by the KNX Association): browsing,
  searching and downloading products. The editor sends catalog and product identifiers and the
  languages you choose. When you let it fetch missing applications for a project or for devices
  read back from the bus, it sends the product identifiers of those devices.
- **Alternative catalog:** searching and downloading products, as above. If you create an account
  or sign in, your user name, password and, for a new account, your email address are sent to that
  service. Its own privacy policy applies to the account.
- **MyKNX** (`openapi.knx.org`, `id.knx.org`, run by the KNX Association): only when you sign a
  `.knxproj` export with a project certificate. The editor sends your MyKNX user name and password
  (or uses the sign-in page of the KNX Association), the products of the project, and a
  fingerprint of the project files. The project's contents are not sent. The KNX Association's
  privacy policy applies to that service.
- **Device manuals:** when you open a device's manual, the editor looks it up with the
  manufacturer, order number and product name, on the KNX Association's device search, the
  manufacturers' own websites, and the DuckDuckGo search engine.
- **Products from a URL:** when you load an OpenKNX or other product from a URL, the editor
  downloads it from the address you give (for GitHub releases through `api.github.com`).
- **Editor updates:** when you choose to install an update (Windows installer, macOS app or
  Linux AppImage), the editor downloads the release from GitHub and checks its SHA-256 checksum
  before installing it.
- **Links:** some menu items open a page in your web browser. "Report a Bug" opens a new
  GitHub issue with the editor version, operating system and version, processor architecture,
  installation type, interface language and the versions of Python and xknx filled in. GitHub
  receives them when the page opens; you can edit or remove them before you submit the issue, and
  nothing is published until you do.
- **Export through other KNX software:** on Windows, the editor can export a project through KNX
  project software from the KNX Association installed on your computer. That software can contact
  the KNX Association itself (for example to check its licence); its own privacy policy applies.
  The editor turns its usage statistics off.

### The KNX Bus

The editor connects to KNX interfaces on your local network or over USB, and at startup it looks for
KNX/IP interfaces on your local network (you can turn this off with "Connect at Startup" in the connection settings). This
traffic stays on your local network unless you connect to an interface elsewhere yourself. The
optional KNX/IP tunnelling server for a USB interface is off by default.

## Data Stored on Your Computer

The editor stores its data in these folders:

| | Windows | macOS | Linux |
| --- | --- | --- | --- |
| Data | `%LOCALAPPDATA%\xknx-editor\xknx-editor` | `~/Library/Application Support/xknx-editor` | `~/.local/share/xknx-editor` |
| Cache | `%LOCALAPPDATA%\xknx-editor\xknx-editor\Cache` | `~/Library/Caches/xknx-editor` | `~/.cache/xknx-editor` |
| Logs | `%LOCALAPPDATA%\xknx-editor\xknx-editor\Logs` | `~/Library/Logs/xknx-editor` | `~/.local/state/xknx-editor/log` |

In the container image and inside Home Assistant, these folders are inside the container's
data volume.

- **Projects** (`.xknx` files) are saved where you choose. A project on a network share also has a
  local working copy in the data folder (`mirrors`). A project you have not saved under a name yet
  is kept in the data folder (`untitled`) until you choose a place with **File → Save As…**.
  With a project password, the KNX Secure keys and passwords in a project are encrypted
  (AES-256-GCM); the project password itself is not stored.
- **KNX Secure keyrings** (`.knxkeys`) are read into memory only. The editor does not store them
  or their passwords; it writes a keyring only when you export one.
- **Product catalog:** the products you import, the KNX master data and the catalog indexes are
  kept in the data folder; manuals and other downloaded documents in the cache folder.
- **Backups:** automatic backups are off by default, but for those made before a restore and before
  an import replaces a project file. Backups are kept in the data folder (or a folder you choose). Each records the user name and computer name it was made on. Automatic
  backups older than 90 days are deleted, keeping the newest three of each project file; backups
  you made or pinned yourself are kept until you delete them.
- **Logs:** each run writes one log file with what the editor did, including file paths and the
  addresses of KNX interfaces. Passwords and tokens are not logged. The ten newest log files are
  kept; older ones are deleted when the editor starts.
- **Group monitor:** recording the group telegrams of a project to disk is off by default.
- **Settings** are JSON files in the data folder: your preferences, recent files, KNX connections,
  your MyKNX user name and the access token of the MCP server. If you sign in to the alternative
  catalog, its user name and password are stored there too. These files are not encrypted; on macOS
  and Linux only your user account can read them.

### Deleting Your Data

- Projects and exported files: delete them where you saved them. Projects not saved under a name
  yet are in the `untitled` folder of the data folder.
- Backups: in the Backups window, or by deleting the backup folder.
- Cache: with "Clear Cache" in the settings, or by deleting the cache folder.
- Everything else: delete the folders above. The Help menu opens the data folder ("Config Folder") and the cache folder.
- When you uninstall the editor on Windows, the uninstaller asks whether to delete the data folder
  as well (the local working copies of network projects and the projects not saved under a name
  yet are kept).

## Browser UI and MCP Server

Both are off unless you start them.

- **Browser UI** (`--web`): serves the editor to a web browser, by default only on this computer
  (`127.0.0.1`). You can protect it with a password. The browser gets a session cookie, which is
  needed to stay signed in; sessions are kept in memory only. The page loads nothing from the
  internet. Files you upload are kept in the data folder (`files`) until you delete them.
- **MCP server:** lets an AI assistant or another MCP client that you connect use the editor, by
  default only on this computer (`127.0.0.1:8765`), optionally with an access token. A connected
  client can do whatever you can do in the editor: read and change the open project, the catalog
  and the settings, read and write files at the paths it gives, program devices, and start the
  internet requests described above. What the client then does with the data is up to the client
  and its provider; their privacy policies apply.

On a network address, protect both with a password or token. The editor warns you if you do not.

## Home Assistant

When the editor runs inside Home Assistant, it sends the project you link to your own Home Assistant
instance, and updates it there after each change. KNX Data Secure keys are sent to Home Assistant
only when you choose to. This stays within your Home Assistant installation.

## Third Parties

The editor sells and shares no data. Data reaches a third party only through the requests described
above: GitHub, the KNX Association, the alternative catalog service, manufacturer websites,
DuckDuckGo and the addresses you enter yourself. Each of them has its own privacy policy.

## Children

The editor is a tool for building automation professionals and is not directed at children.

## Changes

Changes to this policy are made in this file, and its history is visible in the repository.

## Contact

Questions about this policy: open an issue at <https://github.com/XKNX/xknx-editor/issues>.
