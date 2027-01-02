# editor-app

The rules for the editor's services, which have no user interface. The design behind them (templates and instances, data flow) is in `apps/editor-gui/docs/architecture.md`.

## Conventions

- `ProjectService` is split into topic mixins in `packages/editor-app/src/xknxeditor/app/plugins/project/service_mixins/`. Add new members to the matching module or create a new one. Declare the service members each mixin uses from the others in `Declared` (`service_mixins/_declared.py`) under `TYPE_CHECKING`.
- Import from the modules of `packages/editor-app/src/xknxeditor/app/plugins/connection`, not the package: it imports nothing, as `cemi_diagnostics` builds on `xknx_server.compat`.
- `packages/editor-app/src/xknxeditor/app/plugins/connection/xknx_usb/` is a copy of `xknx.io.usb` (see `docs/features/usb.md` in the main folder): change it in the xknx fork first, then in the copy. Drop the copy for `xknx.io.usb` once an xknx release has it.
- Start a worker thread the user would miss when the app exits (an import, an export, a backup) with `xknxeditor.app.running_tasks.start` (or `running` around the work, `run_background` does it): exiting asks about it first and then cancels it or waits for it.
- Catalog stores immutable templates; project stores device instances with overrides
- Visibility (visible_com_objects, visible_parameters) computed at runtime, never baked into templates
- Use one mapping and native provider per plugin family; keep profile and codec decisions in the provider. The exception is the Busch-Jaeger SmartTouch: its configuration is the application's parameters and its group objects come from the product's module objects, so it uses `ProjectService.smarttouch_*` operations instead of a provider.
- Select saved plugin configurations automatically; reading them must not change original blobs or group links.
- Copies of a device get its plug-in data (`packages/editor-app/src/xknxeditor/app/plugins/project/service_mixins/plugin_copy.py`). Data that holds what is one device's own (its address or id, devices found on its bus, group addresses) needs a rule there or in the provider's `data_for`; what a copy does not get is told through `on_lost`.
- Validate native images before bus access, with no placeholder fallback. Keep preflight read-only and full programming enabled for valid, implemented profiles.

## Calling the services

For whoever calls them without being a window of the GUI, such as another user interface:

- Never call the project and catalog services from two threads at once: their database sessions are not thread-safe. Hand the work to one thread, as with `MainThreadExecutor` (`xknxeditor.app.concurrency`).
- Read and edit inside `with project.reading() as held`. When `held` is false, an import or a longer edit has the project: reads return empty placeholders, so show it as busy, not as empty, and do not edit.
- `project.read_only_notice` tells why no edit can be saved (a write-protected file). Ask it before you offer an edit.
- Set `raise_on_refusal` (`xknxeditor.app.concurrency`) around an edit and reset it afterwards. An edit refused because its device is being programmed then raises a `ValueError` to show, where it otherwise only tells the user and returns.
- Put an edit of several service calls into one `project.one_undo_step(label, atomic=True)`: one undo step, and nothing stays when a call fails.
- An edit checks by itself whether another program has changed the project, and raises a `ProjectWriteError`. Call `project.require_unchanged()` only before you write to a device without the program queue (`operations_service.py`), which does it itself.

## Integrations

Give each integration a package under `packages/` like `packages/home-assistant` with the service, locales and MCP tools. Only the GUI depends on it. Use the same name for its Python module and GUI plugin under `editor_gui/plugins/`. Include the package in `test_import_layers.py`, `test_translations.py` and `test_text_properties.py` and match its `messages.py` to the plugin’s `strings.py`. List its service, window and MCP registration function together in `INTEGRATIONS` in `editor_gui/app/integrations.py`. Import the tools inside that function so they load only when the server starts. An integration without a menu returns no `menu_label`; one that belongs to a device adds a tab to the device editor (`device_tab`, `render_device_tab`).
