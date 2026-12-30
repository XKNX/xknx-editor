"""DALI commissioning tab for MDT gateways (bus scan / identify / group + scene programming).

Renders on the GUI thread and runs the protocol through the programming queue. The async operation
stores its result under a lock; the queue dispatches its completion callback on the GUI thread.
Write/installation actions change the bus, so they sit
behind a confirm and every session should start with a read-only scan. The programmed payload (ECG
numbers and groups, scenes) is built from the scan plus the user's edits held in :class:`_DeviceUi`;
the time control is programmed as the project has it saved.
"""

from __future__ import annotations

import asyncio
import copy
import threading
import time
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.e64pro import failure
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox, wrapped_checkbox
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.tables import (
    begin_data_table,
    data_table_headers,
    text_table_height,
)
from editor_gui.widgets.tree import collapsing_header
from xknxeditor.app.concurrency import raise_on_refusal
from xknxeditor.app.dali_assignment import (
    LampEdits,
    PlannedEcg,
    apply_assignments,
    planned_ecgs,
    renumbers,
)
from xknxeditor.app.dali_lamps import LampNumbers
from xknxeditor.app.dali_saved_scenes import (
    PreparedScenes,
    complete_saved_scenes,
    prepare_saved_scenes,
)
from xknxeditor.app.dali_time_control import (
    complete_time_control,
    prepare_time_control,
)
from xknxeditor.app.device import Device
from xknxeditor.app.identifying import IdentifyingOperation
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
from xknxeditor.app.programming_dali import (
    GatewayTables,
    GuardedDaliOperation,
    TemplateReadback,
    blink_identifies,
    compare_gateway_templates,
    reading_gateway_tables,
    saved_dali_backup,
)
from xknxeditor.dali import DaliBusState, MdtDaliCommissioner
from xknxeditor.dali.model import (
    GROUP_SINGLE,
    GROUP_UNASSIGNED,
    MAX_ECG,
    MAX_GROUP,
    MAX_SCENES,
    SHORT_ADDR_UNASSIGNED,
    EcgAssignment,
    Scene,
    SceneValue,
    Template,
)
from xknxeditor.dali.profiles import profile_for

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.dali.template_comparison import CommandText, TemplateComparison

# Type of the injected runner, which queues the operation: (device, op, channel, its name in
# the Operations panel, completion on the GUI thread). (op gets a commissioner.) Returns the entry
# in the queue, which tells how it ended.
DaliRunner = Callable[
    [
        Device,
        Callable[[MdtDaliCommissioner], Awaitable[object]],
        int,
        str,
        Callable[[], None],
        bool,
    ],
    QueueItem | None,
]

# Persist the commissioning result into the project blob for one channel:
# (device, scan, assignments, scenes, channel, what was read from the gateway for a new blob).
DaliPersist = Callable[
    [
        Device,
        DaliBusState,
        "list[EcgAssignment]",
        "list[Scene]",
        int,
        GatewayTables,
    ],
    bool,
]

# Number of DALI bus channels a device has: (device) -> count (1 for a 1x64 gateway).
DaliChannelCount = Callable[[Device], int]

# Group combo entries: real groups 0-15, then "single" and "unassigned".


def _group_items() -> list[str]:
    """The group choices: the group numbers, then single and unassigned."""
    return [str(i) for i in range(MAX_GROUP)] + [
        M.DALI_GROUP_SINGLE,
        S.DALI_GROUP_UNASSIGNED,
    ]


def _task_text(task: str) -> str:
    """The running task as the user reads it."""
    texts = {
        "scan": S.DALI_TASK_SCAN,
        "read-templates": S.DALI_TASK_TEMPLATES,
        "broadcast": S.DALI_TASK_BROADCAST,
        "blink": S.DALI_TASK_BLINK,
        "blink-stop": S.DALI_TASK_BLINK_STOP,
        "new-install": S.DALI_TASK_NEW,
        "post-install": S.DALI_TASK_POST,
        "program-groups": S.DALI_TASK_GROUPS,
        "program-scenes": S.DALI_TASK_SCENES,
        "program-saved-scenes": S.DALI_TASK_SCENES,
        "program-templates": S.DALI_TASK_PROGRAM_TEMPLATES,
        "replace": M.E64_BUS_ACTIONS["replace"],
    }
    return texts.get(task, task)


_MAX_LEVEL = 255
# The operations that change neither the gateway nor the DALI bus.
_READS = frozenset({"scan", "read-templates"})
# The operations that may give the lamps new addresses. Until the scan that ends them is through,
# the scans made before, here or by MCP, may name other lamps.
_READDRESSES = frozenset({"new-install", "post-install", "replace"})


def _group_to_combo(group_index: int) -> int:
    if 0 <= group_index < MAX_GROUP:
        return group_index
    if group_index == GROUP_SINGLE:
        return MAX_GROUP
    return MAX_GROUP + 1  # unassigned / missing


def _combo_to_group(combo_index: int) -> int:
    if combo_index < MAX_GROUP:
        return combo_index
    if combo_index == MAX_GROUP:
        return GROUP_SINGLE
    return GROUP_UNASSIGNED


def _ecg_items(planned: Mapping[int, PlannedEcg], scan: DaliBusState) -> list[str]:
    """The ECG numbers to choose from, after "-" for none: each with its name in the project and
    the lamp that has it in the gateway."""
    slots = {e.ets_ecg_index: e.slot for e in scan.present_ecgs}
    items = ["-"]
    for number in range(MAX_ECG):
        text = str(number + 1)
        if name := planned[number].name if number in planned else "":
            text += f": {name.replace('##', '')}"
        if number in slots:
            text += f" (#{slots[number]})"
        items.append(text)
    return items


