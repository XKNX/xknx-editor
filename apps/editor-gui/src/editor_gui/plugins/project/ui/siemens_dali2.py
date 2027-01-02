"""Discovery and physical commissioning of Siemens DALI-2 lines."""

from __future__ import annotations

import dataclasses
import functools
import threading
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.number_field import number_field
from editor_gui.widgets.tables import begin_data_table, data_table_headers
from xknxeditor.app.dali_lamps import LampNumbers
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.project.failure_text import failure
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.operation_text import not_done
from xknxeditor.app.plugins.project.program_queue import QueueItem
from xknxeditor.app.programming_siemens_dali2 import (
    Action,
    GuardedOperation,
    IdentificationControl,
    IdentificationSession,
    Operation,
    Result,
    Target,
    inventory_number,
    prepare_operation,
    with_lamp_numbers,
)
from xknxeditor.app.siemens_dali2_assignments import (
    AssignmentAction,
    EcgAssignment,
    SavedAssignments,
    SavedFor,
    SensorAssignment,
    SensorKind,
    SiemensDali2LineAssignments,
    channel_label,
    has_random_address,
    sensor_kind_for_instance_type,
)
from xknxeditor.dali.siemens_dali2 import (
    ColorTemperatureState,
    GearState,
    Programmer,
    RgbwState,
    Scan,
    line_count,
    supports_color_commands,
    uses_legacy_identification,
)

# Device, operation, its name, called once it has ended, whether it writes. Returns its entry in
# the queue, which tells how it ended, None when the device is gone.
Runner = Callable[
    [Device, Callable[[Programmer], Awaitable[object]], str, Callable[[], None], bool],
    QueueItem | None,
]

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import ProjectService


@dataclass
class _State:
    line: int = 0
    sensors: bool = False
    # None while what is typed is no short address, which ``typed_numbers`` keeps then.
    address: int | None = 0
    target: int | None = 0
    typed_numbers: dict[str, str] = field(default_factory=dict[str, str])
    busy: bool = False
    error: str = ""
    run: int = 0
    # The queue's entry of the last operation, until how it ended was looked at.
    operation: QueueItem | None = None
    duration: float = 15
    level: int = 0
    kelvin: int = 4000
    rgbw: tuple[int, int, int, int] = (0, 0, 0, 0)
    colors: dict[tuple[int, int, str], ColorTemperatureState | RgbwState] = field(
        default_factory=dict[tuple[int, int, str], ColorTemperatureState | RgbwState]
    )
    gear_states: dict[tuple[int, int], GearState] = field(
        default_factory=dict[tuple[int, int], GearState]
    )
    session: tuple[Target, IdentificationSession] | None = None
    scans: dict[tuple[int, bool], Scan | None] = field(
        default_factory=dict[tuple[int, bool], Scan | None]
    )
    # Which addresses of the DALI devices (LampNumbers) each of the scans is for.
    versions: dict[tuple[int, bool], int] = field(
        default_factory=dict[tuple[int, bool], int]
    )
    # The scans dropped as the devices may have other addresses now.
    outdated: set[tuple[int, bool]] = field(default_factory=set[tuple[int, bool]])
    # What the user is asked about before it is sent.
    question: Operation | None = None
    assign_error: str = ""
    assign_channel: int = 1
    assign_instance: tuple[int, int] | None = None
    assignments_cache: tuple[int, int, int, int, SiemensDali2LineAssignments] | None = (
        None
    )


@dataclass(frozen=True)
class _SensorCandidate:
    short_address: int
    instance_number: int
    kind: SensorKind
    random_address: int
    resolution: int | None


