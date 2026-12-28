"""Discovery and physical commissioning of Siemens DALI-2 lines."""

from __future__ import annotations

import dataclasses
import functools
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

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
                state.error = str(exc)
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
            if operation.action == "address" and state.address == operation.address:
                # Follow the device, unless another one was selected meanwhile.
                state.address = operation.new_address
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
            if scan is None:
                imgui.text_disabled(S.SIEMENS_DALI2_NO_SCAN)
                return
            self._table(state, scan)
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

    @staticmethod
    def _table(state: _State, scan: Scan) -> None:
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
        if not begin_data_table("inventory", 7, flags, imgui.ImVec2(0, height)):
            return
        for label in (
            S.E64_ADDRESS,
            S.SIEMENS_DALI_COL_RANDOM,
            S.E64_FLAG,
            M.CONFIGURE_APP_VERSION,
            S.SIEMENS_DALI_COL_TYPE,
            S.SIEMENS_DALI_COL_MIN_DIM,
            S.E64_INSTANCE,
        ):
            imgui.table_setup_column(label)
        data_table_headers()
        for device in scan.devices:
            imgui.table_next_row()
            imgui.table_next_column()
            if imgui.selectable(
                str(device.short_address), state.address == device.short_address
            )[0]:
                state.address = device.short_address
            values = (
                f"{device.random_address:06X}",
                str(device.flags),
                str(device.version),
                ", ".join(map(str, device.types)),
                str(device.min_level),
                ", ".join(
                    f"{i.number}: {i.type} ({i.resolution})" for i in device.instances
                ),
            )
            for value in values:
                imgui.table_next_column()
                imgui.text_unformatted(value)
        imgui.end_table()