def _lost_text(number: int | None, group: int | None) -> str:
    """A dropped change of a lamp as the user made it."""
    parts: list[str] = []
    if number is not None:
        ecg = "-" if number == SHORT_ADDR_UNASSIGNED else str(number + 1)
        parts.append(f"{M.E64_ECG} {ecg}")
    if group is not None:
        parts.append(_group_items()[_group_to_combo(group)])
    return ", ".join(parts)


def _groups_in_use(scan: DaliBusState, group_edits: dict[int, int]) -> list[int]:
    """The groups with a lamp, as the table shows them: those the scenes can be edited for."""
    shown = {group_edits.get(e.slot, e.group_index) for e in scan.present_ecgs}
    return sorted(group for group in shown if 0 <= group < MAX_GROUP)


def _scenes_from(
    scene_edits: dict[int, dict[int, int]], groups: Collection[int]
) -> list[Scene]:
    """Build the scene list from the editor state (one SceneValue per level set for one of
    ``groups``, those the window shows)."""
    out: list[Scene] = []
    for index in sorted(scene_edits):
        levels = {g: v for g, v in scene_edits[index].items() if g in groups}
        if not levels:
            continue
        values = [
            SceneValue(scene=index, target_index=group, level=level)
            for group, level in sorted(levels.items())
        ]
        out.append(Scene(index=index, knx_scene=index + 1, values=values))
    return out


def _blink(slot: int, start: bool) -> IdentifyingOperation[MdtDaliCommissioner, None]:
    """What the Blink or Stop button of an ECG sends."""
    return IdentifyingOperation(
        lambda commissioner: commissioner.blink_ecg(slot, start),
        blink_identifies("ecg", slot, start),
    )


@dataclass
class _Programmed:
    scan: DaliBusState
    version: int  # of the lamps' numbers, as in ``_DeviceUi``
    assignments: list[EcgAssignment]
    scenes: list[Scene]
    # Read after the write when the project has no blob yet.
    gateway: GatewayTables = field(default_factory=GatewayTables)


def _renumbers(programmed: _Programmed) -> bool:
    return renumbers(programmed.scan, programmed.assignments)


def _counted(
    op: Callable[[MdtDaliCommissioner], Awaitable[object]], begins: Callable[[], None]
) -> Callable[[MdtDaliCommissioner], Awaitable[object]]:
    """``op``, which changes the lamps' numbers or groups. The scans of the other windows and of
    MCP have the old ones and would write them back, so they no longer count once it ``begins``."""

    async def run(commissioner: MdtDaliCommissioner) -> object:
        begins()
        return await op(commissioner)

    return run


@dataclass
class _DeviceUi:
    """Per-device commissioning state (keyed by individual address)."""

    scan: DaliBusState | None = None
    busy: str = ""  # non-empty = an operation label is queued or running
    # Counts the operations started, so the end of an older one does not free a newer one.
    run: int = 0
    error: str = ""
    # The last operation in the queue, which tells why it did not finish.
    operation: QueueItem | None = None
    progress: str = ""
    edits: LampEdits = field(default_factory=LampEdits)
    # The edits the last scan dropped (number, group), as it found another lamp there or none.
    lost_edits: dict[int, tuple[int | None, int | None]] = field(
        default_factory=dict[int, tuple[int | None, int | None]]
    )
    # The project's ECGs, and the revision of the project they were read from.
    planned: dict[int, PlannedEcg] = field(default_factory=dict[int, PlannedEcg])
    planned_from: tuple[int, int] | None = None
    # The version of the lamps' numbers (``LampNumbers``) that ``scan`` was made for.
    version: int = 0
    scene_sel: int = 0  # scene currently being edited
    scene_edits: dict[int, dict[int, int]] = field(
        default_factory=dict[int, "dict[int, int]"]
    )  # scene index -> {group -> level}
    scene_levels: dict[int, dict[int, int]] = field(
        default_factory=dict[int, dict[int, int]]
    )
    # Successful async writes are persisted by the queue completion on the GUI thread.
    persist_pending: list[_Programmed] = field(default_factory=list[_Programmed])
    pending: str = ""
    # Whether the project's time control to be programmed is empty, which clears the gateway's.
    clears_templates: bool = False
    # The project's scenes the open question is about.
    asked_scenes: PreparedScenes | None = None
    # Whether those that are empty in the project are to be deleted in the gateway, too.
    delete_scenes: bool = False
    # The time control last read, compared with what the project holds, and when it was read.
    templates: TemplateReadback | None = None
    templates_read_at: str = ""


