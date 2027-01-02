import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from imgui_bundle import hello_imgui, imgui

from editor_gui import web
from editor_gui.app._declared import Declared
from editor_gui.app.lifecycle import _any_popup_open  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.open_edits import edit_open
from editor_gui.imgui_context import current_context
from editor_gui.os_open import open_url
from editor_gui.plugins.project.ui.program_queue import operation_status
from editor_gui.strings import S
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.spinner import busy_bar
from editor_gui.window_title import bring_to_front, wake
from xknxeditor.app import running_tasks
from xknxeditor.app.instances import (
    BROWSER,
    DESKTOP,
    Instance,
    Registry,
    allow_foreground,
    request,
    same_file,
    still_runs,
)
from xknxeditor.app.plugins.project.program_queue import operations_pending
from xknxeditor.app.running_tasks import RunningTask

# The part of the exit question's title that stays the same in every language.
_EXIT_QUESTION = "###exit-pending"

# How long (seconds) an exit waits for the tasks it ends, and then for the shutdown while one of
# them still hangs.
_TASK_END_SECONDS = 60.0


def _tasks_to_ask_about() -> list[RunningTask]:
    return [task for task in running_tasks.tasks() if task.asks]


def _in_topmost_dialog(but: str) -> bool:
    """Whether a dialog opened now goes on top of all others: in the topmost open one, or outside
    any while none is open (not in one that closes in this frame). Never while the dialog whose
    title ends with ``but`` is open."""
    context = current_context()
    top = imgui.internal.get_top_most_popup_modal()
    # The bindings type it as non-optional, but it is None without a modal dialog.
    if top is None:  # pyright: ignore[reportUnnecessaryComparison]
        return len(context.begin_popup_stack) == 0
    return (
        not top.name.endswith(but)
        and imgui.internal.get_current_window().id_ == top.id_
    )


def writes_note(running: list[Instance], blocked_here: bool) -> str | None:
    """What the dialog at a start while ``running`` editors run says about bus writes: that this
    one writes to the bus (``blocked_here`` False) while one of them blocks them, as a start from
    the Start menu has no --no-bus-writes; else nothing."""
    if blocked_here or not any(other.bus_writes_blocked for other in running):
        return None
    return S.EDITOR_WRITES_NOT_BLOCKED


def _file_to_open(command: dict[str, Any], opened: Path | None) -> str | None:
    """The file ``command`` asks to open, unless it is the project already ``opened``."""
    file = command.get("file")
    if not isinstance(file, str) or not file:
        return None
    return None if opened is not None and same_file(str(opened), file) else file


