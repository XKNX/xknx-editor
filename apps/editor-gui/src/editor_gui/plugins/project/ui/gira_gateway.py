"""Gira gateway commissioning and structured scene/effect editing."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.project.strings import S
from editor_gui.shortcuts import mac_keys
from editor_gui.strings import S as AppStrings
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.slider import slider_int
from editor_gui.widgets.tables import begin_data_table, data_table_headers
from editor_gui.widgets.tree import collapsing_header, tree_node
from xknxeditor.app.gira_dali import parse_group_list
from xknxeditor.app.gira_gateway import (
    RENUMBERING,
    GiraGatewayImportResult,
    configuration,
    device_profile,
    discovery_callback,
    discovery_counts,
    edit_configuration,
    export_report,
    export_xml,
    finish_commissioning,
    help_file,
    import_xml,
    name_decisions,
    prepare_bus_operation,
    selection_test,
    set_name_decision,
    start_selection_test,
    sync_inventory,
    sync_scene,
    tree_action,
    tree_actions,
    tree_candidates,
)
from xknxeditor.app.identifying import IdentifyingOperation
from xknxeditor.app.manufacturer_help import accept, is_accepted
from xknxeditor.app.native_pages import (
    NativeConfirmationRequired,
    confirmed_native_changes,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
from xknxeditor.dali.gira_gateway import GiraGateway, GiraGatewayBusState
from xknxeditor.dali.gira_gateway_model import (
    CHANNEL_ENABLED,
    CHANNEL_NAME,
    COMPATIBILITY_MODE,
    ECG_NAME_BASE,
    EFFECT_COUNT_BASE,
    EFFECT_ENABLED_BASE,
    EFFECT_NAME_BASE,
    EMERGENCY_INDIVIDUAL,
    HIDE_ASSIGNED,
    MESSAGE_ASSIGNMENTS_INVALID,
    MESSAGE_CLEAR_ASSIGNMENTS,
    MESSAGE_CONTINUE,
    MESSAGE_DELETE_ALL_NAMES,
    MESSAGE_DELETE_ASSIGNMENTS,
    MESSAGE_DELETE_CHANNELS,
    MESSAGE_DELETE_REMOVED_NAMES,
    MESSAGE_IMPORT,
    MESSAGE_IMPORT_EMERGENCY,
    MESSAGE_REMEMBER_NAMES,
    MESSAGE_RENUMBER,
    MESSAGE_RESET,
    PARTIAL_COMMISSIONING,
    REPORT_COMPLETE_TITLE,
    REPORT_OVERVIEW_TITLE,
    RETAIN_COLOUR,
    SCENE_ENABLED,
    SCENE_NAME,
    GiraGatewayEffectValue,
    GiraGatewaySceneValue,
    channel_parameter,
    read_ecgs,
    read_effect,
    read_scene,
    scene_channel_allowed,
)
from xknxeditor.dali.gira_xml import parse as parse_gateway_xml
from xknxeditor.dali.profiles import GIRA_TW, GiraGatewayProfile
from xknxeditor.proj.core.whole_file import write_whole, write_whole_text

if TYPE_CHECKING:
    from editor_gui.plugins.project.ui.gira_dali import GiraDaliRunner
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.download import DeviceProgrammer


@dataclass
class _Levels:
    brightness: int = 173
    kelvin: int = 2700


@dataclass
class _State:
    profile: GiraGatewayProfile = GIRA_TW
    confirmation: tuple[str, Callable[[_State], object]] | None = None
    name_action: Callable[[bool], None] | None = None
    name_decision: str = "all"
    remember_names: bool = False
    selected_group: int | None = None
    ecg: int = 1
    target: int = 1
    name: str = ""
    groups: str = ""
    device_type: int = 0
    long_address: int = 0
    single: bool = False
    channel: int = 1
    channel_kind: int = 0
    scene: int = 1
    test_scene: int = 1
    test_effect: int = 1
    test_step: int = 1
    effect_speed: int = 1
    copy_target: int = 2
    effect: int = 1
    step: int = 1
    scene_levels: _Levels = field(default_factory=_Levels)
    effect_levels: _Levels = field(default_factory=_Levels)
    live_levels: _Levels = field(default_factory=_Levels)
    save_brightness: bool = False
    save_colour: bool = False
    compatibility: bool = False
    partial: bool = False
    busy: bool = False
    error: str = ""
    result: str = ""
    scan: GiraGatewayBusState | None = None
    # The version of the lamps' numbers (``LampNumbers``) the scan was made for.
    scan_version: int = 0
    pending: str = ""
    revision: int = -1
    loaded_ecg: int = 0
    loaded_scene: tuple[int, int, int] | None = None
    # The effect, step, channel and revision the levels were loaded for.
    loaded_effect: tuple[int, int, int, int] | None = None
    values: dict[int, str] = field(default_factory=lambda: {})
    scan_values: dict[int, str] = field(default_factory=lambda: {})
    scene_readback: (
        tuple[int, tuple[GiraGatewaySceneValue, ...], dict[int, str]] | None
    ) = None
    cached_revision: int = -1
    open_file: file_dialogs.OpenFileDialog | None = None
    save_file: file_dialogs.SaveFileDialog | None = None
    import_data: bytes | None = None
    include_associations: bool = True
    test_numbers: str = "1"
    blink_count: int = 0
    report_file: file_dialogs.SaveFileDialog | None = None
    report_kind: int = 0
    selected_item: tuple[str, int, int] = ("channel", 1, 1)
    tree_pending: str = ""
    tree_name: str = ""
    completed: tuple[dict[int, str], str, bool] | None = None
    # The help file the user is asked about before it is opened.
    help_path: Path | None = None
    # The queue's entry of the last operation, until its outcome was taken over.
    operation: QueueItem | None = None

    def shown(self) -> _State:
        """What the window shows now, unchanged by later input."""
        return replace(
            self,
            scene_levels=replace(self.scene_levels),
            effect_levels=replace(self.effect_levels),
            live_levels=replace(self.live_levels),
        )


def _name_parameter(kind: str, number: int) -> int:
    """The parameter with the name of a channel, an ECG, a scene or an effect."""
    if kind == "channel":
        return channel_parameter(number, CHANNEL_NAME)
    if kind == "ecg":
        return ECG_NAME_BASE + number
    if kind == "scene":
        return number * 1000 + SCENE_NAME
    return EFFECT_NAME_BASE + number


@dataclass
class GiraGatewayPanel:
    run: GiraDaliRunner
    project: ProjectService
    _states: dict[tuple[int, int, str, str], _State] = field(default_factory=lambda: {})
    _lock: threading.RLock = field(default_factory=threading.RLock)

    def _state(self, device: Device) -> _State:
        key = (
            self.project.generation,
            device.node_id,
            device.app.id if device.app else "",
            device.individual_address,
        )
        self._states = {k: v for k, v in self._states.items() if k[0] == key[0]}
        return self._states.setdefault(key, _State(profile=device_profile(device)))

    def _outdated(self, device: Device, state: _State) -> bool:
        """Whether the lamps may have other numbers than the scan says: a search was started
        over MCP, or one did not finish."""
        return (
            state.scan is not None
            and self.project.dali_lamps.version(device.node_id, 0) != state.scan_version
        )

    def _edit(self, state: _State, edit: Callable[[_State], object]) -> None:
        """Run ``edit`` with what the window shows. If it needs an approval, that is for these
        values, whatever is entered or selected before the answer."""
        shown = state.shown()
        try:
            result = edit(shown)
            if isinstance(result, GiraGatewayImportResult):
                state.result = result.message
            state.error = ""
            state.loaded_ecg = 0
        except NativeConfirmationRequired as exc:
            state.confirmation = (str(exc), lambda _: edit(shown))
        except (ValueError, KeyError, OSError) as exc:
            state.error = str(exc)

    def _bus(
        self,
        device: Device,
        state: _State,
        action: str,
        *,
        number: int = 1,
        value: int = 0,
        delete_names: bool = False,
    ) -> None:
        if action == "program_groups" and self._outdated(device, state):
            return  # a search ran while the question was open; the window asks for a scan
        try:
            operation = prepare_bus_operation(
                device,
                action=action,
                number=number,
                value=value,
                kelvin=state.live_levels.kelvin,
                compatibility=state.compatibility,
                partial=state.partial,
                progress=discovery_callback(self.project, device)
                if action == "search"
                else None,
            )
        except ValueError as exc:
            state.error = str(exc)
            return
        state.busy = True
        state.error = ""
        generation = self.project.generation
        expected = configuration(device)
        lamps = self.project.dali_lamps
        run_operation = operation.execute
        if action == "program_groups":  # they are written by ECG number
            run_operation = lamps.expecting(
                device.node_id, 0, lamps.version(device.node_id, 0), run_operation
            )

        async def execute_gateway(gateway: GiraGateway) -> object:
            version = (
                lamps.changed(device.node_id, 0)
                if action in RENUMBERING
                else lamps.version(device.node_id, 0)
            )
            try:
                result = await run_operation(gateway)
                with self._lock:
                    if generation == self.project.generation:
                        if isinstance(result, GiraGatewayBusState):
                            state.scan = result
                            state.scan_version = version
                            state.scan_values = expected
                        elif action == "scene_read":
                            state.scene_readback = (
                                number,
                                cast(tuple[GiraGatewaySceneValue, ...], result),
                                expected,
                            )
                        elif action == "status" and state.profile.classic:
                            from editor_gui.plugins.project.ui.gira_dali import (
                                live_status_details,
                            )
                            from xknxeditor.dali.gira_model import GiraEvgLiveState

                            status = cast(dict[str, int], result)
                            state.result = (
                                f"{M.E64_ECG} {number}: "
                                + live_status_details(
                                    GiraEvgLiveState(
                                        0, number - 1, status["status"], True, False
                                    )
                                )
                                + f"; {M.E64_BRIGHTNESS}: {status['brightness']}"
                            )
                        elif result is not None:
                            state.result = str(result)
                        if action in (
                            "program_addresses",
                            "program_groups",
                            "clear_groups",
                            "reset",
                        ):
                            state.completed = (expected, action, delete_names)
                return result
            except Exception as exc:
                with self._lock:
                    state.error = str(exc) or type(exc).__name__
                raise

        def ended() -> None:
            with self._lock:
                state.busy = False

        def finished(future: Future[object]) -> None:
            if future.cancelled() or isinstance(
                future.exception(), asyncio.CancelledError
            ):
                with self._lock:
                    state.error = M.OPERATION_CANCELED
            ended()

        session = selection_test(self.project, device)
        if session is not None and not session.finished:
            if action in (
                "scan",
                "search",
                "program_addresses",
                "program_groups",
                "clear_groups",
                "reset",
            ):
                state.error = "Stop the test session before commissioning"
                ended()
                return
            try:
                session.submit(execute_gateway).add_done_callback(finished)
            except ValueError as exc:
                state.error = str(exc)
                ended()
            return
        if operation.requires_session:
            state.error = "Start the test session first"
            ended()
            return

        async def execute(programmer: DeviceProgrammer) -> object:
            return await execute_gateway(
                GiraGateway(programmer, messages=expected, profile=state.profile)
            )

        state.operation = self.run(
            device,
            IdentifyingOperation(execute, operation.identifies),
            M.GIRA_DALI_COMMISSIONING,
            ended,
            action != "scan",
        )

    def _take_outcome(self, device: Device, state: _State) -> None:
        """Show why the last operation did not finish, also when it never reached the gateway:
        refused, canceled while it waited, or no connection to the device."""
        operation = state.operation
        if operation is None:
            return
        if operation.state is OperationState.CANCELED:
            # What the interrupted exchange raised is only the cancellation.
            state.error = operation.message or M.OPERATION_CANCELED
        elif operation.state is OperationState.FAILED:
            session = selection_test(self.project, device)
            if not state.error and (session is None or not session.error):
                state.error = operation.message or M.OPERATION_FAILED
        elif operation.state is not OperationState.FINISHED:
            return
        state.operation = None

    def render(self, device: Device, *, connected: bool) -> None:
        with self._lock:
            self._render(device, connected=connected)

    def _render(self, device: Device, *, connected: bool) -> None:
        state = self._state(device)
        if state.completed is not None:
            (expected, action, delete_names), state.completed = state.completed, None
            self._edit(
                state,
                lambda _: finish_commissioning(
                    self.project,
                    device,
                    expected=expected,
                    action=action,
                    delete_names=delete_names,
                ),
            )
        self._take_outcome(device, state)
        self._files(device, state)
        self._help_prompt(state)
        if state.cached_revision != self.project.revision:
            state.values = configuration(device)
            state.cached_revision = self.project.revision
            state.compatibility = state.values.get(COMPATIBILITY_MODE, "0") == "1"
            state.partial = state.values.get(PARTIAL_COMMISSIONING, "0") == "1"
        values = state.values
        ecgs = read_ecgs(values, profile=state.profile)
        if state.loaded_ecg != state.ecg or state.revision != self.project.revision:
            ecg = ecgs[state.ecg - 1]
            state.name, state.groups = ecg.name, ", ".join(map(str, ecg.groups))
            state.device_type, state.long_address = ecg.device_type, ecg.long_address
            state.single = (
                values.get(channel_parameter(32 + state.ecg, CHANNEL_ENABLED)) == "1"
            )
            state.loaded_ecg, state.revision = state.ecg, self.project.revision
        if state.error:
            imgui.text_wrapped(state.error)
        if state.result:
            imgui.text_wrapped(state.result)
        imgui.begin_disabled(state.busy)
        self._tree(device, state)
        if collapsing_header(
            S.GIRA_DALI_PROJECT_EDIT + "###gira-gateway-offline",
            flags=imgui.TreeNodeFlags_.default_open,
        ):
            imgui.push_id("offline")
            self._offline(device, state)
            imgui.pop_id()
        if collapsing_header(M.DALI_SCENES + "###gira-gateway-scenes"):
            imgui.push_id("scenes")
            self._scenes(device, state)
            imgui.pop_id()
        if not state.profile.classic and collapsing_header(
            M.E64_EFFECTS + "###gira-gateway-effects"
        ):
            imgui.push_id("effects")
            self._effects(device, state)
            imgui.pop_id()
        imgui.end_disabled()
        # An answer changes the project or starts the next operation.
        imgui.begin_disabled(state.busy)
        self._name_prompt(state)
        if state.confirmation is not None:
            message, edit = state.confirmation
            imgui.text_wrapped(message)
            if imgui.button(S.BTN_YES + "###native-confirm"):
                state.confirmation = None
                with confirmed_native_changes():
                    self._edit(state, edit)
            same_line_if_fits(button_width(S.BTN_CANCEL))
            if imgui.button(S.BTN_CANCEL + "###native-cancel"):
                state.confirmation = None
        imgui.end_disabled()
        if collapsing_header(
            M.GIRA_DALI_COMMISSIONING + "###gira-gateway-bus",
            flags=imgui.TreeNodeFlags_.default_open,
        ):
            imgui.push_id("bus")
            self._commissioning(device, state, connected)
            imgui.pop_id()

    def _ask_names(
        self, state: _State, key: str, action: Callable[[bool], None]
    ) -> None:
        remembered = name_decisions(self.project).get(key)
        if remembered is not None:
            action(remembered)
        else:
            state.name_action, state.name_decision = action, key
            state.remember_names = False

    def _name_prompt(self, state: _State) -> None:
        if state.name_action is None:
            return
        imgui.push_id("name-decision")
        parameter = (
            MESSAGE_DELETE_ALL_NAMES
            if state.name_decision == "all"
            else MESSAGE_DELETE_REMOVED_NAMES
        )
        imgui.text_wrapped(
            state.values.get(parameter, S.GIRA_GATEWAY_DELETE_NAMES_CONFIRM)
        )
        _, state.remember_names = checkbox(
            state.values.get(MESSAGE_REMEMBER_NAMES, ""), state.remember_names
        )
        for label, answer in ((S.BTN_YES, True), (S.BTN_NO, False)):
            if imgui.button(label):
                action, state.name_action = state.name_action, None
                if state.remember_names:
                    set_name_decision(self.project, state.name_decision, answer)
                if action is not None:
                    action(answer)
            same_line_if_fits(button_width(S.BTN_CANCEL))
        if imgui.button(S.BTN_CANCEL):
            state.name_action = None
        imgui.pop_id()

    def _tree(self, device: Device, state: _State) -> None:
        ecgs = read_ecgs(state.values, profile=state.profile)

        def action(command: str) -> None:
            kind, number, step = state.selected_item
            if command != "reset_all" and command not in tree_actions(
                self.project,
                device,
                kind=kind,
                number=number,
                step=step,
                group=state.selected_group,
            ):
                return
            if command in ("delete", "reset_all", "rename"):
                state.tree_pending = command
                if command == "rename":
                    # The name it has now, also after an undo.
                    state.tree_name = state.values.get(
                        _name_parameter(kind, number), ""
                    )
                return
            self._edit(
                state,
                lambda shown: tree_action(
                    self.project,
                    device,
                    action=command,
                    kind=kind,
                    number=number,
                    step=step,
                    group=shown.selected_group,
                ),
            )

        def menu() -> None:
            kind, number, step = state.selected_item
            available = tree_actions(
                self.project,
                device,
                kind=kind,
                number=number,
                step=step,
                group=state.selected_group,
            )
            for label, command, enabled in (
                (AppStrings.KNXPROD_STATUS_NEW, "new", "new" in available),
                (
                    S.GIRA_GATEWAY_CREATE_ALL,
                    "create_all",
                    "create_all" in available,
                ),
                (S.CONTEXT_COPY, "copy", "copy" in available),
                (S.CONTEXT_CUT, "cut", "cut" in available),
                (S.CONTEXT_PASTE, "paste", "paste" in available),
                (S.SMARTTOUCH_RENAME_BUTTON, "rename", "rename" in available),
                (S.SMARTTOUCH_DELETE_BUTTON, "delete", "delete" in available),
            ):
                if imgui.menu_item(label, "", False, enabled)[0]:
                    action(command)
            if imgui.menu_item(AppStrings.MENU_HELP, "", False)[0]:
                self._help(device, state)

        def row(
            kind: str, number: int, step: int, text: str, group: int | None = None
        ) -> None:
            selected = (kind, number, step)
            clicked, _ = imgui.selectable(
                text + f"###{kind}-{number}-{step}-{group}",
                state.selected_item == selected and state.selected_group == group,
            )
            if clicked or imgui.is_item_clicked(imgui.MouseButton_.right):
                if state.selected_item != selected or state.selected_group != group:
                    state.tree_pending = ""
                state.selected_item = selected
                state.selected_group = group
                if kind == "channel":
                    state.channel_kind = int(number > 32)
                    state.channel = number - 32 if number > 32 else number
                elif kind == "ecg":
                    state.ecg = number
                elif kind == "scene":
                    state.scene = number
                elif kind in ("effect", "step"):
                    state.effect, state.step = number, step
            if imgui.begin_popup_context_item():
                menu()
                imgui.end_popup()

        if imgui.begin_child("gira-gateway-tree", imgui.ImVec2(0, 240)):
            for label, folder, kind in (
                (S.E64_GROUPS, "groups", "channel"),
                (M.DALI_GROUP_SINGLE, "singles", "channel"),
                (M.E64_ECG, "ecgs", "ecg"),
                (M.DALI_SCENES, "scenes", "scene"),
                (M.E64_EFFECTS, "effects", "effect"),
            ):
                if state.profile.classic and folder in ("singles", "effects"):
                    continue
                opened = tree_node(label + "###tree-" + folder)
                if folder != "ecgs":
                    if imgui.is_item_clicked() or imgui.is_item_clicked(
                        imgui.MouseButton_.right
                    ):
                        # Clicking a folder cancels even if it is already selected.
                        state.tree_pending = ""
                        state.selected_item, state.selected_group = (folder, 1, 1), None
                    if imgui.begin_popup_context_item():
                        menu()
                        imgui.end_popup()
                if opened:
                    candidates = (
                        tuple(range(1, 65))
                        if kind == "ecg"
                        else tree_candidates(
                            state.values, folder, profile=state.profile
                        )
                    )
                    for n in candidates:
                        if (
                            kind == "ecg"
                            and state.values.get(HIDE_ASSIGNED) == "1"
                            and ecgs[n - 1].assigned
                        ):
                            continue
                        gate = (
                            channel_parameter(n, CHANNEL_ENABLED)
                            if kind == "channel"
                            else n * 1000 + SCENE_ENABLED
                            if kind == "scene"
                            else EFFECT_ENABLED_BASE + n
                        )
                        if kind != "ecg" and state.values.get(gate) != "1":
                            continue
                        name = state.values.get(_name_parameter(kind, n), "")
                        row(kind, n, 1, f"{n}: {name}")
                        if kind == "channel" and n <= 32:
                            imgui.indent()
                            row("members", n, 1, M.E64_ECG)
                            for ecg in ecgs:
                                if n in ecg.groups:
                                    row(
                                        "ecg",
                                        ecg.number,
                                        1,
                                        f"{ecg.number}: {ecg.name}",
                                        n,
                                    )
                            imgui.unindent()
                        if (
                            kind == "effect"
                            and state.values.get(EFFECT_ENABLED_BASE + n) == "1"
                        ):
                            imgui.indent()
                            for step in range(
                                1,
                                len(read_effect(state.values, n, profile=state.profile))
                                + 1,
                            ):
                                row("step", n, step, f"{M.GIRA_GATEWAY_STEP} {step}")
                            imgui.unindent()
                    imgui.tree_pop()
            if imgui.is_window_focused() and not imgui.get_io().want_text_input:
                io = imgui.get_io()
                for key, command in (
                    (imgui.Key.c, "copy"),
                    (imgui.Key.v, "paste"),
                    (imgui.Key.x, "cut"),
                    (imgui.Key.n, "create_all" if io.key_shift else "new"),
                ):
                    if io.key_ctrl and imgui.is_key_pressed(key):
                        action(command)
                if imgui.is_key_pressed(imgui.Key.delete) or (
                    mac_keys() and imgui.is_key_pressed(imgui.Key.backspace)
                ):
                    action("delete")
                if imgui.is_key_pressed(imgui.Key.f2):
                    action("rename")
                if imgui.is_key_pressed(imgui.Key.f1):
                    self._help(device, state)
        imgui.end_child()
        if imgui.button(S.GIRA_GATEWAY_RESET):
            action("reset_all")
        same_line_if_fits(button_width(AppStrings.MENU_HELP))
        if imgui.button(AppStrings.MENU_HELP):
            self._help(device, state)
        if state.tree_pending:
            if state.tree_pending == "rename":
                _, state.tree_name = imgui.input_text(
                    S.E64_DESCRIPTION + "###tree-name", state.tree_name
                )
            else:
                message_id = (
                    MESSAGE_RESET
                    if state.tree_pending == "reset_all"
                    else MESSAGE_DELETE_CHANNELS
                    if state.selected_item[0] in ("channel", "groups", "singles")
                    else MESSAGE_DELETE_ASSIGNMENTS
                    if state.selected_item[0] in ("ecg", "members")
                    else MESSAGE_ASSIGNMENTS_INVALID
                )
                imgui.text_wrapped(
                    state.values.get(message_id, S.GIRA_GATEWAY_DELETE_CONFIRM)
                )
                imgui.text_wrapped(state.values.get(MESSAGE_CONTINUE, ""))
            if imgui.button(S.E64_APPLY + "###tree-apply"):
                kind, number, step = state.selected_item
                self._edit(
                    state,
                    lambda shown: tree_action(
                        self.project,
                        device,
                        action=shown.tree_pending,
                        kind=kind,
                        number=number,
                        step=step,
                        name=shown.tree_name,
                        group=shown.selected_group,
                    ),
                )
                state.tree_pending = ""
            same_line_if_fits(button_width(S.BTN_CANCEL))
            if imgui.button(S.BTN_CANCEL + "###tree-cancel"):
                state.tree_pending = ""

    def _help(self, device: Device, state: _State) -> None:
        from editor_gui import web
        from editor_gui.os_open import open_path

        result = help_file(self.project, device)
        state.error = result.error
        if result.path is None:
            return
        elif web.active_hub is not None:
            web.active_hub.offer_file(result.path, download=True)
        elif not is_accepted(result.path):
            state.help_path = result.path
        elif not open_path(str(result.path)):
            state.error = S.MANUFACTURER_HELP_OPEN_FAILED

    def _help_prompt(self, state: _State) -> None:
        """Asks before a help file is opened that the user did not accept yet."""
        title = f"{S.MANUFACTURER_HELP_OPEN}###gira-gateway-help"
        if closed_by_error(title):
            state.help_path = None
        path = state.help_path
        if path is not None:
            imgui.open_popup(title)
        if begin_dialog(title, width=QUESTION_WIDTH):
            imgui.text_wrapped(S.MANUFACTURER_HELP_OPEN_CONFIRM)
            clicked = dialog_buttons(
                AppStrings.WEB_OPEN, AppStrings.BTN_OPEN_FOLDER, S.BTN_CANCEL
            )
            if clicked is not None or path is None:
                state.help_path = None
                imgui.close_current_popup()
            if path is not None and clicked in (0, 1):
                self._answer_help(state, path, folder=clicked == 1)
            end_dialog()

    def _answer_help(self, state: _State, path: Path, *, folder: bool) -> None:
        """Opens the help file the user accepted, or only the folder it is in."""
        from editor_gui.os_open import open_path

        if not folder:
            accept(path)
        if not open_path(str(path.parent if folder else path)):
            state.error = S.MANUFACTURER_HELP_OPEN_FAILED

    def _files(self, device: Device, state: _State) -> None:
        if state.report_file is not None and state.report_file.ready():
            path = state.report_file.result()
            state.report_file = None
            if path:

                def write_report(_: _State) -> None:
                    overview = state.report_kind == 1
                    text = export_report(self.project, device, overview=overview)
                    write_whole_text(path, text)
                    file_dialogs.saved(path)

                self._edit(state, write_report)
        if state.open_file is not None and state.open_file.ready():
            paths = state.open_file.result()
            state.open_file = None
            if paths:
                try:
                    state.import_data = Path(paths[0]).read_bytes()
                except OSError as exc:
                    state.error = str(exc)
        if state.save_file is not None and state.save_file.ready():
            path = state.save_file.result()
            state.save_file = None
            if path:

                def write_xml(_: _State) -> None:
                    write_whole(path, export_xml(self.project, device))
                    file_dialogs.saved(path)

                self._edit(state, write_xml)
        imgui.begin_disabled(state.busy)
        if imgui.button(S.GIRA_GATEWAY_IMPORT_XML):
            state.open_file = file_dialogs.open_file(
                S.GIRA_GATEWAY_IMPORT_XML, filters=["XML", "*.xml"]
            )
        same_line_if_fits(button_width(M.GIRA_GATEWAY_EXPORT_XML))
        if imgui.button(M.GIRA_GATEWAY_EXPORT_XML):
            state.save_file = file_dialogs.save_file(
                M.GIRA_GATEWAY_EXPORT_XML,
                default_path=f"gira-{device.individual_address}.xml",
                filters=["XML", "*.xml"],
            )
        imgui.set_next_item_width(-1)
        _, state.report_kind = combo(
            "###gira-gateway-report-kind",
            state.report_kind,
            [
                state.values.get(REPORT_COMPLETE_TITLE, M.CONFIGURE_PARAMETERS),
                state.values.get(REPORT_OVERVIEW_TITLE, S.E64_GROUPS),
            ],
        )
        if imgui.button(S.GIRA_GATEWAY_EXPORT_REPORT):
            state.report_file = file_dialogs.save_file(
                S.GIRA_GATEWAY_EXPORT_REPORT,
                default_path=f"gira-{device.individual_address}.html",
                filters=["HTML", "*.html"],
            )
        if state.import_data is not None:
            imgui.text_wrapped(
                "\n".join(state.values.get(n, "") for n in MESSAGE_IMPORT).strip()
                or S.GIRA_GATEWAY_IMPORT_CONFIRM
            )
            _, state.include_associations = checkbox(
                S.CONFIG_INCLUDE_LINKS, state.include_associations
            )
            try:
                emergency = state.profile.tunable_white and (
                    int(
                        parse_gateway_xml(state.import_data).parameters.get(
                            EMERGENCY_INDIVIDUAL, "0"
                        )
                    )
                    != 0
                )
            except (ValueError, KeyError) as exc:
                state.error = str(exc)
                state.import_data = None
                imgui.end_disabled()
                return
            if emergency:
                imgui.text_wrapped(
                    "\n".join(
                        state.values.get(n, "") for n in MESSAGE_IMPORT_EMERGENCY
                    ).strip()
                    or S.GIRA_GATEWAY_IMPORT_EMERGENCY
                )
            if imgui.button(S.E64_APPLY + "###gira-gateway-import-apply"):
                data = state.import_data
                self._edit(
                    state,
                    lambda shown: import_xml(
                        self.project,
                        device,
                        data,
                        remove_individual_emergency=emergency,
                        include_associations=shown.include_associations,
                    ),
                )
                state.import_data = None
            same_line_if_fits(button_width(S.BTN_CANCEL))
            if imgui.button(S.BTN_CANCEL + "###gira-gateway-import-cancel"):
                state.import_data = None
        imgui.end_disabled()

    def _offline(self, device: Device, state: _State) -> None:
        if HIDE_ASSIGNED in state.values:  # the Hager TX216 lacks it
            changed, hidden = checkbox(
                S.GIRA_GATEWAY_HIDE_ASSIGNED, state.values[HIDE_ASSIGNED] == "1"
            )
            if changed:
                self._edit(
                    state,
                    lambda _: edit_configuration(
                        self.project,
                        device,
                        action="parameters",
                        parameters={HIDE_ASSIGNED: str(int(hidden))},
                    ),
                )
        if imgui.button(S.GIRA_GATEWAY_DELETE_NAMES):
            self._ask_names(
                state,
                "all",
                lambda answer: (
                    self._edit(
                        state,
                        lambda _: edit_configuration(
                            self.project, device, action="clear_names"
                        ),
                    )
                    if answer
                    else None
                ),
            )
        _, state.ecg = slider_int(M.E64_ECG, state.ecg, 1, 64)
        _, state.name = imgui.input_text(S.E64_DESCRIPTION, state.name)
        _, state.groups = imgui.input_text(M.DALI_COL_GROUP, state.groups)
        if not state.profile.classic:
            types = {
                n: M.GIRA_DALI_DEVICE_TYPES[n]
                for n in (0, 1, 2, 3, 4, 6, 7, 8)
                if n != 8 or state.profile.tunable_white
            }
            types[255] = M.GIRA_DALI_SINGLE_DEVICE_TYPES[254]
            codes = list(types)
            changed, index = combo(
                S.DALI_COL_TYPE,
                codes.index(state.device_type)
                if state.device_type in codes
                else codes.index(255),
                list(types.values()),
            )
            if changed:
                state.device_type = codes[index]
        _, state.long_address = imgui.input_int(
            S.DALI_COL_LONG_ADDRESS, state.long_address
        )
        if not state.profile.classic:
            _, state.single = checkbox(M.DALI_GROUP_SINGLE, state.single)
        if imgui.button(S.E64_APPLY):
            self._edit(
                state,
                lambda shown: edit_configuration(
                    self.project,
                    device,
                    action="ecg",
                    number=shown.ecg,
                    name=shown.name,
                    groups=parse_group_list(shown.groups),
                    device_type=None if shown.profile.classic else shown.device_type,
                    long_address=shown.long_address,
                    single=shown.single,
                ),
            )
        same_line_if_fits(button_width(S.GIRA_DALI_UNASSIGN))
        if imgui.button(S.GIRA_DALI_UNASSIGN):
            self._ask_names(
                state,
                "removed",
                lambda answer, number=state.ecg: self._edit(
                    state,
                    lambda _: edit_configuration(
                        self.project,
                        device,
                        action="ecg",
                        number=number,
                        enabled=False,
                        groups=(),
                        delete_names=answer,
                    ),
                ),
            )
        if not state.profile.classic:
            _, state.target = slider_int(S.GIRA_DALI_TARGET_SA, state.target, 1, 64)
            if imgui.button(S.GIRA_DALI_MOVE_OR_SWAP):
                source, target = state.ecg, state.target
                state.confirmation = (
                    state.values.get(
                        MESSAGE_RENUMBER, "Change short address %d with %d?"
                    )
                    % (source, target),
                    lambda _: edit_configuration(
                        self.project,
                        device,
                        action="renumber_ecg",
                        number=source,
                        target=target,
                    ),
                )
            same_line_if_fits(button_width(S.TOOLS_REPLACE_RUN))
            if imgui.button(S.TOOLS_REPLACE_RUN):
                self._edit(
                    state,
                    lambda shown: edit_configuration(
                        self.project,
                        device,
                        action="exchange",
                        number=shown.ecg,
                        target=shown.target,
                    ),
                )
        self._channel(state)
        channel = state.channel + 32 * state.channel_kind
        if imgui.button(S.GIRA_DALI_ASSIGN + "###create-channel"):
            self._edit(
                state,
                lambda shown: edit_configuration(
                    self.project,
                    device,
                    action="channel",
                    number=channel,
                    name=shown.name,
                ),
            )
        same_line_if_fits(button_width(S.GIRA_DALI_UNASSIGN))
        if imgui.button(S.GIRA_DALI_UNASSIGN + "###remove-channel"):
            self._edit(
                state,
                lambda _: edit_configuration(
                    self.project,
                    device,
                    action="channel",
                    number=channel,
                    enabled=False,
                ),
            )

        _, state.copy_target = slider_int(
            M.DALI_CHANNEL + "###copy-target",
            state.copy_target,
            1,
            state.profile.channel_count,
        )
        if imgui.button(S.E64_COPY):
            self._edit(
                state,
                lambda shown: edit_configuration(
                    self.project,
                    device,
                    action="copy_channel",
                    number=channel,
                    target=shown.copy_target,
                ),
            )

    def _channel(self, state: _State) -> None:
        if not state.profile.classic:
            _, state.channel_kind = combo(
                S.SIEMENS_DALI_COL_TYPE + "###channel-kind",
                state.channel_kind,
                [M.DALI_COL_GROUP, M.DALI_GROUP_SINGLE],
            )
        maximum = 64 if state.channel_kind else 32
        _, state.channel = slider_int(
            M.DALI_CHANNEL, min(state.channel, maximum), 1, maximum
        )

    def _levels(
        self,
        state: _State,
        levels: _Levels,
        *,
        stored: bool = False,
        scene: bool = False,
    ) -> None:
        _, levels.brightness = slider_int(
            M.E64_BRIGHTNESS,
            levels.brightness,
            0,
            173 if scene and not state.profile.tunable_white else 254,
        )
        if not state.profile.tunable_white:
            return
        if stored:
            changed, retain = checkbox(M.KEEP_COLOR, levels.kelvin == RETAIN_COLOUR)
            if changed:
                levels.kelvin = RETAIN_COLOUR if retain else 2700
        imgui.begin_disabled(stored and levels.kelvin == RETAIN_COLOUR)
        changed, kelvin = slider_int(
            M.E64_COLOR_TEMPERATURE,
            max(1000, levels.kelvin),
            1000,
            10000,
        )
        if changed:
            levels.kelvin = kelvin
        imgui.end_disabled()

    def _scenes(self, device: Device, state: _State) -> None:
        _, state.scene = slider_int(S.DALI_SCENE, min(state.scene, 16), 1, 16)
        values = state.values
        flag = state.scene * 1000 + SCENE_ENABLED
        enabled = values.get(flag) == "1"
        changed, enabled = checkbox(S.E64_ACTIVE, enabled)
        if changed:
            self._edit(
                state,
                lambda shown: edit_configuration(
                    self.project,
                    device,
                    action="scene",
                    number=shown.scene,
                    enabled=enabled,
                ),
            )
        self._channel(state)
        channel = state.channel + 32 * state.channel_kind
        selected = (state.scene, channel, self.project.revision)
        entries = read_scene(values, state.scene)
        if state.loaded_scene != selected:
            entry = next((v for v in entries if v.channel == channel), None)
            state.scene_levels.brightness = entry.brightness if entry else 173
            state.scene_levels.kelvin = entry.kelvin if entry else 2700
            state.save_brightness = entry.save_brightness if entry else False
            state.save_colour = entry.save_colour if entry else False
            state.loaded_scene = selected
        for entry in entries:
            imgui.text_unformatted(
                f"{entry.channel}: {entry.brightness}"
                + (
                    (
                        ", "
                        + (
                            M.KEEP_COLOR
                            if entry.kelvin == RETAIN_COLOUR
                            else f"{entry.kelvin} K"
                        )
                    )
                    if state.profile.tunable_white
                    else ""
                )
            )
        self._levels(state, state.scene_levels, stored=True, scene=True)
        _, state.save_brightness = checkbox(
            S.GIRA_GATEWAY_SAVE_BRIGHTNESS, state.save_brightness
        )
        if state.profile.tunable_white:
            _, state.save_colour = checkbox(
                S.GIRA_GATEWAY_SAVE_COLOUR, state.save_colour
            )
        imgui.begin_disabled(not scene_channel_allowed(values, channel))
        if imgui.button(S.GIRA_DALI_ASSIGN):
            self._edit(
                state,
                lambda shown: edit_configuration(
                    self.project,
                    device,
                    action="scene_member",
                    number=shown.scene,
                    target=shown.channel + 32 * shown.channel_kind,
                    brightness=shown.scene_levels.brightness,
                    kelvin=shown.scene_levels.kelvin
                    if shown.profile.tunable_white
                    else None,
                    save_brightness=shown.save_brightness,
                    save_colour=shown.save_colour,
                ),
            )
        imgui.end_disabled()
        same_line_if_fits(button_width(S.GIRA_DALI_UNASSIGN))
        if imgui.button(S.GIRA_DALI_UNASSIGN):
            self._edit(
                state,
                lambda shown: edit_configuration(
                    self.project,
                    device,
                    action="scene_member",
                    number=shown.scene,
                    target=shown.channel + 32 * shown.channel_kind,
                    enabled=False,
                ),
            )

    def _effects(self, device: Device, state: _State) -> None:
        _, state.effect = slider_int(M.E64_EFFECTS, state.effect, 1, 16)
        values = state.values
        steps = list(read_effect(values, state.effect, profile=state.profile))
        enabled = values.get(EFFECT_ENABLED_BASE + state.effect) == "1"
        changed, enabled = checkbox(S.E64_ACTIVE, enabled)
        if changed:
            self._edit(
                state,
                lambda shown: edit_configuration(
                    self.project,
                    device,
                    action="effect",
                    number=shown.effect,
                    enabled=enabled,
                ),
            )
        changed, count = slider_int(S.E64_COUNT, len(steps), 1, 16)
        if changed:
            self._edit(
                state,
                lambda shown: edit_configuration(
                    self.project,
                    device,
                    action="parameters",
                    parameters={EFFECT_COUNT_BASE + shown.effect: str(count)},
                ),
            )
            return
        _, state.step = slider_int(
            M.GIRA_GATEWAY_STEP, min(state.step, len(steps)), 1, len(steps)
        )
        self._channel(state)
        channel = state.channel + state.channel_kind * 32
        step = steps[state.step - 1]
        # The revision of ``values``: an edit in this frame is only in those of the next one.
        selected = (state.effect, state.step, channel, state.cached_revision)
        if state.loaded_effect != selected:
            stored = next((v for v in step.values if v.channel == channel), None)
            state.effect_levels = (
                _Levels(stored.brightness, stored.kelvin) if stored else _Levels()
            )
            state.loaded_effect = selected
        self._levels(state, state.effect_levels, stored=True)
        for entry in step.values:
            imgui.text_unformatted(
                f"{entry.channel}: {entry.brightness}"
                + (
                    (
                        ", "
                        + (
                            M.KEEP_COLOR
                            if entry.kelvin == RETAIN_COLOUR
                            else f"{entry.kelvin} K"
                        )
                    )
                    if state.profile.tunable_white
                    else ""
                )
            )
        imgui.begin_disabled(not scene_channel_allowed(values, channel))
        if imgui.button(S.GIRA_DALI_ASSIGN):
            members = (
                *(v for v in step.values if v.channel != channel),
                GiraGatewayEffectValue(
                    channel, state.effect_levels.brightness, state.effect_levels.kelvin
                ),
            )
            steps[state.step - 1] = replace(step, values=members)
            self._edit(
                state,
                lambda shown: edit_configuration(
                    self.project,
                    device,
                    action="effect",
                    number=shown.effect,
                    steps=steps,
                ),
            )
        imgui.end_disabled()
        same_line_if_fits(button_width(S.GIRA_DALI_UNASSIGN))
        if imgui.button(S.GIRA_DALI_UNASSIGN):
            steps[state.step - 1] = replace(
                step, values=tuple(v for v in step.values if v.channel != channel)
            )
            self._edit(
                state,
                lambda shown: edit_configuration(
                    self.project,
                    device,
                    action="effect",
                    number=shown.effect,
                    steps=steps,
                ),
            )

    def _commissioning(self, device: Device, state: _State, connected: bool) -> None:
        if not connected:
            imgui.text_wrapped(S.GIRA_DALI_CONNECT_FIRST)
        if (counts := discovery_counts(self.project, device)) is not None:
            imgui.text_unformatted(
                f"{S.GIRA_GATEWAY_FOUND}: {counts[0]} / {S.GIRA_GATEWAY_NEW}: {counts[1]}"
            )
        self._selection_test(device, state, connected)
        session = selection_test(self.project, device)
        imgui.begin_disabled(
            state.busy
            or not connected
            or (session is not None and not session.finished)
        )
        if not state.profile.classic:
            changed, state.compatibility = checkbox(
                S.GIRA_DALI_COMPAT_MODE, state.compatibility
            )
            if changed:
                self._edit(
                    state,
                    lambda shown: edit_configuration(
                        self.project,
                        device,
                        action="parameters",
                        parameters={COMPATIBILITY_MODE: str(int(shown.compatibility))},
                    ),
                )
        if state.profile.tunable_white:
            changed, state.partial = checkbox(S.GIRA_GATEWAY_PARTIAL, state.partial)
            if changed:
                self._edit(
                    state,
                    lambda shown: edit_configuration(
                        self.project,
                        device,
                        action="parameters",
                        parameters={PARTIAL_COMMISSIONING: str(int(shown.partial))},
                    ),
                )
        for label, action in (
            (M.SIEMENS_DALI_SCAN_BUS, "scan"),
            (M.GIRA_DALI_SEARCH_FULL, "search"),
            (M.GIRA_DALI_PROGRAM_SHORT_ADDRESSES, "program_addresses"),
            (M.DALI_PROGRAM_GROUPS, "program_groups"),
            (M.GIRA_DALI_DELETE_GROUPS, "clear_groups"),
            (M.GIRA_DALI_RESET_EVGS, "reset"),
        ):
            if state.profile.classic and action in ("program_addresses", "reset"):
                continue
            imgui.begin_disabled(
                action == "program_groups" and self._outdated(device, state)
            )
            clicked = imgui.button(label.removesuffix("…"))
            imgui.end_disabled()
            if clicked:
                if action == "scan":
                    self._bus(device, state, action)
                else:
                    state.pending = action
        imgui.end_disabled()
        imgui.begin_disabled(state.busy or not connected)
        if state.pending:
            imgui.text_wrapped(
                "\n".join(state.values.get(n, "") for n in MESSAGE_CLEAR_ASSIGNMENTS)
                if state.pending == "clear_groups"
                and state.values.get(MESSAGE_CLEAR_ASSIGNMENTS[0])
                else {
                    "program_addresses": S.GIRA_GATEWAY_CONFIRM_ADDRESSES,
                    "program_groups": S.DALI_CONFIRM_GROUPS,
                    "reset": S.GIRA_DALI_CONFIRM_RESET_EVGS,
                    "clear_groups": S.GIRA_DALI_CONFIRM_DELETE_GROUPS,
                    "search": S.DALI_CONFIRM_POST
                    if state.partial
                    else S.GIRA_DALI_CONFIRM_SEARCH_FULL,
                    "scene_write": S.DALI_CONFIRM_SCENES,
                }[state.pending]
            )
            if imgui.button(S.DALI_CONTINUE):
                action, state.pending = state.pending, ""
                if action == "clear_groups":
                    self._ask_names(
                        state,
                        "all",
                        lambda answer, bus_action=action: self._bus(
                            device, state, bus_action, delete_names=answer
                        ),
                    )
                else:
                    self._bus(
                        device,
                        state,
                        action,
                        number=state.test_scene if action == "scene_write" else 1,
                    )
            same_line_if_fits(button_width(S.DALI_CANCEL))
            if imgui.button(S.DALI_CANCEL):
                state.pending = ""
        _, state.ecg = slider_int(M.E64_ECG, state.ecg, 1, 64)
        self._levels(state, state.live_levels)
        if state.profile.classic:
            imgui.push_id("all-gear")
            imgui.separator_text(S.E64_ALL)
            for label, value in ((M.DALI_SWITCH_ON, 1), (M.DALI_SWITCH_OFF, 0)):
                if imgui.button(label):
                    self._bus(device, state, "switch", number=255, value=value)
            imgui.separator_text(M.E64_ECG)
            imgui.pop_id()
        for label, action, value in (
            (M.GIRA_DALI_IDENTIFY, "identify", 5),
            (S.GIRA_DALI_EMERGENCY_IDENT, "emergency_identify", 5),
            (M.DALI_SWITCH_ON, "switch", 1),
            (M.DALI_SWITCH_OFF, "switch", 0),
            (M.E64_BRIGHTNESS, "brightness", state.live_levels.brightness),
            (M.E64_COLOR_TEMPERATURE, "colour", 0),
            (S.GIRA_DALI_READ_LIVE_STATE, "status", 0),
            (S.GIRA_DALI_READ_LIVE_STATE + " (K)", "read_colour", 0),
        ):
            if state.profile.classic and action == "emergency_identify":
                continue
            if "colour" in action and not state.profile.tunable_white:
                continue
            if imgui.button(label + "###test-" + action + str(value)):
                self._bus(device, state, action, number=state.ecg, value=value)
        imgui.push_id("group-tests")
        self._channel(state)
        if not state.channel_kind:
            for label, action, value in (
                (M.DALI_SWITCH_ON, "group_switch", 1),
                (M.DALI_SWITCH_OFF, "group_switch", 0),
                (M.E64_BRIGHTNESS, "group_brightness", state.live_levels.brightness),
                (M.E64_COLOR_TEMPERATURE, "group_colour", 0),
                (S.GIRA_DALI_READ_LIVE_STATE, "group_read_brightness", 0),
                (S.GIRA_DALI_READ_LIVE_STATE + " (K)", "group_read_colour", 0),
                (S.GIRA_DALI_DIM_UP, "group_dim", 9),
                (S.GIRA_DALI_DIM_DOWN, "group_dim", 1),
                (M.DALI_STOP, "group_dim", 0),
            ):
                if "colour" in action and not state.profile.tunable_white:
                    continue
                if imgui.button(label + "###" + action + str(value)):
                    self._bus(device, state, action, number=state.channel, value=value)
        imgui.pop_id()
        _, state.test_scene = slider_int(S.DALI_SCENE, state.test_scene, 1, 16)
        if imgui.button(M.E64_CALL_SCENE):
            self._bus(device, state, "scene", number=state.test_scene)
        if imgui.button(M.DALI_PROGRAM_SCENES.removesuffix("…")):
            state.pending = "scene_write"
        if imgui.button(M.GIRA_DALI_LEARN_SCENE):
            self._bus(device, state, "scene_read", number=state.test_scene)
        if not state.profile.classic:
            imgui.push_id("effect-tests")
            _, state.test_effect = slider_int(M.E64_EFFECTS, state.test_effect, 1, 16)
            count = len(
                read_effect(state.values, state.test_effect, profile=state.profile)
            )
            _, state.test_step = slider_int(
                M.GIRA_GATEWAY_STEP, min(state.test_step, count), 1, count
            )
            _, state.effect_speed = slider_int(
                S.GIRA_GATEWAY_ACCELERATION, state.effect_speed, 1, 10
            )
            for label, action, value in (
                (S.E64_START, "effect_start", 0),
                (M.DALI_STOP, "effect_stop", 0),
                (M.GIRA_GATEWAY_STEP, "effect_step", state.test_step),
                (S.GIRA_GATEWAY_ACCELERATION, "effect_speed", state.effect_speed),
                (S.GIRA_DALI_READ_LIVE_STATE, "effect_status", 0),
            ):
                if imgui.button(label + "###" + action):
                    self._bus(
                        device, state, action, number=state.test_effect, value=value
                    )
            imgui.pop_id()
        imgui.end_disabled()
        if state.scene_readback is not None:
            scene, entries, expected = state.scene_readback
            imgui.text_unformatted(S.DALI_SCENE_NUMBER.format(number=scene))
            for entry in entries:
                text = f"{entry.channel}: {entry.brightness}"
                if state.profile.tunable_white:
                    text += ", " + (
                        M.KEEP_COLOR
                        if entry.kelvin == RETAIN_COLOUR
                        else f"{entry.kelvin} K"
                    )
                imgui.text_unformatted(text)
            imgui.begin_disabled(state.busy)
            if imgui.button(S.GIRA_DALI_SYNC_TO_PROJECT + "###sync-scene"):
                self._edit(
                    state,
                    lambda _: sync_scene(
                        self.project, device, scene, entries, expected=expected
                    ),
                )
            imgui.end_disabled()
        scan = state.scan
        if scan is not None and self._outdated(device, state):
            imgui.text_wrapped(M.DALI_SCAN_OUTDATED)
        elif scan is not None:
            imgui.text_unformatted(
                f"{S.GIRA_DALI_BUS_PROJECT_ID}: {scan.project_id.hex()}"
            )
            imgui.begin_disabled(state.busy)
            if imgui.button(S.GIRA_DALI_SYNC_TO_PROJECT):
                self._edit(
                    state,
                    lambda shown: sync_inventory(
                        self.project, device, scan, expected=shown.scan_values
                    ),
                )
            imgui.end_disabled()
            if begin_data_table(
                "gira-gateway-inventory",
                4,
                imgui.TableFlags_.borders | imgui.TableFlags_.scroll_y,
                outer_size=imgui.ImVec2(0, 200),
                min_width=420,
            ):
                for label in (
                    M.E64_ECG,
                    S.DALI_COL_LONG_ADDRESS,
                    S.DALI_COL_TYPE,
                    M.DALI_COL_GROUP,
                ):
                    imgui.table_setup_column(label)
                data_table_headers()
                for ecg in scan.ecgs:
                    if ecg.long_address in (0, 0xFFFFFF):
                        continue
                    imgui.table_next_row()
                    for column, text in enumerate(
                        (
                            str(ecg.number),
                            f"{ecg.long_address:06X}",
                            M.GIRA_DALI_DEVICE_TYPES.get(
                                ecg.found_type & 127,
                                M.GIRA_DALI_SINGLE_DEVICE_TYPES[254],
                            ),
                            ", ".join(map(str, ecg.groups)),
                        )
                    ):
                        imgui.table_set_column_index(column)
                        imgui.text_unformatted(text)
                imgui.end_table()

    def _selection_test(self, device: Device, state: _State, connected: bool) -> None:
        imgui.push_id("selection-test")
        imgui.separator_text(S.E64_TEST)
        _, state.test_numbers = imgui.input_text(M.E64_ECG, state.test_numbers)
        if state.profile.classic:
            if imgui.button(S.TOOLS_SELECT_ALL):
                state.test_numbers = ", ".join(map(str, range(1, 65)))
            changed, continuous = checkbox(
                S.GIRA_GATEWAY_CONTINUOUS_BLINK, state.blink_count == 0
            )
            if changed:
                state.blink_count = 0 if continuous else 1
            if not continuous:
                _, state.blink_count = slider_int(
                    S.E64_COUNT, state.blink_count, 1, 255
                )
        session = selection_test(self.project, device)
        running = session is not None and not session.finished
        imgui.begin_disabled(not connected or state.busy or running)
        if imgui.button(S.E64_START):

            def start(_: _State) -> None:
                started, operation = start_selection_test(
                    self.project, device, [], function=1, data=0
                )

                def ended() -> None:
                    started.stop()
                    started.finished = True

                state.operation = self.run(device, operation, S.E64_TEST, ended, True)

            self._edit(state, start)
        imgui.end_disabled()
        imgui.begin_disabled(not connected or state.busy)
        for label, function, value in (
            (M.DALI_SWITCH_ON, 1, 1),
            (M.DALI_SWITCH_OFF, 1, 0),
            (M.DALI_BLINK, 2, state.blink_count),
            (S.GIRA_DALI_EMERGENCY_IDENT, 3, 1),
        ):
            if state.profile.classic and function == 3:
                continue
            if imgui.button(label):

                def select(
                    shown: _State, function: int = function, value: int = value
                ) -> None:
                    numbers = [
                        int(n.strip())
                        for n in shown.test_numbers.split(",")
                        if n.strip()
                    ]
                    if running:
                        assert session is not None
                        session.select(numbers, function=function, data=value)
                        return
                    started, operation = start_selection_test(
                        self.project, device, numbers, function=function, data=value
                    )

                    def ended() -> None:
                        started.stop()
                        started.finished = True

                    state.operation = self.run(
                        device, operation, S.E64_TEST, ended, True
                    )

                self._edit(state, select)
        imgui.end_disabled()
        if running and imgui.button(M.DALI_STOP):
            assert session is not None
            session.stop()
        if session is not None and session.error:
            imgui.text_wrapped(session.error)
        if session is not None and session.effect_status:
            for effect, result in session.effect_status.items():
                imgui.text_unformatted(f"{M.E64_EFFECTS} {effect}: {result}")
        imgui.pop_id()