@dataclass
class DaliCommissioningPanel:
    """Stateful "DALI (Bus)" tab body. One instance owned by the project plugin.

    Each project device and DALI channel keeps its scan and edits across address changes.
    """

    _run: DaliRunner
    _persist: DaliPersist | None = None
    _channel_count: DaliChannelCount | None = None
    _generation: Callable[[], int] = lambda: 0
    _project_generation: int | None = None
    _ui: dict[tuple[tuple[int, str], int], _DeviceUi] = field(
        default_factory=dict[tuple[tuple[int, str], int], _DeviceUi]
    )
    _active_channel: dict[tuple[int, str], int] = field(
        default_factory=dict[tuple[int, str], int]
    )
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _project: ProjectService | None = None
    _own_lamps: LampNumbers = field(default_factory=LampNumbers)

    @property
    def _lamps(self) -> LampNumbers:
        """The lamps' numbers, shared with the other windows and MCP."""
        return self._own_lamps if self._project is None else self._project.dali_lamps

    def _outdated(self, device: Device, channel: int, state: _DeviceUi) -> bool:
        """Whether the lamps may have other addresses than the scan says: an installation was
        started elsewhere (MCP, the e64 Pro window), or one did not finish."""
        return (
            state.scan is not None
            and self._lamps.version(device.node_id, channel) != state.version
        )

    def _key(self, device: Device) -> tuple[int, str]:
        generation = self._generation()
        if generation != self._project_generation:
            with self._lock:
                if self._project_generation is not None:
                    self._ui.clear()
                    self._active_channel.clear()
                self._project_generation = generation
        return device.node_id, device.app.id if device.app else ""

    def _channels(self, device: Device) -> int:
        if self._channel_count is None:
            return 1
        return max(1, self._channel_count(device))

    def _current_channel(self, key: tuple[int, str]) -> int:
        return self._active_channel.get(key, 0)

    def _state(self, key: tuple[int, str], channel: int) -> _DeviceUi:
        return self._ui.setdefault((key, channel), _DeviceUi())

    # --- op runner + thread-safe result stash ------------------------------

    def _start(
        self,
        device: Device,
        label: str,
        text: str,
        op: Callable[[MdtDaliCommissioner], Awaitable[object]],
        *,
        store_scan: bool = False,
        assignments: list[EcgAssignment] | None = None,
        scenes: list[Scene] | None = None,
        complete: Callable[[], None] | None = None,
    ) -> None:
        """Queue ``op`` as the operation ``label``, named ``text`` (the button that started it)
        in the Operations panel."""
        key = self._key(device)
        channel = self._current_channel(key)
        with self._lock:
            state = self._state(key, channel)
            if state.busy:
                return
            state.busy = label
            state.error = ""
            state.operation = None
            state.progress = ""
            state.run += 1
            run = state.run
        programmed = (
            _Programmed(
                copy.deepcopy(state.scan),
                state.version,
                assignments or [],
                scenes or [],
            )
            if state.scan is not None and (assignments or scenes)
            else None
        )
        if programmed is not None and self._project is not None:
            op = reading_gateway_tables(
                self._project, device, channel, op, programmed.gateway
            )
        wrapped = self._wrap(
            state, label, op, store_scan, (device.node_id, channel), programmed
        )
        if isinstance(op, GuardedDaliOperation):
            wrapped = replace(op, execute=wrapped)
        elif isinstance(op, IdentifyingOperation):
            wrapped = IdentifyingOperation(wrapped, op.identifies)
        generation = self._generation()

        def ended() -> None:
            self._ended(state, run)
            if self._generation() == generation:
                self._persist_backup(device, channel, state)
                if complete is not None:
                    try:
                        complete()
                    except Exception as exc:
                        state.error = str(exc)
                        if raise_on_refusal.get():
                            raise

        try:
            state.operation = self._run(
                device,
                wrapped,
                channel,
                text,
                ended,
                label not in _READS,
            )
        except Exception:
            self._ended(state, run)
            raise

    def _ended(self, state: _DeviceUi, run: int) -> None:
        """The operation ``run`` has ended: free the channel also when it never ran (canceled
        while it waited, or it could not start) or was canceled while it ran."""
        with self._lock:
            if state.run == run:
                state.busy = ""

    def _wrap(
        self,
        state: _DeviceUi,
        label: str,
        op: Callable[[MdtDaliCommissioner], Awaitable[object]],
        store_scan: bool,
        line: tuple[int, int],
        programmed: _Programmed | None = None,
    ) -> Callable[[MdtDaliCommissioner], Awaitable[object]]:
        lamps = self._lamps
        own: list[int] = []  # the version this operation made, if it began
        if programmed is not None and programmed.assignments:
            op = _counted(op, lambda: own.append(lamps.changed(*line)))
        if programmed is not None:
            # An installation may run while this waits in the queue.
            op = lamps.expecting(*line, programmed.version, op)

        def still_known(programmed: _Programmed) -> None:
            """The window's scan goes on after its own operation, which only the others do not
            know."""
            if own and state.version == programmed.version:
                state.version = own[-1]

        async def runner(commissioner: MdtDaliCommissioner) -> object:
            if label in _READDRESSES:
                lamps.changed(*line)
            version = lamps.version(*line)
            try:
                result = await op(commissioner)
            except asyncio.CancelledError:
                if programmed is not None and not _renumbers(programmed):
                    still_known(programmed)
                raise
            except Exception as exc:  # surface any bus/protocol error in the UI
                with self._lock:  # set error AND release busy in one acquisition
                    st = state
                    st.error = f"{type(exc).__name__}: {exc}"
                    st.busy = ""
                    if programmed is not None and not _renumbers(programmed):
                        still_known(programmed)
                raise
            # Store the result and clear busy atomically, so a follow-up op that starts the instant
            # busy clears cannot have its state overwritten by this (older) result.
            with self._lock:
                st = state
                if store_scan and isinstance(result, DaliBusState):
                    # An edit stays with its lamp; it is not moved to another one.
                    st.lost_edits = st.edits.drop_lost(st.scan, result)
                    st.scan = result
                    st.version = version
                if programmed is not None:
                    apply_assignments(programmed.scan, programmed.assignments)
                    if st.scan is not None and st.version == programmed.version:
                        apply_assignments(st.scan, programmed.assignments)
                        still_known(programmed)
                    for a in programmed.assignments:
                        for edits, value in (
                            (st.edits.numbers, a.ets_index),
                            (st.edits.groups, a.group_index),
                        ):
                            if edits.get(a.slot) == value:
                                del edits[a.slot]
                    for scene in programmed.scenes:
                        edits = st.scene_edits.get(scene.index, {})
                        levels = st.scene_levels.setdefault(scene.index, {})
                        for value in scene.values:
                            levels[value.target_index] = value.level
                            if edits.get(value.target_index) == value.level:
                                del edits[value.target_index]
                        if not edits:
                            st.scene_edits.pop(scene.index, None)
                    st.persist_pending.append(programmed)
                st.busy = ""
            return result

        return runner

    def _persist_backup(self, device: Device, channel: int, state: _DeviceUi) -> None:
        """Save only the payloads of completed operations, in their completion order."""
        if self._persist is None:
            return
        with self._lock:
            pending, state.persist_pending = state.persist_pending, []
        for result in pending:
            try:
                saved = self._persist(
                    device,
                    result.scan,
                    result.assignments,
                    result.scenes,
                    channel,
                    result.gateway,
                )
                if not saved:
                    state.error = S.DALI_PROJECT_NOT_UPDATED
            except Exception as exc:
                state.error = f"{type(exc).__name__}: {exc}"
                if raise_on_refusal.get():
                    raise

    # --- rendering ---------------------------------------------------------

    def render(self, device: Device, connected: bool) -> None:
        key = self._key(device)
        channels = self._channels(device)
        channel = min(self._current_channel(key), channels - 1)
        self._active_channel[key] = channel
        imgui.push_id(f"dali_{self._project_generation}_{key}_{channel}")
        try:
            self._render(device, connected, key, channels, channel)
        finally:
            imgui.pop_id()

    def _render(
        self,
        device: Device,
        connected: bool,
        key: tuple[int, str],
        channels: int,
        channel: int,
    ) -> None:
        with self._lock:
            state = self._state(key, channel)
            busy, progress = state.busy, state.progress
            scan = state.scan
            persist_pending = bool(state.persist_pending)

        app_id = device.app.id if device.app is not None else None
        profile = profile_for(app_id)
        can_persist = self._persist is not None and profile is not None
        if persist_pending and can_persist:
            self._persist_backup(device, channel, state)

        if not connected:
            state.pending = ""  # a question that was open is not asked again later
            imgui.text_disabled(S.DALI_CONNECT_HINT)
            self._render_outcome(state, self._outdated(device, channel, state))
            return

        read_only = profile is not None and profile.read_only
        if read_only:
            imgui.text_wrapped(S.DALI_READ_ONLY)
        elif not can_persist:
            imgui.text_disabled(S.DALI_PROJECT_NOT_UPDATED)

        # Channel selector for multi-bus gateways (a 2x64 has two independent DALI buses).
        if channels > 1:
            imgui.begin_disabled(bool(busy))
            changed, new_channel = combo(
                M.DALI_CHANNEL,
                channel,
                [M.DALI_CHANNEL_N.format(n=i + 1) for i in range(channels)],
            )
            imgui.end_disabled()
            if changed and new_channel != channel:
                self._active_channel[key] = new_channel
                return  # re-render next frame with the newly selected channel's state

        imgui.begin_disabled(bool(busy))
        if imgui.button(M.DALI_SCAN):
            self._start(
                device, "scan", M.DALI_SCAN, lambda c: c.scan(), store_scan=True
            )
        imgui.same_line()
        if imgui.button(M.DALI_READ_TEMPLATES):
            self._start_read_templates(device, channel, state)
        if not read_only:
            self._render_bus_actions(device, channel, state)
        imgui.end_disabled()

        if busy:
            running = S.DALI_RUNNING.format(task=_task_text(busy))
            imgui.text_disabled(f"{running}  ({progress})" if progress else running)
        outdated = self._outdated(device, channel, state)
        self._render_outcome(state, outdated)

        self._render_confirm(device, key)
        if state.templates is not None:
            if state.templates.saved != saved_dali_backup(device, channel):
                # Edited, undone or imported since: the comparison is with the project as it is.
                state.templates = compare_gateway_templates(
                    device, channel, state.templates.gateway
                )
            self._render_templates(state.templates, state.templates_read_at, scan)

        if scan is None:
            imgui.text_disabled(S.DALI_SCAN_HINT)
            return
        if scan.firmware is not None:
            version = ".".join(str(x) for x in scan.firmware)
            imgui.text_disabled(S.DALI_FIRMWARE.format(version=version))
        # Nothing is programmed from an old scan; its edits wait for the next one.
        blocked = bool(busy) or outdated
        self._render_ecg_table(
            device,
            channel,
            scan,
            state,
            busy=bool(busy),
            blocked=blocked,
            read_only=read_only,
        )
        if not read_only:
            self._render_scenes(scan, state, blocked=blocked)

    def _render_outcome(self, state: _DeviceUi, outdated: bool) -> None:
        """Why the last operation did not finish, and what that means for the tables."""
        if state.busy:
            return
        operation = state.operation
        canceled = operation is not None and operation.state is OperationState.CANCELED
        if reason := (
            failure(operation) if canceled else state.error or failure(operation)
        ):
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(reason)
            imgui.pop_style_color()
        warnings: list[str] = []
        if outdated:
            warnings.append(M.DALI_SCAN_OUTDATED)
        if state.lost_edits:
            warnings.append(
                S.DALI_LAMP_EDITS_LOST.format(
                    changes=", ".join(
                        f"#{slot} ({_lost_text(number, group)})"
                        for slot, (number, group) in sorted(state.lost_edits.items())
                    )
                )
            )
        for warning in warnings:
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text_wrapped(warning)
            imgui.pop_style_color()

    def _start_read_templates(
        self, device: Device, channel: int, state: _DeviceUi
    ) -> None:
        """Read the channel's time control and compare it with what the project holds then."""
        read: list[list[Template]] = []

        async def op(commissioner: MdtDaliCommissioner) -> None:
            read.append(await commissioner.read_templates())

        def complete() -> None:
            if not read:  # it failed or was canceled
                return
            current = (
                self._project.find_device_by_node_id(device.node_id)
                if self._project is not None
                else None
            )
            state.templates = compare_gateway_templates(
                current or device, channel, read.pop()
            )
            state.templates_read_at = time.strftime("%H:%M:%S")

        self._start(
            device, "read-templates", M.DALI_READ_TEMPLATES, op, complete=complete
        )

    def _render_templates(
        self, readback: TemplateReadback, read_at: str, scan: DaliBusState | None
    ) -> None:
        imgui.separator()
        imgui.text(f"{S.E64_TIME_CONTROL} ({read_at})")
        slots = (
            {ecg.ets_ecg_index: ecg.slot for ecg in scan.present_ecgs} if scan else {}
        )
        if readback.error:
            imgui.text_colored(status_color("error"), readback.error)
        elif not readback.compared:
            imgui.text_disabled(S.DALI_TEMPLATES_NOT_COMPARED)
        if not readback.templates:
            imgui.text_disabled(M.E64_NO_ENTRIES)
        for entry in readback.templates:
            index = entry.gateway.index
            title = S.DALI_TEMPLATE_NUMBER.format(number=index + 1)
            if name := readback.names.get(index):
                title += f": {name}"
            if entry.project is not None:
                state = S.DALI_TEMPLATE_SAME if entry.same else S.DALI_TEMPLATE_DIFFERS
                title += f" ({state})"
            imgui.push_id(f"template_{index}")
            if collapsing_header(f"{title.replace('##', '')}###template"):
                self._render_template(entry, readback, slots)
            imgui.pop_id()
        imgui.separator()

    def _render_template(
        self,
        entry: TemplateComparison,
        readback: TemplateReadback,
        slots: dict[int, int],
    ) -> None:
        imgui.text_wrapped(_template_settings(entry.gateway, readback, slots))
        if entry.project is not None and (entry.members_differ or entry.options_differ):
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text_wrapped(
                S.DALI_TEMPLATE_IN_PROJECT.format(
                    settings=_template_settings(entry.project, readback, slots)
                )
            )
            imgui.pop_style_color()
        if not entry.commands:
            return
        columns = [
            M.E64_TIME,
            S.E64_FUNCTION,
            S.E64_VALUE,
            S.E64_FADE_TIME,
            S.DALI_COL_WEEKDAYS,
        ]
        if entry.project is not None:
            columns.append(M.E64_STATUS)
        flags = (
            imgui.TableFlags_.borders
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
        )
        table = f"##dali_template_{len(columns)}"
        # Its own height also where it scrolls sideways: such a table would fill the window.
        size = imgui.ImVec2(0.0, text_table_height(len(entry.commands)))
        if not begin_data_table(
            table, len(columns), flags, size, scroll_when_narrow=True
        ):
            return
        for column in columns:
            imgui.table_setup_column(column)
        data_table_headers()
        for text, origin in entry.commands:
            imgui.table_next_row()
            cells = [
                text.time,
                _function_text(text.function),
                _value_text(text),
                text.fade,
                _weekdays_text(text.weekdays),
            ]
            for cell in cells:
                imgui.table_next_column()
                imgui.text(cell)
            if entry.project is not None:
                imgui.table_next_column()
                if origin == "both":
                    imgui.text_disabled(S.DALI_COMMAND_ORIGIN[origin])
                else:
                    imgui.text_colored(
                        status_color("warning"), S.DALI_COMMAND_ORIGIN[origin]
                    )
        imgui.end_table()

    def _render_bus_actions(
        self, device: Device, channel: int, state: _DeviceUi
    ) -> None:
        """The buttons beside the scan, which switch or change the DALI bus."""
        imgui.same_line()
        if imgui.button(M.DALI_ALL_ON):
            self._start(device, "broadcast", M.DALI_ALL_ON, lambda c: c.broadcast(True))
        imgui.same_line()
        if imgui.button(M.DALI_ALL_OFF):
            self._start(
                device, "broadcast", M.DALI_ALL_OFF, lambda c: c.broadcast(False)
            )
        imgui.same_line()
        if imgui.button(M.DALI_NEW_INSTALLATION):
            state.pending = "new"
        imgui.same_line()
        if imgui.button(M.DALI_POST_INSTALLATION):
            state.pending = "post"
        if self._project is None:
            return
        profile = profile_for(device.app.id if device.app is not None else None)
        replaces = profile is not None and profile.supports_replacement
        if replaces and imgui.button(M.E64_BUS_ACTIONS["replace"]):
            state.pending = "replace"
        if saved_dali_backup(device, channel) is not None:
            if replaces:
                same_line_if_fits(button_width(M.DALI_PROGRAM_TEMPLATES))
            if imgui.button(M.DALI_PROGRAM_TEMPLATES):
                self._ask_program_templates(device, channel, state)
            same_line_if_fits(button_width(M.DALI_PROGRAM_SAVED_SCENES))
            if imgui.button(M.DALI_PROGRAM_SAVED_SCENES):
                self._ask_program_saved_scenes(device, channel, state)

    def _ask_program_saved_scenes(
        self, device: Device, channel: int, state: _DeviceUi
    ) -> None:
        """Ask before the saved scenes are programmed, unless they cannot be."""
        state.operation = None
        state.error = ""
        try:
            plan = prepare_saved_scenes(device, channel)
        except Exception as exc:
            state.error = str(exc)
            return
        if not plan.replaced and not plan.emptied:
            state.error = M.DALI_NO_SAVED_SCENES
            return
        state.asked_scenes, state.delete_scenes = plan, False
        state.pending = "saved-scenes"

    def _ask_program_templates(
        self, device: Device, channel: int, state: _DeviceUi
    ) -> None:
        """Ask before the saved time control is programmed, unless it cannot be."""
        state.operation = None
        state.error = ""
        try:
            plan = prepare_time_control(device, channel)
        except Exception as exc:
            state.error = str(exc)
            return
        state.clears_templates = not plan.used
        state.pending = "templates"

    def _install_progress(self, key: tuple[int, str]) -> Callable[[object], None]:
        state = self._state(key, self._current_channel(key))

        def cb(readback: object) -> None:
            found = getattr(readback, "param1", None)
            if found is not None:
                with self._lock:
                    state.progress = S.DALI_FOUND.format(count=found)

        return cb

    def _render_confirm(self, device: Device, key: tuple[int, str]) -> None:
        channel = self._current_channel(key)
        state = self._state(key, channel)
        title = f"{S.DALI_CONFIRM_TITLE}###dali_confirm_{self._project_generation}_{key}_{channel}"
        if closed_by_error(title):
            state.pending = ""
        if state.pending:
            imgui.open_popup(title)
        if begin_dialog(title, width=QUESTION_WIDTH):
            if state.pending == "saved-scenes" and state.asked_scenes is not None:
                ready = _ask_saved_scenes(state, state.asked_scenes)
            else:
                ready = True
                imgui.text_wrapped(_confirm_text(state.pending, state.clears_templates))
            clicked = dialog_buttons(
                S.DALI_CONTINUE, S.DALI_CANCEL, enabled=(ready, True)
            )
            if clicked == 0:
                kind = state.pending
                state.pending = ""
                self._dispatch(device, key, kind)
                imgui.close_current_popup()
            elif clicked == 1:
                state.pending = ""
                imgui.close_current_popup()
            end_dialog()

    def _dispatch(self, device: Device, key: tuple[int, str], kind: str) -> None:
        if kind in ("new", "post"):
            self._start_install(device, key, kind)
        elif kind == "groups":
            self._start_program_groups(device, key)
        elif kind == "scenes":
            self._start_program_scenes(device, key)
        elif kind == "replace":
            self._start_replacement(device, key)
        elif kind == "templates":
            self._start_program_templates(device, key)
        elif kind == "saved-scenes":
            self._start_program_saved_scenes(device, key)

    def _start_program_saved_scenes(self, device: Device, key: tuple[int, str]) -> None:
        """Program the project's scenes the user was asked about; refused when they were edited
        meanwhile."""
        project = self._project
        channel = self._current_channel(key)
        state = self._state(key, channel)
        plan, state.asked_scenes = state.asked_scenes, None
        if project is None or plan is None:
            return
        generation = project.generation
        delete = plan.emptied if state.delete_scenes else []
        programmed = False

        async def op(commissioner: MdtDaliCommissioner) -> None:
            nonlocal programmed
            await plan.program(commissioner, delete)
            programmed = True

        def complete() -> None:
            if not programmed:  # it failed or was canceled
                return
            for scene in plan.sent(delete):
                state.scene_levels[scene.index] = {
                    v.target_index: v.level
                    for v in scene.values
                    if v.target_index < MAX_GROUP
                }
            complete_saved_scenes(project, device, plan, generation, channel, delete)

        self._start(
            device,
            "program-saved-scenes",
            M.DALI_PROGRAM_SAVED_SCENES,
            GuardedDaliOperation(
                project, device, plan.expected, generation, op, channel
            ),
            complete=complete,
        )

    def _start_program_templates(self, device: Device, key: tuple[int, str]) -> None:
        """Program the time control the project has saved, and show what the gateway has then."""
        project = self._project
        if project is None:
            return
        channel = self._current_channel(key)
        state = self._state(key, channel)
        state.operation = None
        read: list[Template] = []
        try:
            plan = prepare_time_control(device, channel)
            if state.clears_templates != (not plan.used):
                # Edited while the question was open: it asked about something else.
                raise ValueError(M.E64_CONFIGURATION_CHANGED)
        except Exception as exc:
            state.error = str(exc)
            return
        generation = project.generation

        def complete() -> None:
            if not read:  # it failed or was canceled
                return
            try:
                complete_time_control(project, device, plan, generation, channel)
            finally:
                current = project.find_device_by_node_id(device.node_id) or device
                state.templates = compare_gateway_templates(current, channel, read)
                state.templates_read_at = time.strftime("%H:%M:%S")

        self._start(
            device,
            "program-templates",
            M.DALI_PROGRAM_TEMPLATES,
            GuardedDaliOperation(
                project, device, plan.expected, generation, plan.program(read), channel
            ),
            complete=complete,
        )

    def _start_replacement(self, device: Device, key: tuple[int, str]) -> None:
        from xknxeditor.app.programming_dali import (
            finish_dali_replacement,
            prepare_dali_replacement,
        )

        project = self._project
        if project is None:
            return
        channel = self._current_channel(key)
        state = self._state(key, channel)
        state.operation = None
        try:
            plan = prepare_dali_replacement(device, channel)
            generation = project.generation
            pending: list[bytes] = []

            async def execute(commissioner: MdtDaliCommissioner) -> DaliBusState:
                scan, data = await plan.execute(commissioner)
                pending.append(data)
                return scan

            def complete() -> None:
                if pending:
                    finish_dali_replacement(
                        project, device, plan, generation, pending.pop()
                    )

            self._start(
                device,
                "replace",
                M.E64_BUS_ACTIONS["replace"],
                GuardedDaliOperation(
                    project, device, plan.expected, generation, execute, channel
                ),
                store_scan=True,
                complete=complete,
            )
        except Exception as exc:
            state.error = str(exc)

    def _start_install(self, device: Device, key: tuple[int, str], kind: str) -> None:
        progress = self._install_progress(key)
        if kind == "new":
            self._start(
                device,
                "new-install",
                M.DALI_NEW_INSTALLATION,
                lambda c: c.new_installation(on_progress=progress),
                store_scan=True,
            )
        else:
            self._start(
                device,
                "post-install",
                M.DALI_POST_INSTALLATION,
                lambda c: c.post_installation(on_progress=progress),
                store_scan=True,
            )

    def _start_program_groups(self, device: Device, key: tuple[int, str]) -> None:
        channel = self._current_channel(key)
        st = self._state(key, channel)
        if st.scan is None or self._outdated(device, channel, st):
            return
        assignments = st.edits.assignments(st.scan)
        if not assignments:
            return
        self._start(
            device,
            "program-groups",
            M.DALI_PROGRAM_ASSIGNMENT,
            lambda c: c.commission(assignments),
            assignments=assignments,
        )

    def _start_program_scenes(self, device: Device, key: tuple[int, str]) -> None:
        channel = self._current_channel(key)
        st = self._state(key, channel)
        if st.scan is None or self._outdated(device, channel, st):
            return
        scenes = _scenes_from(st.scene_edits, _groups_in_use(st.scan, st.edits.groups))
        if not scenes:
            return
        self._start(
            device,
            "program-scenes",
            M.DALI_PROGRAM_SCENES,
            lambda c: c.write_scenes(scenes, levels_only=True),
            scenes=scenes,
        )

    def _planned(
        self, device: Device, channel: int, state: _DeviceUi
    ) -> dict[int, PlannedEcg]:
        """The project's ECGs of the channel, read again only after the project was changed."""
        project = self._project
        now = (project.generation, project.revision) if project is not None else (0, 0)
        if state.planned_from != now:
            state.planned = planned_ecgs(device, channel)
            state.planned_from = now
        return state.planned

    def _render_ecg_table(
        self,
        device: Device,
        channel: int,
        scan: DaliBusState,
        state: _DeviceUi,
        *,
        busy: bool,
        blocked: bool,
        read_only: bool,
    ) -> None:
        present = scan.present_ecgs
        imgui.text_disabled(
            S.DALI_ECGS_PRESENT(len(present)).format(count=len(present))
        )
        if not read_only:
            imgui.push_style_color(
                imgui.Col_.text, imgui.get_style_color_vec4(imgui.Col_.text_disabled)
            )
            imgui.text_wrapped(S.DALI_ECG_NUMBER_HINT)
            imgui.pop_style_color()
        flags = (
            imgui.TableFlags_.borders
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.reorderable
        )
        size = imgui.ImVec2(0.0, 0.0)  # the rest of the window
        if state.templates is not None:
            # Below the time control little or nothing of it may be left.
            size.y = max(
                imgui.get_content_region_avail().y,
                min(text_table_height(len(present)), px(240.0)),
            )
        if not begin_data_table("##dali_ecgs", 7, flags, size):
            return
        imgui.table_setup_column("#", imgui.TableColumnFlags_.width_fixed, px(40.0))
        table = internal.get_current_table()
        sideways = bool(table.flags & imgui.TableFlags_.scroll_x)
        # The names of the project's ECGs need more room than the other columns.
        if sideways:
            imgui.table_setup_column(S.DALI_COL_ECG_NUMBER)
        else:
            stretch = imgui.TableColumnFlags_.width_stretch
            imgui.table_setup_column(S.DALI_COL_ECG_NUMBER, stretch, 2.0)
        for col in (
            M.DALI_COL_GROUP,
            S.DALI_COL_TYPE,
            S.DALI_COL_LONG_ADDRESS,
            S.DALI_COL_ALARM,
            "",
        ):
            imgui.table_setup_column(col)
        data_table_headers()
        items = _ecg_items(self._planned(device, channel, state), scan)
        # A table that scrolls sideways makes the column as wide as this, else it is the column's.
        width = px(220.0) if sideways else -imgui.FLT_MIN
        # Read once: a choice may move two lamps, the other one shows it in the next frame.
        places = state.edits.places(scan)
        for ecg in present:
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.text(str(ecg.slot))
            imgui.table_next_column()
            number, effective = places[ecg.slot]
            item = number + 1 if number < MAX_ECG else 0
            if read_only:
                imgui.text(items[item])
            else:
                imgui.set_next_item_width(width)
                changed, picked = combo(f"##ecg{ecg.slot}", item, items)
                if changed:
                    chosen = picked - 1 if picked else SHORT_ADDR_UNASSIGNED
                    state.edits.assign(scan, {ecg.slot: chosen}, state.planned)
            imgui.table_next_column()
            if read_only:
                imgui.text(_group_items()[_group_to_combo(effective)])
            else:
                imgui.set_next_item_width(px(110.0))
                changed, picked = combo(
                    f"##grp{ecg.slot}", _group_to_combo(effective), _group_items()
                )
                if changed:
                    state.edits.groups[ecg.slot] = _combo_to_group(picked)
            imgui.table_next_column()
            imgui.text(str(ecg.ecg_type))
            imgui.table_next_column()
            imgui.text(f"{ecg.long_address:06X}")
            imgui.table_next_column()
            imgui.text("!" if ecg.alarm else "")
            if read_only:
                continue
            imgui.table_next_column()
            imgui.begin_disabled(busy)
            if imgui.button(f"{M.DALI_BLINK}##blink{ecg.slot}"):
                self._start(
                    device,
                    "blink",
                    M.DALI_BLINK,
                    _blink(ecg.slot, True),
                )
            imgui.same_line()
            if imgui.button(f"{M.DALI_STOP}##stop{ecg.slot}"):
                self._start(
                    device,
                    "blink-stop",
                    M.DALI_STOP,
                    _blink(ecg.slot, False),
                )
            imgui.end_disabled()
        imgui.end_table()
        if read_only:
            return

        changed = bool(state.edits.assignments(scan))
        imgui.begin_disabled(blocked or not changed)
        if imgui.button(M.DALI_PROGRAM_ASSIGNMENT):
            state.pending = "groups"
        imgui.end_disabled()

    def _render_scenes(
        self, scan: DaliBusState, state: _DeviceUi, *, blocked: bool
    ) -> None:
        groups_in_use = _groups_in_use(scan, state.edits.groups)
        imgui.separator()
        imgui.text(M.DALI_SCENES)
        hidden = {
            group
            for levels in state.scene_edits.values()
            for group in levels
            if group not in groups_in_use
        }
        if hidden:
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text_wrapped(
                S.DALI_SCENE_LEVELS_HIDDEN.format(
                    groups=", ".join(
                        S.DALI_GROUP_NUMBER.format(number=group)
                        for group in sorted(hidden)
                    )
                )
            )
            imgui.pop_style_color()
        if not groups_in_use:
            imgui.text_disabled(S.DALI_SCENES_HINT)
            return
        imgui.set_next_item_width(px(160.0))
        _, state.scene_sel = combo(
            f"{S.DALI_SCENE}##dali_scene_sel",
            state.scene_sel,
            [S.DALI_SCENE_NUMBER.format(number=i + 1) for i in range(MAX_SCENES)],
        )
        imgui.push_style_color(
            imgui.Col_.text, imgui.get_style_color_vec4(imgui.Col_.text_disabled)
        )
        imgui.text_wrapped(S.DALI_SCENE_LEVELS_HINT)
        imgui.pop_style_color()
        levels = state.scene_edits.setdefault(state.scene_sel, {})
        known = state.scene_levels.get(state.scene_sel, {})
        for group in groups_in_use:
            # Without the tick a level of 0 (off) could not be told from one nobody set.
            level = levels.get(group, known.get(group, 0))
            ticked, program = checkbox(f"##set{group}", group in levels, centred=True)
            if ticked and program:
                levels[group] = level
            elif ticked:
                del levels[group]
            imgui.same_line()
            imgui.set_next_item_width(px(120.0))
            changed, value = imgui.input_int(
                f"{S.DALI_GROUP_NUMBER.format(number=group)}##scn{group}",
                level,
            )
            if changed:
                levels[group] = max(0, min(_MAX_LEVEL, value))

        planned = _scenes_from(state.scene_edits, groups_in_use)
        imgui.begin_disabled(blocked or not planned)
        if imgui.button(M.DALI_PROGRAM_SCENES):
            state.pending = "scenes"
        imgui.end_disabled()