class InstancesMixin(Declared):
    # The sent file a toast said of that it waits for bus operations.
    _file_told_waiting: str | None = None
    # Since when (monotonic) an exit waits for the tasks it canceled, and what exits then.
    _ending_since: float | None = None
    _after_ending: Callable[[], None] | None = None

    def open_files(self, files: list[str]) -> None:
        """The Finder opens ``files`` with this app (see mac_open.py): the first one, as one project
        is open at a time. Until the session starts it is the project given at the start, later it
        is opened like another editor's request, once nothing else is in progress. The others, and
        one still waiting that this one replaces, are named in a toast."""
        if not files:
            return
        skipped = files[1:]
        if self._session_started:
            if self._finder_file is not None:
                skipped = [self._finder_file, *skipped]
            self._finder_file = files[0]
        else:
            self.startup_file = files[0]
        names = [Path(file).name for file in skipped if not same_file(file, files[0])]
        if names:
            self._warn_toast(S.FILES_NOT_OPENED.format(names=", ".join(names)))

    def _can_open_sent_file(self) -> bool:
        """Whether no task runs, no bus operation is left (the waiting ones are for the open
        project) and no dialog waits for the user: another project would take the dialog's place,
        or be the one saved or exported by its answer. Nor in the two frames before: a closed file
        dialog is taken in the next frame, and what is asked then (a password, to overwrite a
        file) is a popup only at its end."""
        return (
            self._bg_thread is None
            and self._import_thread is None
            and self._idle_frames > 2
            and not self._operations_pending()
        )

    def _tell_file_waits(self, file: str) -> None:
        """Say once that ``file`` waits for bus operations: a task or a dialog is seen anyway."""
        if self._file_told_waiting != file and self._operations_pending():
            self._file_told_waiting = file
            self._warn_toast(S.FILE_WAITS_FOR_BUS.format(name=Path(file).name))

    # --- other running editors (instances.py) -----------------------------

    def _register_editor(self) -> None:
        """Make this editor known to others started later, and answer their requests."""
        hub = web.active_hub

        def received(command: dict[str, Any]) -> None:
            # On the registry's thread: queue it and wake the idle render loop.
            self._editor_requests.append(command)
            if hub is not None:
                hub.wake.set()
            else:
                wake()

        mode = BROWSER if hub is not None else DESKTOP
        try:
            self._registry = Registry(
                mode,
                web.page_url,
                received,
                bus_writes_blocked=self._connection_service.writes_blocked,
            )
        except OSError as e:
            self._log.warning("not registered for other editors", error=str(e))

    def _handle_editor_requests(self) -> None:
        """Another editor asked this one to come to the front, and maybe to open a project: that
        waits until nothing else is in progress here (see ``_can_open_sent_file``)."""
        if self._registry is not None:
            path = self._project_service.path
            self._registry.set_project(str(path) if path is not None else "")
        if self._finder_file is not None and not self._editor_requests:
            if self._can_open_sent_file():
                self._editor_requests.append(
                    {"cmd": "activate", "file": self._finder_file}
                )
                self._finder_file = None
            else:
                self._tell_file_waits(self._finder_file)
        file_waits = False
        # One that opens nothing does not wait for a file sent before it.
        for command in list(self._editor_requests):
            file = _file_to_open(command, self._project_service.path)
            if file is not None and not self._can_open_sent_file():
                # The user sees at once what it waits for.
                if not command.get("in_front"):
                    command["in_front"] = True
                    if web.active_hub is None:
                        bring_to_front()
                if not file_waits:
                    self._tell_file_waits(file)
                file_waits = True
                continue
            if file is not None:
                # The file with the password, not the password, comes with the request.
                password_file = command.get("password_file")
                self._do_open_project(
                    file,
                    password_file=password_file
                    if isinstance(password_file, str) and password_file
                    else None,
                )
                # The next one waits for what this one asks.
                self._idle_frames = 0
                self._file_told_waiting = None
            self._editor_requests.remove(command)
            if web.active_hub is None and not command.get("in_front"):
                bring_to_front()

    def _switch_to(
        self, other: Instance, file: str | None, password_file: str | None = None
    ) -> bool:
        """Bring ``other`` to the front (or its browser UI), opening ``file`` there (with the
        password in ``password_file``); whether it answered."""
        allow_foreground(other.pid)
        command: dict[str, Any] = {"cmd": "activate"}
        if file:
            command["file"] = file
            if password_file:
                command["password_file"] = password_file
        answer = request(other, command)
        if answer is None or answer.get("ok") is not True:
            self._warn_toast(S.EDITOR_NO_ANSWER if still_runs(other) else S.EDITOR_GONE)
            return False
        if other.mode == BROWSER:
            if web.active_hub is not None:
                web.active_hub.go_to(other.url)
            else:
                open_url(other.url)
        return True

    def _editor_label(self, other: Instance) -> str:
        kind = (
            S.EDITOR_BROWSER.format(url=other.url)
            if other.mode == BROWSER
            else S.EDITOR_WINDOW
        )
        project = Path(other.project).name if other.project else S.EDITOR_NO_PROJECT
        entry = (
            S.EDITOR_ENTRY_WRITES_BLOCKED
            if other.bus_writes_blocked
            else S.EDITOR_ENTRY
        )
        return entry.format(kind=kind, project=project)

    def _render_running_editors_modal(self) -> None:
        """At a start while other editors run: switch to one of them, or start this one too."""
        title = f"{S.EDITOR_RUNNING_TITLE}###editor-running"
        # Opened (again) while no other dialog is open: one opened meanwhile would replace it.
        if self.running_editors and not _any_popup_open():
            imgui.open_popup(title)
        if not begin_dialog(title, width=560.0):
            return
        imgui.text_wrapped(S.EDITOR_RUNNING_TEXT)
        imgui.spacing()
        switched = self._render_editor_rows(
            self.running_editors, self.startup_file, self.startup_password_file
        )
        note = writes_note(
            self.running_editors, self._connection_service.writes_blocked()
        )
        if note is not None:
            imgui.spacing()
            imgui.text_wrapped(note)
        imgui.spacing()
        clicked = dialog_buttons(S.EDITOR_START_ANOTHER, S.BTN_CANCEL)
        if switched or clicked == 1:
            imgui.close_current_popup()
            self.running_editors = []
            hello_imgui.get_runner_params().app_shall_exit = True
        elif clicked == 0:
            imgui.close_current_popup()
            self.running_editors = []
            self._start_session()
        end_dialog()

    def _render_editor_rows(
        self,
        editors: list[Instance],
        file: str | None,
        password_file: str | None = None,
    ) -> bool:
        """One row per editor with its "Switch to It" button; whether one was switched to. On a
        narrow screen (a phone) the label wraps and the button goes below it."""
        switched = False
        style = imgui.get_style()
        button = imgui.calc_text_size(S.EDITOR_SWITCH).x + 2 * style.frame_padding.x
        indent = imgui.get_tree_node_to_label_spacing()
        for index, other in enumerate(editors):
            imgui.push_id(f"editor-{index}")
            label = self._editor_label(other)
            one_line = (
                indent + imgui.calc_text_size(label).x + style.item_spacing.x + button
                <= imgui.get_content_region_avail().x
            )
            imgui.align_text_to_frame_padding()
            if one_line:
                imgui.bullet_text(label)
                imgui.same_line()
            else:
                imgui.bullet()
                imgui.text_wrapped(label)
                imgui.indent(indent)
            clicked = imgui.button(S.EDITOR_SWITCH)
            if not one_line:
                imgui.unindent(indent)
            if clicked and self._switch_to(other, file, password_file):
                switched = True
            imgui.pop_id()
        return switched

    def _render_project_elsewhere_modal(self) -> None:
        """Before opening a project another editor has open: switch there, or open it anyway."""
        title = f"{S.PROJECT_ELSEWHERE_TITLE}###project-elsewhere"
        if self._elsewhere is not None and not _any_popup_open():
            imgui.open_popup(title)
        if not begin_dialog(title, width=560.0):
            return
        if self._elsewhere is None:
            imgui.close_current_popup()
            end_dialog()
            return
        path, editors, password_file, password = self._elsewhere
        imgui.text_wrapped(S.PROJECT_ELSEWHERE_TEXT.format(name=Path(path).name))
        imgui.spacing()
        switched = self._render_editor_rows(editors, None)
        imgui.spacing()
        clicked = dialog_buttons(S.PROJECT_OPEN_ANYWAY, S.BTN_CANCEL)
        if switched or clicked == 1:
            imgui.close_current_popup()
            self._elsewhere = None
        elif clicked == 0:
            imgui.close_current_popup()
            self._elsewhere = None
            self._do_open_project(
                path,
                open_anyway=True,
                password_file=password_file,
                password=password,
            )
        end_dialog()

    def _exit(self) -> None:
        """File > Exit (on the desktop only): the window closes, once what is being typed is
        stored."""
        self._after_open_edit(self._exit_if_allowed)

    def _exit_if_allowed(self) -> None:
        if self._ask_before_exit():
            self._exit_now()

    def _operations_pending(self) -> bool:
        return operations_pending(
            self._operations.program_queue, self._connection_service
        )

    def _programming_led_left_on(self) -> str | None:
        """The device that did not confirm that its programming LED went off."""
        led = self._connection_service.programming_led.led
        return led.label if led is not None and led.unconfirmed else None

    def _ask_before_exit(self) -> bool:
        """Whether the app may exit now; else the question opens in the next frame. A programming
        LED that is on goes off before, and is asked about when it does not. No imgui here."""
        if self._ending_since is not None:
            return False  # exits by itself
        if (
            not self._operations_pending()
            and not _tasks_to_ask_about()
            and self._connection_service.stop_programming_led() is None
        ):
            return True
        self._exit_requested = True
        # Asked from the Dock or the taskbar, the window may be minimized.
        bring_to_front()
        return False

    def _watch_exit(self) -> None:
        """The app exits now, even if a task that still runs hangs."""
        if running_tasks.tasks():
            running_tasks.end_process_if_stuck(
                _TASK_END_SECONDS, self._backups_plugin.shutdown
            )

    def _exit_now(self) -> None:
        self._watch_exit()
        hello_imgui.get_runner_params().app_shall_exit = True

    def confirm_exit(self) -> bool:
        """hello_imgui's callback for a closed window and Cmd+Q: whether the app may exit now;
        while bus operations run or wait, or a task runs whose work would be lost, the user is asked
        first. What is being typed is stored before, in the next frames; then the app exits by
        itself. Called outside a frame: nothing is drawn here."""
        if edit_open():
            # Asked from the taskbar, the window may be minimized.
            bring_to_front()
            self._after_open_edit(self._exit_if_allowed)
            return False
        if not self._ask_before_exit():
            return False
        self._watch_exit()
        return True

    def _end_tasks_and_exit(self, then: Callable[[], None]) -> None:
        """Cancel the running tasks and run ``then``, which exits, once they have ended. Frames go
        on meanwhile: a task may wait for something done in one."""
        self._exit_requested = False
        self._ending_since = time.monotonic()
        self._after_ending = then
        self._go_on_ending()

    def _go_on_ending(self) -> None:
        """Every frame while the running tasks end; one that hangs is not waited for longer than
        ``_TASK_END_SECONDS``."""
        since, then = self._ending_since, self._after_ending
        if since is None or then is None:
            return
        # Also of a task that started since, and None once a task can no longer be canceled.
        cancel, self._progress_cancel = self._progress_cancel, None
        if cancel is not None:
            cancel()
        left = _tasks_to_ask_about()
        for task in left:
            if task.cancel is not None:
                task.cancel()
        if left and time.monotonic() - since < _TASK_END_SECONDS:
            return
        if left:
            self._log.warning(
                "exiting although tasks still run", tasks=[task.label for task in left]
            )
        self._ending_since = self._after_ending = None
        then()

    def _take_web_exit_request(self) -> None:
        """The browser UI's tray icon or a signal asked the app to exit (it has no File > Exit)."""
        hub = web.active_hub
        if hub is None or not hub.exit_request:
            return
        if self._after_edits or edit_open():
            # Until what is being typed is stored the request stays, so that a second signal
            # still ends the app at once.
            self._after_open_edit(self._answer_web_exit_request)
            return
        self._answer_web_exit_request()

    def _answer_web_exit_request(self) -> None:
        hub = web.active_hub
        if hub is None or not hub.exit_request:
            return
        how, hub.exit_request = hub.exit_request, ""
        if self._ending_since is not None:
            # Asked again while it waits for the tasks: it does not any longer.
            self._ending_since = float("-inf")
            return
        if (
            how != "now"
            and self._exit_requested
            and self._programming_led_left_on() is None
            and self._connection_service.stop_programming_led() is not None
        ):
            # The question was not about the programming LED yet: it is now.
            if hub.show_page is not None:
                hub.show_page()
            return
        # The second click on Stop answers the question the first one asked.
        if how == "now" or self._exit_requested:
            update = self._take_finish_update()
            if update is not None:
                update(False)
            self._end_tasks_and_exit(self._exit_now)
        elif self._ask_before_exit():
            self._exit_now()
        elif hub.show_page is not None:
            hub.show_page()

    def render_exit_modal(self) -> None:
        """The question before an exit that would cut bus operations or tasks off or leave a
        programming LED on, until it is answered or none of that is so any more; then, after Exit
        Anyway, what is waited for. Called after the app's windows and at the end of every dialog (``dialog.nested_content``):
        it opens inside the topmost one, which stays open below it."""
        self._take_web_exit_request()
        self._go_on_ending()
        title = f"{S.EXIT_PENDING_TITLE}{_EXIT_QUESTION}"
        operations = self._operations_pending()
        tasks = _tasks_to_ask_about()
        ending = self._ending_since is not None
        led = self._programming_led_left_on()
        pending = operations or bool(tasks) or led is not None
        if self._exit_requested and not pending:
            self._exit_requested = False
            update = self._take_finish_update()
            if update is not None:
                update(False)
                self._log.warning(
                    "update not installed, as other work was running; it can be now"
                )
        if closed_by_error(title) and self._exit_requested:
            # As Keep Working.
            self._exit_requested = False
            update = self._take_finish_update()
            if update is not None:
                update(False)
        if (self._exit_requested or ending) and _in_topmost_dialog(_EXIT_QUESTION):
            imgui.open_popup(title)
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        if ending:
            imgui.text_wrapped(S.EXIT_ENDING_TEXT)
            self._render_task_labels(tasks)
            busy_bar("##exit-ending", imgui.ImVec2(-1, 0))
            end_dialog()
            return
        if led is not None:
            imgui.text_wrapped(S.EXIT_PROGRAMMING_LED_ON.format(device=led))
        if operations:
            imgui.text_wrapped(S.EXIT_PENDING_TEXT)
            imgui.spacing()
            imgui.text_wrapped(
                operation_status(
                    self._operations.program_queue, self._connection_service
                )
            )
        if tasks:
            if operations:
                imgui.spacing()
            imgui.text_wrapped(S.EXIT_TASKS_TEXT)
            self._render_task_labels(tasks)
        clicked = dialog_buttons(S.EXIT_ANYWAY, S.EXIT_KEEP_WORKING)
        if imgui.is_window_appearing():
            # The Enter that chose File > Exit in this frame does not answer the question.
            clicked = None
        if (
            clicked == 0
            and led is None
            and self._connection_service.stop_programming_led() is not None
        ):
            # Asked again, now about the LED.
            clicked = None
        if clicked is not None or not pending:
            self._exit_requested = False
            update = self._take_finish_update()
            if clicked == 0:
                self._end_tasks_and_exit(
                    self._exit_now if update is None else lambda: update(True)
                )
            elif update is not None:
                update(False)
            if self._ending_since is None:
                imgui.close_current_popup()
        end_dialog()

    @staticmethod
    def _render_task_labels(tasks: list[RunningTask]) -> None:
        imgui.spacing()
        for task in tasks:
            imgui.bullet()
            imgui.text_wrapped(task.label)
        imgui.spacing()
