# ETSApp

With the host installed, use the **ETSApp** tab to open a device's configuration app. If the editor already has a tab for that device, start there. The manufacturer's app can help with comparisons or settings the native tab lacks.

The editor caches device apps from projects you open. **Add App File…** in the device's **ETSApp** tab, or in the command palette, adds a local `.etsapp` to the same cache. The tab appears for a device with an assigned app, a declared manufacturer plug-in or a native manufacturer tab; there is no menu in the menu bar. A matching package in the current project takes precedence. Within each source the newest declared version wins, then the most recently added package. The tab shows the assigned app and its source. The host checks the device declaration again, including any OEM restriction.

The approval dialog shows the app's name, manufacturer, version, source and SHA-256. Approval applies to those exact bytes. Each launch checks the cached bytes and unpacks them into a fresh private folder. Only the editor's approval dialog can grant permission. MCP must never grant approval or bypass the check, even for a package embedded in a project.

On the desktop the app has a separate window. In the browser UI, including Docker on amd64 and arm64, its windows appear inside the tab. Only the controlling browser can interact with them. Long press for a right click. Choose files through the editor's file folder and open links or help in the browser. Home Assistant has no host.

For files the manufacturer app writes itself, wait for the export to finish and choose **Download** in the tab. Earlier exports remain in the browser file folder. For PDF output written by the host, the editor can download the file automatically after the host closes it.

In browser mode the app runs on the server. Keep the stage on the editor's authenticated connection and never expose a separate listener for it.

The host is experimental. The editor provides no bus connection. It sends a plain project copy without secret attributes, sealed values, project attachments or the project password. The copy includes product data for the devices and binary files for the selected device only. Missing product data or ambiguous group objects can prevent launch.

**Apply and Close** saves a temporary result. The editor compares it to the original export, tries the changes on a private copy, checks the project diff and exports the device again to verify its settings. The report identifies excluded changes to other devices, shared app data and user files. Protected data, unsupported edits or dependencies on changes elsewhere block Apply.

Review the report in the tab. **Apply** writes only the selected device in one transaction and one undo step. A changed project or catalog invalidates the preview. Closing the project drops the result. **Discard** cannot reverse anything the app did outside the project.

## MCP

Use `config_app_cache_list`, `config_app_cache_add` and `config_app_cache_remove` to manage cached packages. Removing a cached entry leaves the embedded copy in its project. `config_app_list` shows assignments and approvals. `config_app_open` starts an approved package and returns a run ID.

Once `config_app_status` reports `open`, `config_app_use` reads the panel as numbered text and acts on the same panel. For example, send `["press 12", "set 13 = Hall"]`. Never send passwords or keys. The reader hides recognized private fields and refuses input there. Use `ask` for help. **Done** hands control back to MCP. **Take Over** ends MCP control of this run permanently. While MCP controls the panel the host holds back links, programs and printing and uses a private clipboard.

`leave` closes the panel for review. Read the verified report with `config_app_status` or a dry run of `config_app_apply` and pass its `receipt` to `config_app_apply` for that run. Reading the report leaves the session unchanged. `config_app_discard` cancels a run or drops its result.

## Development

The source and licences are in `packages/config-app-host/host`. Run `uv run python scripts/build_config_app_host.py osx-arm64 /tmp/config-app-dev --test-app` with the local platform identifier and a fresh output folder. This fetches the WPF source required by the port and builds a self-contained runtime with .NET 10. To include the synthetic SDK and panel round trips in pytest, set `CONFIG_APP_TEST_HOST` to the absolute path of the resulting executable. Docker uses `--shared` with the installed .NET runtime and runs `--check-render` as an unprivileged user on the target architecture. Only CI creates release assets.