def _function_text(function: str) -> str:
    """A template command's function as Plugin Config names it."""
    texts = {
        "CallScene": M.E64_CALL_SCENE,
        "CallEffect": S.E64_CALL_EFFECT,
        "SetValue": M.E64_BRIGHTNESS,
        "SetMinValue": S.E64_MIN_BRIGHTNESS,
        "SetMaxValue": S.E64_MAX_BRIGHTNESS,
        "SetMaxOnValue": S.E64_SWITCH_ON_LIMIT,
        "ColourTemp": M.E64_COLOR_TEMPERATURE,
    }
    return texts.get(function, function.removeprefix("Colour"))


def _value_text(text: CommandText) -> str:
    """A template command's value with its unit; scenes and effects are counted from 1."""
    if text.function.startswith("Set"):
        return f"{text.value} %"
    if text.function == "ColourTemp":
        return f"{text.value} K"
    if text.function in ("CallScene", "CallEffect"):
        number, _, action = text.value.partition(" ")
        words = {"start": S.E64_START, "stop": M.DALI_STOP}
        return f"{int(number) + 1} {words.get(action, '')}".rstrip()
    return text.value


def _weekdays_text(mask: int) -> str:
    """The days of ``mask`` (bit 0 = Monday)."""
    days = list(S.E64_WEEKDAYS.values())
    if mask & 127 == 127:
        return f"{days[0]}-{days[-1]}"
    return " ".join(day for bit, day in enumerate(days) if mask & (1 << bit))