@dataclass
class SiemensDali2Panel:
    """One panel per project; each device keeps its own inventory and selection."""

    _run: Runner
    _generation: Callable[[], int] = lambda: 0
    _project_generation: int | None = None
    _identification: IdentificationControl = field(
        default_factory=IdentificationControl
    )
    _project: ProjectService | None = None
    _states: dict[tuple[int, str, str], _State] = field(
        default_factory=dict[tuple[int, str, str], _State]
    )
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _own_lamps: LampNumbers = field(default_factory=LampNumbers)

    @property
    def _lamps(self) -> LampNumbers:
        return self._own_lamps if self._project is None else self._project.dali_lamps

    def _state(self, device: Device) -> _State:
        generation = self._generation()
        if generation != self._project_generation:
            self._states.clear()
            self._project_generation = generation
        return self._states.setdefault(
            (
                device.node_id,
                device.app.id if device.app else "",
                device.individual_address,
            ),
            _State(),
        )

    def _ended(self, state: _State, run: int) -> None:
        with self._lock:
            if state.run == run:
                state.busy = False
                if state.session is not None:
                    self._identification.finish(*state.session)
                    state.session = None

    def _drop_outdated(self, device: Device, state: _State) -> None:
        """Drop each list whose DALI devices may have got other addresses since it was read, also
        through MCP, and a question about one of them. While the tab's own operation runs, nothing
        can be started from the list, so it stays."""
        if state.busy:
            return
        for key, version in [*state.versions.items()]:
            number = inventory_number(*key)
            if self._lamps.version(device.node_id, number) == version:
                continue
            del state.versions[key]
            if state.scans.pop(key, None) is not None:
                state.outdated.add(key)
            asked = state.question
            if asked is not None and asked.addressed and asked.inventory == number:
                state.question = None

    @staticmethod
    def _prepare(
        device: Device, state: _State, action: Action, *, set_color: bool = False
    ) -> Operation:
        """``action`` for what is selected; a ``ValueError`` when that is not possible."""
        scan = state.scans.get((state.line, state.sensors))
        selected = (
            next((d for d in scan.devices if d.short_address == state.address), None)
            if scan
            else None
        )
        return prepare_operation(
            device.app.id if device.app else None,
            action,
            line=state.line,
            sensors=state.sensors,
            # No short address is refused with the range, as one out of range.
            address=-1 if state.address is None else state.address,
            new_address=-1 if state.target is None else state.target,
            random_address=selected.random_address if selected else 0,
            duration=state.duration,
            level=state.level,
            kelvin=state.kelvin if set_color and action == "temperature" else None,
            rgbw=state.rgbw if set_color and action == "rgbw" else None,
            timeout=15 if action not in ("read", "discover", "address") else 300,
        )

    def _ask(self, device: Device, action: Action) -> None:
        """Ask before ``action``, which undo cannot take back; one that is not possible is
        refused without a question."""
        with self._lock:
            state = self._state(device)
            if state.busy:
                return
            try:
                state.question = self._prepare(device, state, action)
                state.error = ""
            except ValueError as exc:
                state.error = str(exc)

    def _confirm(self, device: Device, state: _State, connected: bool) -> None:
        title = f"{S.DALI_CONFIRM_TITLE}###siemens_dali2_confirm"
        with self._lock:
            if closed_by_error(title):
                state.question = None
            asked = state.question
        if asked is not None:
            imgui.open_popup(title)
        if begin_dialog(title, width=QUESTION_WIDTH):
            if asked is None:
                # What was asked about is out of date.
                imgui.close_current_popup()
                end_dialog()
                return
            imgui.text_wrapped(
                S.SIEMENS_DALI2_CONFIRM_SCAN
                if asked.action == "discover"
                else S.SIEMENS_DALI2_CONFIRM_ADDRESS.format(
                    old=asked.address, new=asked.new_address
                )
            )
            clicked = dialog_buttons(
                S.DALI_CONTINUE, S.DALI_CANCEL, enabled=(connected, True)
            )
            if clicked is not None:
                state.question = None
                if clicked == 0:
                    self._start(
                        device,
                        asked.action,
                        M.DALI_SCAN
                        if asked.action == "discover"
                        else M.E64_SHORT_ADDRESS,
                        confirmed=asked,
                    )
                imgui.close_current_popup()
            end_dialog()

    def _start(
        self,
        device: Device,
        action: Action,
        label: str,
        *,
        set_color: bool = False,
        confirmed: Operation | None = None,
    ) -> None:
        """Queue ``action`` for what is selected, or ``confirmed``, what the user said yes to."""
        with self._lock:
            state = self._state(device)
            target = (
                self._generation(),
                device.node_id,
                device.app.id if device.app else "",
                device.individual_address,
                state.line,
                state.sensors,
            )
            if action == "stop" and self._identification.stop(target) is not None:
                return
            if state.busy:
                return
            try:
                operation = confirmed or self._prepare(
                    device, state, action, set_color=set_color
                )
                if operation.legacy and action == "blink":
                    session = self._identification.start(target)
                    state.session = (target, session)
                    operation = dataclasses.replace(operation, session=session)
            except ValueError as exc:
                state.error = str(exc)
                return
            # What the user acts on was listed for these addresses.
            lamps = self._lamps
            numbered = with_lamp_numbers(
                lamps,
                device.node_id,
                operation,
                state.versions.get(
                    (operation.line, operation.sensors),
                    lamps.version(device.node_id, operation.inventory),
                ),
            )
            state.busy = True
            state.error = ""
            state.operation = None
            if not state.sensors and action not in ("read", "discover"):
                state.gear_states.pop((operation.line, operation.address), None)
                state.colors = {
                    key: row
                    for key, row in state.colors.items()
                    if key[:2] != (operation.line, operation.address)
                    or (
                        action in ("temperature", "rgbw")
                        and not set_color
                        and key[2] != action
                    )
                }
            state.run += 1
            run = state.run

        async def execute(programmer: Programmer) -> Result:
            error: BaseException | None = None
            if operation.session is not None:
                operation.session.started.set()
            try:
                result, version = await numbered(programmer)
                with self._lock:
                    self._store(state, operation, result, version)
                return result
            except BaseException as exc:
                error = exc
                with self._lock:
                    state.error = str(exc)
                raise
            finally:
                if state.session is not None:
                    self._identification.finish(*state.session, error)

        try:
            state.operation = self._run(
                device,
                GuardedOperation(self._project, target, execute, operation.identifies)
                if self._project
                else execute,
                label,
                functools.partial(self._ended, state, run),
                operation.writes,
            )
        except Exception as exc:
            with self._lock:
                state.error = failure(exc)
                state.busy = False
                if state.session is not None:
                    self._identification.finish(*state.session, exc)
                    state.session = None

    @staticmethod
    def _store(
        state: _State, operation: Operation, result: Result, version: int = 0
    ) -> None:
        if operation.action in ("read", "discover", "address"):
            if result is not None and not isinstance(result, Scan):
                raise ValueError("Invalid DALI-2 inventory response")
            key = (operation.line, operation.sensors)
            state.scans[key] = result
            state.versions[key] = version
            state.outdated.discard(key)
            if not operation.sensors:
                state.gear_states = {
                    key: row
                    for key, row in state.gear_states.items()
                    if key[0] != operation.line
                }
                state.colors = {
                    key: row
                    for key, row in state.colors.items()
                    if key[0] != operation.line
                }
            if operation.action == "address":
                if state.address == operation.address:
                    # Follow the device, unless another one was selected meanwhile.
                    state.address = operation.new_address
                if (
                    operation.sensors
                    and state.assign_instance is not None
                    and state.assign_instance[0] == operation.address
                ):
                    state.assign_instance = (
                        operation.new_address,
                        state.assign_instance[1],
                    )
        elif isinstance(result, GearState):
            state.gear_states[(operation.line, operation.address)] = result
        elif isinstance(result, (ColorTemperatureState, RgbwState)):
            state.colors[(operation.line, operation.address, operation.action)] = result

    def render(self, device: Device, connected: bool) -> None:
        count = line_count(device.app.id if device.app else None)
        if not count:
            return
        with self._lock:
            state = self._state(device)
            if state.operation is not None and state.operation.ended_at is not None:
                state.error = not_done(state.operation, state.error)
                state.operation = None
            self._drop_outdated(device, state)
            busy, error = state.busy, state.error
        shown = (state.line, state.sensors)
        imgui.push_id(f"siemens_dali2_{self._project_generation}_{device.node_id}")
        try:
            imgui.begin_disabled(busy)
            if count > 1:
                _, state.line = combo(
                    M.DALI_CHANNEL,
                    state.line,
                    [M.DALI_CHANNEL_N.format(n=n + 1) for n in range(count)],
                )
            _, kind = combo(
                S.E64_DEVICE, int(state.sensors), [M.E64_ECG, M.E64_INPUT_DEVICES]
            )
            state.sensors = bool(kind)
            if (state.line, state.sensors) != shown:
                state.error = error = ""
                state.assign_error = ""
            imgui.begin_disabled(not connected)
            if imgui.button(M.E64_BUS_ACTIONS["read"]):
                self._start(device, "read", M.E64_BUS_ACTIONS["read"])
            same_line_if_fits(button_width(f"{M.DALI_SCAN}…"))
            if imgui.button(f"{M.DALI_SCAN}…"):
                self._ask(device, "discover")
            imgui.end_disabled()
            imgui.end_disabled()
            if not connected:
                imgui.text_disabled(S.SIEMENS_DALI_CONNECT_FIRST)
            if error:
                imgui.text_colored(status_color("error"), error)
            if busy and state.session is not None and imgui.button(M.DALI_STOP):
                self._start(device, "stop", M.DALI_STOP)
            self._confirm(device, state, connected)
            with self._lock:
                scan = state.scans.get((state.line, state.sensors))
                outdated = (state.line, state.sensors) in state.outdated
            if outdated and error != M.SIEMENS_DALI2_OUTDATED:
                imgui.push_style_color(imgui.Col_.text, status_color("warning"))
                imgui.text_wrapped(M.SIEMENS_DALI2_OUTDATED)
                imgui.pop_style_color()
            assignments = self._assignments(device, state)
            if scan is None:
                imgui.text_disabled(S.SIEMENS_DALI2_NO_SCAN)
                self._render_assignments(device, state, assignments, None)
                return
            self._table(state, scan, assignments)
            imgui.begin_disabled(busy or not connected or not scan.devices)
            state.address = number_field(
                S.E64_ADDRESS, state.address, 0, 63, state.typed_numbers, "address"
            )
            identify_actions: tuple[tuple[Action, str], ...] = (
                ("blink", M.DALI_BLINK),
                ("stop", M.DALI_STOP),
                ("on", M.DALI_SWITCH_ON),
                ("off", M.DALI_SWITCH_OFF),
            )
            legacy = uses_legacy_identification(device.app.id if device.app else None)
            if legacy:
                _, state.duration = imgui.input_float(
                    f"{S.E64_DURATION} (s)", state.duration
                )
            for index, (action, label) in enumerate(identify_actions):
                if legacy and state.sensors and action in ("on", "off"):
                    continue
                if index:
                    same_line_if_fits(button_width(label))
                if imgui.button(label):
                    self._start(device, action, label)
            state.target = number_field(
                M.E64_SHORT_ADDRESS, state.target, 0, 63, state.typed_numbers, "target"
            )
            if imgui.button(f"{S.E64_APPLY}…"):
                self._ask(device, "address")
            if not state.sensors:
                imgui.separator_text(S.E64_TEST)
                if imgui.button(M.E64_STATUS):
                    self._start(device, "status", M.E64_STATUS)
                _, state.level = imgui.input_int(
                    f"{M.E64_BRIGHTNESS} (DALI 0..254)", state.level
                )
                if imgui.button(S.E64_TEST):
                    self._start(device, "level", S.E64_TEST)
                with self._lock:
                    current = (
                        None
                        if state.address is None
                        else state.gear_states.get((state.line, state.address))
                    )
                if current is not None:
                    status = (
                        f"0x{current.status:02X}" if current.status is not None else "?"
                    )
                    level = str(current.level) if current.level is not None else "?"
                    imgui.text_unformatted(
                        f"{M.E64_STATUS}: {status}   {M.E64_BRIGHTNESS}: {level}"
                    )
                    if current.status is not None and current.status & 3:
                        failed = [
                            label
                            for bit, label in ((1, M.E64_ECG), (2, S.E64_LAMPS))
                            if current.status & bit
                        ]
                        imgui.text_colored(
                            status_color("error"),
                            f"{S.E64_ERRORS}: {', '.join(failed)}",
                        )
                if supports_color_commands(device.app.id if device.app else None):
                    self._colors(device, state)
            imgui.end_disabled()
            self._render_assignments(device, state, assignments, scan)
        finally:
            imgui.pop_id()

    def _colors(self, device: Device, state: _State) -> None:
        imgui.separator_text(M.E64_COLOR)
        actions: tuple[tuple[Action, str], ...] = (
            ("temperature", M.E64_COLOR_TEMPERATURE),
            ("rgbw", "RGBW"),
        )
        for action, label in actions:
            imgui.push_id(action)
            try:
                if action == "temperature":
                    _, state.kelvin = imgui.input_int(f"{label} (K)", state.kelvin)
                else:
                    _, channels = imgui.input_int4("RGBW (0..255)", list(state.rgbw))
                    state.rgbw = (channels[0], channels[1], channels[2], channels[3])
                if imgui.button(M.E64_BUS_ACTIONS["read"]):
                    self._start(device, action, label)
                same_line_if_fits(button_width(S.E64_TEST))
                if imgui.button(S.E64_TEST):
                    self._start(device, action, label, set_color=True)
                with self._lock:
                    current = (
                        None
                        if state.address is None
                        else state.colors.get((state.line, state.address, action))
                    )
                if isinstance(current, ColorTemperatureState):
                    imgui.text_unformatted(
                        f"{M.E64_STATUS}: {current.kelvin if current.kelvin is not None else '?'} K"
                    )
                elif isinstance(current, RgbwState):
                    imgui.text_unformatted(
                        f"{M.E64_STATUS}: {current.red}, {current.green}, {current.blue}, {current.white}"
                    )
            finally:
                imgui.pop_id()

    def _assignments(
        self, device: Device, state: _State
    ) -> SiemensDali2LineAssignments | None:
        project = self._project
        if project is None or getattr(device, "dynamic_ui", None) is None:
            return None
        key = (project.generation, project.revision, device.node_id, state.line)
        cached = state.assignments_cache
        if cached is not None and cached[:4] == key:
            return cached[4]
        try:
            result = project.siemens_dali2_assignments(device, state.line)
        except ValueError:
            return None
        state.assignments_cache = (*key, result)
        return result

    def _edit_assignment(
        self,
        device: Device,
        state: _State,
        action: AssignmentAction,
        *,
        short_address: int,
        channel: int | None = None,
        random_address: int | None = None,
        kind: SensorKind | None = None,
        instance_number: int | None = None,
        resolution: int | None = None,
    ) -> None:
        project = self._project
        if project is None:
            return
        try:
            updated = project.edit_siemens_dali2_assignment(
                device,
                action,
                line=state.line,
                short_address=short_address,
                channel=channel,
                random_address=random_address,
                kind=kind,
                instance_number=instance_number,
                resolution=resolution,
            )
        except ValueError as exc:
            state.assign_error = str(exc)
            return
        state.assign_error = ""
        state.assignments_cache = (
            project.generation,
            project.revision,
            device.node_id,
            state.line,
            updated,
        )

    @staticmethod
    def _sensor_kind_label(kind: SensorKind) -> str:
        types = M.GIRA_DALI_INSTANCE_TYPES
        if kind == "brightness":
            return types[4]
        if kind == "presence":
            return types[3]
        return types[1]

    @staticmethod
    def _format_channel(
        assignments: SiemensDali2LineAssignments,
        kind: SensorKind | Literal["ecg"],
        channel: int | None,
        channel_idx: int,
    ) -> str:
        if channel is None:
            return f"#{channel_idx}"
        for info in assignments.channels.get(kind, ()):
            if info.channel == channel:
                return info.display()
        return channel_label(assignments.line, kind, channel)

    @staticmethod
    def _saved_text(
        assignments: SiemensDali2LineAssignments,
        saved: SavedFor[EcgAssignment] | SavedFor[SensorAssignment],
        *,
        instances: bool = False,
    ) -> str:
        """The channels saved for a DALI device, which say so when the project has it at another
        short address, or another device at this one. ``instances``: with the instance of each."""

        def channels(items: Iterable[EcgAssignment | SensorAssignment]) -> str:
            texts: list[str] = []
            for item in items:
                sensor = isinstance(item, SensorAssignment)
                text = SiemensDali2Panel._format_channel(
                    assignments,
                    item.kind if sensor else "ecg",
                    item.channel,
                    item.channel_idx,
                )
                texts.append(
                    f"{item.instance_number}: {text}" if sensor and instances else text
                )
            return ", ".join(texts)

        parts = [channels(saved.here)] if saved.here else []
        # Each short address once, however many instances are saved for it.
        for address in dict.fromkeys(item.short_address for item in saved.moved):
            moved = [item for item in saved.moved if item.short_address == address]
            parts.append(
                S.SIEMENS_DALI2_MOVED.format(
                    channel=channels(moved), short_address=address
                )
            )
        for random in dict.fromkeys(item.random_address for item in saved.other):
            parts.append(S.SIEMENS_DALI2_OTHER_DEVICE.format(address=f"{random:06X}"))
        return ", ".join(parts)

    @staticmethod
    def _unassign_hint(
        saved: SavedFor[EcgAssignment] | SavedFor[SensorAssignment],
    ) -> None:
        """Say which assignment the button takes away when it is not simply the device's."""
        item = saved.to_unassign
        if item is None or saved.here:
            return
        imgui.push_style_color(imgui.Col_.text, status_color("warning"))
        imgui.text_wrapped(
            S.SIEMENS_DALI2_UNASSIGN_HINT.format(
                short_address=item.short_address, address=f"{item.random_address:06X}"
            )
        )
        imgui.pop_style_color()

    @staticmethod
    def _found(scan: Scan | None) -> dict[int, int]:
        """The random address of each DALI device of the scan, by its short address."""
        if scan is None:
            return {}
        return {found.short_address: found.random_address for found in scan.devices}

    def _render_assignments(
        self,
        device: Device,
        state: _State,
        assignments: SiemensDali2LineAssignments | None,
        scan: Scan | None,
    ) -> None:
        if assignments is None:
            return
        imgui.separator_text(S.SIEMENS_DALI2_ASSIGNMENTS)
        if not assignments.writable:
            if assignments.writable_reason:
                imgui.push_style_color(imgui.Col_.text, status_color("warning"))
                imgui.text_wrapped(assignments.writable_reason)
                imgui.pop_style_color()
            if state.sensors:
                self._sensor_assignments_table(state, assignments, selectable=False)
            else:
                self._ecg_assignments_table(state, assignments, selectable=False)
            return
        if state.assign_error:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(state.assign_error)
            imgui.pop_style_color()
        if state.sensors:
            self._render_sensor_assignments(device, state, assignments, scan)
        else:
            self._render_ecg_assignments(device, state, assignments, scan)

    def _ecg_assignments_table(
        self,
        state: _State,
        assignments: SiemensDali2LineAssignments,
        *,
        selectable: bool,
    ) -> None:
        if not assignments.ecgs:
            imgui.text_disabled(S.SIEMENS_DALI2_NO_ASSIGNMENTS)
            return
        flags = (
            imgui.TableFlags_.borders
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.scroll_y
        )
        height = min(
            imgui.get_text_line_height_with_spacing() * (len(assignments.ecgs) + 2),
            imgui.get_text_line_height_with_spacing() * 8,
        )
        if not begin_data_table(
            "siemens_dali2_ecg_assign", 3, flags, imgui.ImVec2(0, height)
        ):
            return
        for label in (
            M.DALI_CHANNEL,
            S.SIEMENS_DALI_COL_SHORT_ADDRESS,
            S.SIEMENS_DALI_COL_RANDOM,
        ):
            imgui.table_setup_column(label)
        data_table_headers()
        for item in assignments.ecgs:
            imgui.table_next_row()
            imgui.table_next_column()
            ch_text = self._format_channel(
                assignments, "ecg", item.channel, item.channel_idx
            )
            if selectable:
                selected = state.address == item.short_address
                if imgui.selectable(f"{ch_text}##ecg_{item.slot}", selected)[0]:
                    state.address = item.short_address
                    if item.channel is not None:
                        state.assign_channel = item.channel
                    state.assign_error = ""
            else:
                imgui.text_unformatted(ch_text)
            imgui.table_next_column()
            imgui.text_unformatted(str(item.short_address))
            imgui.table_next_column()
            imgui.text_unformatted(f"{item.random_address:06X}")
        imgui.end_table()

    def _render_ecg_assignments(
        self,
        device: Device,
        state: _State,
        assignments: SiemensDali2LineAssignments,
        scan: Scan | None,
    ) -> None:
        self._ecg_assignments_table(state, assignments, selectable=True)
        saved = SavedAssignments(assignments.ecgs, self._found(scan))
        candidates: dict[int, int] = {}
        if scan is not None:
            for found in scan.devices:
                if has_random_address(found.random_address):
                    candidates[found.short_address] = found.random_address
        for item in assignments.ecgs:
            candidates.setdefault(item.short_address, item.random_address)
        ordered = sorted(candidates.items())
        if not ordered:
            imgui.text_disabled(S.SIEMENS_DALI2_SCAN_TO_ASSIGN)
            return
        index = next(
            (idx for idx, (sa, _) in enumerate(ordered) if sa == state.address), -1
        )
        labels: list[str] = []
        for sa, rnd in ordered:
            channel_text = self._saved_text(assignments, saved.at(sa))
            labels.append(
                f"{sa} ({rnd:06X})" + (f" -> {channel_text}" if channel_text else "")
            )
        changed, index = combo(f"{M.E64_ECG}##siemens_dali2_ecg_pick", index, labels)
        if not 0 <= index < len(ordered):
            return
        chosen_sa, chosen_rnd = ordered[index]
        chosen = saved.at(chosen_sa)
        if changed:
            state.address = chosen_sa
            own = next(iter((*chosen.here, *chosen.moved)), None)
            if own is not None and own.channel is not None:
                state.assign_channel = own.channel
            state.assign_error = ""
        unassign = chosen.to_unassign
        channels = assignments.channels["ecg"]
        can_assign = assignments.line_config in (None, 1) and len(channels) > 0
        if assignments.line_config not in (None, 1):
            imgui.text_disabled(S.SIEMENS_DALI2_LINE_NOT_BUS)
        elif not channels:
            imgui.text_disabled(S.SIEMENS_DALI2_NO_ACTIVE_CHANNELS)
        else:
            ch_index = next(
                (
                    idx
                    for idx, ch in enumerate(channels)
                    if ch.channel == state.assign_channel
                ),
                0,
            )
            _, ch_index = combo(
                f"{M.DALI_CHANNEL}##siemens_dali2_ecg_ch",
                ch_index,
                [ch.display() for ch in channels],
            )
            state.assign_channel = channels[ch_index].channel
            if imgui.button(f"{S.GIRA_DALI_ASSIGN}##siemens_dali2_ecg_assign"):
                self._edit_assignment(
                    device,
                    state,
                    "assign_ecg",
                    short_address=chosen_sa,
                    channel=state.assign_channel,
                    random_address=chosen_rnd,
                )
        if unassign is not None:
            if can_assign:
                same_line_if_fits(button_width(S.GIRA_DALI_UNASSIGN))
            if imgui.button(f"{S.GIRA_DALI_UNASSIGN}##siemens_dali2_ecg_unassign"):
                self._edit_assignment(
                    device,
                    state,
                    "unassign_ecg",
                    short_address=unassign.short_address,
                )
            self._unassign_hint(chosen)

    def _sensor_assignments_table(
        self,
        state: _State,
        assignments: SiemensDali2LineAssignments,
        *,
        selectable: bool,
    ) -> None:
        rows: list[SensorAssignment] = [
            *assignments.brightness,
            *assignments.presence,
            *assignments.keys,
        ]
        if not rows:
            imgui.text_disabled(S.SIEMENS_DALI2_NO_ASSIGNMENTS)
            return
        flags = (
            imgui.TableFlags_.borders
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.scroll_y
        )
        height = min(
            imgui.get_text_line_height_with_spacing() * (len(rows) + 2),
            imgui.get_text_line_height_with_spacing() * 8,
        )
        if not begin_data_table(
            "siemens_dali2_sensor_assign", 6, flags, imgui.ImVec2(0, height)
        ):
            return
        for label in (
            S.SIEMENS_DALI_COL_TYPE,
            M.DALI_CHANNEL,
            S.SIEMENS_DALI_COL_SHORT_ADDRESS,
            S.E64_INSTANCE,
            S.SIEMENS_DALI_COL_RANDOM,
            S.SIEMENS_DALI2_COL_RESOLUTION,
        ):
            imgui.table_setup_column(label)
        data_table_headers()
        for item in rows:
            imgui.table_next_row()
            imgui.table_next_column()
            kind_text = self._sensor_kind_label(item.kind)
            if selectable:
                selected = state.assign_instance == (
                    item.short_address,
                    item.instance_number,
                )
                if imgui.selectable(
                    f"{kind_text}##sensor_{item.kind}_{item.slot}", selected
                )[0]:
                    state.address = item.short_address
                    state.assign_instance = (item.short_address, item.instance_number)
                    if item.channel is not None:
                        state.assign_channel = item.channel
                    state.assign_error = ""
            else:
                imgui.text_unformatted(kind_text)
            imgui.table_next_column()
            imgui.text_unformatted(
                self._format_channel(
                    assignments, item.kind, item.channel, item.channel_idx
                )
            )
            imgui.table_next_column()
            imgui.text_unformatted(str(item.short_address))
            imgui.table_next_column()
            imgui.text_unformatted(str(item.instance_number))
            imgui.table_next_column()
            imgui.text_unformatted(f"{item.random_address:06X}")
            imgui.table_next_column()
            imgui.text_unformatted(
                "" if item.resolution is None else str(item.resolution)
            )
        imgui.end_table()

    def _render_sensor_assignments(
        self,
        device: Device,
        state: _State,
        assignments: SiemensDali2LineAssignments,
        scan: Scan | None,
    ) -> None:
        self._sensor_assignments_table(state, assignments, selectable=True)
        sensors = (
            *assignments.brightness,
            *assignments.presence,
            *assignments.keys,
        )
        assigned_map: dict[tuple[int, int], SensorAssignment] = {
            (item.short_address, item.instance_number): item for item in sensors
        }
        by_instance: dict[int, list[SensorAssignment]] = {}
        for item in sensors:
            by_instance.setdefault(item.instance_number, []).append(item)
        addresses = self._found(scan)
        saved = {
            number: SavedAssignments(items, addresses)
            for number, items in by_instance.items()
        }

        def saved_for(cand: _SensorCandidate) -> SavedFor[SensorAssignment]:
            own = saved.get(cand.instance_number)
            return SavedFor() if own is None else own.at(cand.short_address)

        candidates: dict[tuple[int, int], _SensorCandidate] = {}
        if scan is not None:
            for found in scan.devices:
                if not has_random_address(found.random_address):
                    continue
                for inst in found.instances:
                    kind = sensor_kind_for_instance_type(inst.type)
                    if kind is None:
                        continue
                    candidates[(found.short_address, inst.number)] = _SensorCandidate(
                        short_address=found.short_address,
                        instance_number=inst.number,
                        kind=kind,
                        random_address=found.random_address,
                        resolution=inst.resolution if kind == "brightness" else None,
                    )
        # Prefer saved parameter assignments over cached Dali2DcaBinaryData so a
        # stale discovery cache never overwrites an updated random address.
        for item in assigned_map.values():
            candidates.setdefault(
                (item.short_address, item.instance_number),
                _SensorCandidate(
                    short_address=item.short_address,
                    instance_number=item.instance_number,
                    kind=item.kind,
                    random_address=item.random_address,
                    resolution=item.resolution,
                ),
            )
        # Use cached Dali2DcaBinaryData only offline before a live scan is loaded,
        # so stale cached instances never reappear once the bus has been read.
        if scan is None:
            for cached in assignments.cached_sensors:
                if not has_random_address(cached.random_address):
                    continue
                for inst in cached.instances:
                    kind = sensor_kind_for_instance_type(inst.type)
                    if kind is None:
                        continue
                    candidates.setdefault(
                        (cached.short_address, inst.number),
                        _SensorCandidate(
                            short_address=cached.short_address,
                            instance_number=inst.number,
                            kind=kind,
                            random_address=cached.random_address,
                            resolution=inst.resolution
                            if kind == "brightness"
                            else None,
                        ),
                    )
        ordered = [candidates[key] for key in sorted(candidates)]
        if not ordered:
            imgui.text_disabled(S.SIEMENS_DALI2_SCAN_TO_ASSIGN)
            return
        if state.assign_instance is not None:
            index = next(
                (
                    idx
                    for idx, cand in enumerate(ordered)
                    if (cand.short_address, cand.instance_number)
                    == state.assign_instance
                ),
                -1,
            )
        else:
            index = next(
                (
                    idx
                    for idx, cand in enumerate(ordered)
                    if cand.short_address == state.address
                ),
                -1,
            )
        labels: list[str] = []
        for cand in ordered:
            base = (
                f"{cand.short_address} / {cand.instance_number} "
                f"({self._sensor_kind_label(cand.kind)})"
            )
            channel_text = self._saved_text(assignments, saved_for(cand))
            labels.append(f"{base} -> {channel_text}" if channel_text else base)
        changed, index = combo(
            f"{S.E64_INSTANCE}##siemens_dali2_sensor_pick", index, labels
        )
        if not 0 <= index < len(ordered):
            return
        selected = ordered[index]
        state.assign_instance = (selected.short_address, selected.instance_number)
        chosen = saved_for(selected)
        if changed:
            state.address = selected.short_address
            own = next(iter((*chosen.here, *chosen.moved)), None)
            if own is not None and own.channel is not None:
                state.assign_channel = own.channel
            state.assign_error = ""
        channels = assignments.channels[selected.kind]
        can_assign = (
            assignments.capacities[selected.kind] > 0
            and assignments.line_config in (None, 1)
            and len(channels) > 0
        )
        if assignments.capacities[selected.kind] == 0:
            imgui.text_disabled(S.SIEMENS_DALI2_KEY_UNSUPPORTED)
        elif assignments.line_config not in (None, 1):
            imgui.text_disabled(S.SIEMENS_DALI2_LINE_NOT_BUS)
        elif not channels:
            imgui.text_disabled(S.SIEMENS_DALI2_NO_ACTIVE_CHANNELS)
        else:
            ch_index = next(
                (
                    idx
                    for idx, ch in enumerate(channels)
                    if ch.channel == state.assign_channel
                ),
                0,
            )
            _, ch_index = combo(
                f"{M.DALI_CHANNEL}##siemens_dali2_sensor_ch",
                ch_index,
                [ch.display() for ch in channels],
            )
            state.assign_channel = channels[ch_index].channel
            if imgui.button(f"{S.GIRA_DALI_ASSIGN}##siemens_dali2_sensor_assign"):
                self._edit_assignment(
                    device,
                    state,
                    "assign_sensor",
                    short_address=selected.short_address,
                    instance_number=selected.instance_number,
                    kind=selected.kind,
                    channel=state.assign_channel,
                    random_address=selected.random_address,
                    resolution=selected.resolution,
                )
        unassign = chosen.to_unassign
        if unassign is not None:
            if can_assign:
                same_line_if_fits(button_width(S.GIRA_DALI_UNASSIGN))
            if imgui.button(f"{S.GIRA_DALI_UNASSIGN}##siemens_dali2_sensor_unassign"):
                self._edit_assignment(
                    device,
                    state,
                    "unassign_sensor",
                    short_address=unassign.short_address,
                    instance_number=unassign.instance_number,
                    kind=unassign.kind,
                )
            self._unassign_hint(chosen)

    @staticmethod
    def _table(
        state: _State,
        scan: Scan,
        assignments: SiemensDali2LineAssignments | None = None,
    ) -> None:
        flags = (
            imgui.TableFlags_.borders
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.scroll_y
        )
        height = min(
            imgui.get_text_line_height_with_spacing() * (len(scan.devices) + 3),
            max(
                imgui.get_text_line_height_with_spacing() * 4,
                imgui.get_content_region_avail().y * 0.55,
            ),
        )
        columns = 8 if assignments is not None else 7
        if not begin_data_table("inventory", columns, flags, imgui.ImVec2(0, height)):
            return
        headers = [
            S.E64_ADDRESS,
            S.SIEMENS_DALI_COL_RANDOM,
            S.E64_FLAG,
            M.CONFIGURE_APP_VERSION,
            S.SIEMENS_DALI_COL_TYPE,
            S.SIEMENS_DALI_COL_MIN_DIM,
            S.E64_INSTANCE,
        ]
        if assignments is not None:
            headers.append(M.DALI_CHANNEL)
        for label in headers:
            imgui.table_setup_column(label)
        data_table_headers()
        saved: (
            SavedAssignments[EcgAssignment] | SavedAssignments[SensorAssignment] | None
        ) = None
        if assignments is not None:
            found = SiemensDali2Panel._found(scan)
            saved = (
                SavedAssignments(
                    (
                        *assignments.brightness,
                        *assignments.presence,
                        *assignments.keys,
                    ),
                    found,
                )
                if state.sensors
                else SavedAssignments(assignments.ecgs, found)
            )
        for device in scan.devices:
            imgui.table_next_row()
            imgui.table_next_column()
            if imgui.selectable(
                str(device.short_address), state.address == device.short_address
            )[0]:
                state.address = device.short_address
                if state.sensors:
                    first = next(
                        (
                            i.number
                            for i in device.instances
                            if sensor_kind_for_instance_type(i.type) is not None
                        ),
                        -1,
                    )
                    state.assign_instance = (device.short_address, first)
            values = [
                f"{device.random_address:06X}",
                str(device.flags),
                str(device.version),
                ", ".join(map(str, device.types)),
                str(device.min_level),
                ", ".join(
                    f"{i.number}: {i.type} ({i.resolution})" for i in device.instances
                ),
            ]
            for value in values:
                imgui.table_next_column()
                imgui.text_unformatted(value)
            if assignments is not None and saved is not None:
                own = saved.at(device.short_address)
                text = SiemensDali2Panel._saved_text(assignments, own, instances=True)
                imgui.table_next_column()
                if own.moved or own.other:
                    # Longer than the column is wide.
                    imgui.push_style_color(imgui.Col_.text, status_color("warning"))
                    imgui.text_wrapped(text)
                    imgui.pop_style_color()
                else:
                    imgui.text_unformatted(text)
        imgui.end_table()
