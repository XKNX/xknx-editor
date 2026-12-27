from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from xknxeditor.app.concurrency import MainThreadExecutor
    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.app.plugins.connection.service import ConnectionService
    from xknxeditor.app.plugins.logger.service import LogService
    from xknxeditor.app.plugins.project.generic_plugin_views import GenericPluginViews
    from xknxeditor.app.plugins.project.operations_service import OperationsService
    from xknxeditor.app.plugins.project.program_queue import QueueItem
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.proj import ProjectWriteError

API_VERSION = 1

type CountedWork = Callable[[Callable[[int, int, str], None], Callable[[], bool]], None]


@dataclass
class PluginAPI:
    api_version: int
    project: "ProjectService"
    catalog: "CatalogService"
    connection: "ConnectionService"
    log: "LogService"
    # Transient user feedback (e.g. "Copied"), shown as a short toast by the app. Optional so
    # tests/other callers can build the API without a UI.
    notify: Callable[[str], None] | None = None
    # Why something was refused or failed, shown by the app as a toast that stands out and stays
    # longer (see :meth:`tell_refused`).
    warn: Callable[[str], None] | None = None
    # Tells why a change could not be written to the project file, as for an edit.
    not_saved: Callable[["ProjectWriteError"], None] | None = None
    # Marshals a callable onto the imgui/UI thread (drained each frame). Used to apply project edits
    # from background threads (e.g. async programming callbacks). Optional so tests can omit a UI.
    main_thread: "MainThreadExecutor | None" = None
    # Runs a callable on a worker thread behind the app's progress modal, labelled with the text.
    run_background: Callable[[str, Callable[[], None]], None] | None = None
    # The same for work on several elements, which can be canceled: the callable gets what tells
    # how many are done, of how many, and the current one's name, and what asks whether the user
    # canceled it.
    run_counted: "Callable[[str, CountedWork], None] | None" = None
    # The same as ``run_background`` for an edit that is mostly over at once: a toast shows the text, and the progress
    # modal comes only when it takes longer.
    run_short: Callable[[str, Callable[[], None]], None] | None = None
    # Runs a callable on the UI thread once the work given to ``run_background`` is over. That work
    # uses it, not ``main_thread``, for what starts background work again: only one runs at a time.
    after_background: Callable[[Callable[[], None]], None] | None = None
    # Runs a callable on the UI thread, where it is called too, once what the user is typing into a
    # field is stored: at once when nothing is. What the user types and clicks from then on waits a
    # moment, until one of the next two is called.
    after_open_edit: Callable[[Callable[[], None]], None] | None = None
    # Gives the field ``after_open_edit`` took the keyboard from the keyboard back (UI thread),
    # when what it was left for did not happen.
    resume_open_edit: Callable[[], None] | None = None
    # The other way: it happened, and the field does not get the keyboard back (UI thread).
    drop_open_edit: Callable[[], None] | None = None
    # Whether ``run_background`` would run something now: it drops it while another task runs. Also
    # False while a dialog waits for the user, whose place the task's own question would take (a
    # file dialog of the system only on macOS, see ``file_dialogs.any_open``).
    can_run_background: Callable[[], bool] | None = None
    # Asks the user for a new project password with the given explanation: once it is set, the
    # first callable runs (on the UI thread); the second one runs when the user declines.
    request_project_password: (
        Callable[[str, Callable[[], None], Callable[[], None]], None] | None
    ) = None
    # Asks for the password of a product database (.vd1-.vd5); once the user gave and stored it,
    # the callable runs (on the UI thread) to convert the database again.
    request_vd_password: Callable[[Callable[[], None]], None] | None = None
    # Asks for the device certificate of a device just added with secure commissioning (by node
    # id), unless the user turned that off. Set by the project plugin.
    ask_device_certificate: Callable[[int], None] | None = None
    operations: "OperationsService | None" = None
    # Queues a programming of a project device (node id, download scope, origin and options) in
    # the operations queue, shown there like one started in the editor; returns the item, whose
    # ``ended`` future resolves once it has ended, or None for a device not in the project. Set by
    # the operations service.
    queue_program: Callable[..., "QueueItem | None"] | None = None
    # Queues another bus operation on a project device (node id, kind: "restart", "reset",
    # "dali", "siemens_dali" or "siemens_dca", origin and options) the same way. Set by the
    # operations service.
    queue_action: Callable[..., "QueueItem | None"] | None = None
    # Whether a view (by its name) that only tells something about the project may follow an edit
    # in this frame (see ``LateViews``); until it may, it shows what it showed.
    late_view: Callable[[str], bool] = lambda _view: True
    # Cancels a queued or running operation. Set by the operations service.
    cancel_operation: Callable[["QueueItem"], None] | None = None

    @cached_property
    def generic_views(self) -> "GenericPluginViews":
        """The project's Siemens Generic Plug-in views, shared by the editor and MCP."""
        from xknxeditor.app.plugins.project.generic_plugin_views import (
            GenericPluginViews,
        )

        return GenericPluginViews(self)

    def open_device(self, node_id: int) -> None:
        """Show the device in the editor. One without product data has nothing to show there: say
        so, and what to do about it. One that is gone meanwhile is left alone."""
        project = self.project
        device = project.find_device_by_node_id(node_id)
        if device is not None:
            project.selected_device = device
            project.focus_editor()
            return
        for missing in project.unloaded_devices:
            if missing.node_id == node_id:
                from xknxeditor.app.device import device_label
                from xknxeditor.app.plugins.project.messages import S

                self.tell_refused(
                    f"{device_label(missing)}: {S.DEVICE_PRODUCT_DATA_MISSING}"
                )

    def tell_refused(self, reason: str | None) -> None:
        """Tell the user why something was refused or failed (``reason``; None or "": it was
        not), through ``warn`` (else ``notify``)."""
        show = self.warn or self.notify
        if reason and show is not None:
            show(reason)