def _template_settings(
    template: Template, readback: TemplateReadback, slots: dict[int, int]
) -> str:
    """The members, mode and options of ``template`` in one line. ``slots`` gives the row in the
    table of the scan ("#") of an ECG number, which is another number."""

    def named(text: str, name: str | None) -> str:
        return f"{text} ({name})" if name else text

    parts = [
        *(
            named(
                S.DALI_GROUP_NUMBER.format(number=group),
                readback.group_names.get(group),
            )
            for group in sorted(template.groups)
        ),
        *(
            named(
                f"{M.E64_ECG} {ecg + 1}" + (f" #{slots[ecg]}" if ecg in slots else ""),
                readback.ecg_names.get(ecg),
            )
            for ecg in sorted(template.ecgs)
        ),
    ]
    text = f"{S.E64_TEMPLATE_MEMBERS}: {', '.join(parts) or '-'}"
    if template.commands:  # the gateway keeps the mode and options with the commands
        modes = {0: S.E64_OFF, 1: S.E64_ACTIVE, 2: S.E64_CONTROLLED}
        text += f". {S.E64_MODE}: {modes.get(template.mode, str(template.mode))}"
        if template.overwritable:
            text += f", {S.E64_MANUAL_OVERRIDE}"
        if template.reset_on_midnight:
            text += f", {S.E64_MIDNIGHT_RESET}"
    return text


def _ask_saved_scenes(state: _DeviceUi, plan: PreparedScenes) -> bool:
    """The question before the project's scenes are programmed, with the scenes it is about.
    Returns whether there is something to program."""

    def named(indexes: list[int]) -> str:
        return ", ".join(
            f"{index + 1} ({name})" if (name := plan.name(index)) else str(index + 1)
            for index in indexes
        )

    text = S.DALI_CONFIRM_SAVED_SCENES
    if plan.replaced:
        text += "\n" + S.DALI_SCENES_REPLACED.format(scenes=named(plan.replaced))
    imgui.text_wrapped(text)
    if plan.emptied:
        label = S.DALI_DELETE_EMPTY_SCENES.format(scenes=named(plan.emptied))
        _, state.delete_scenes = wrapped_checkbox(
            f"{label.replace('##', '')}##delete_scenes", state.delete_scenes
        )
    return bool(plan.replaced) or state.delete_scenes


def _confirm_text(kind: str, clears_templates: bool = False) -> str:
    """What confirming the pending ``kind`` of programming does."""
    texts = {
        "new": S.DALI_CONFIRM_NEW,
        "post": f"{S.DALI_CONFIRM_POST_POWER}\n{S.DALI_CONFIRM_POST}",
        "groups": S.DALI_CONFIRM_ASSIGNMENT,
        "scenes": S.DALI_CONFIRM_SCENES,
        "replace": S.E64_REPLACE_CONFIRM,
        "templates": S.DALI_CONFIRM_CLEAR_TEMPLATES
        if clears_templates
        else S.DALI_CONFIRM_TEMPLATES,
    }
    return texts.get(kind, "")
