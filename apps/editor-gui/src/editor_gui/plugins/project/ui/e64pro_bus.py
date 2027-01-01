"""Gateway operations for the saved DCA workspace."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.e64pro import cells, pick, table
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.number_field import number_field
from xknxeditor.app.concurrency import raise_on_refusal
from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro
from xknxeditor.app.plugins.project.failure_text import failure
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.operation_text import not_done
from xknxeditor.app.plugins.project.program_queue import QueueItem
from xknxeditor.app.programming_dali import (
    GuardedDaliOperation,
    finish_workspace_operation,
    prepare_workspace_operation,
    workspace_action_offered,
)
from xknxeditor.dali.service_operations import CALIBRATION_LEVELS

# These reach the whole gateway or all of one kind, whatever number is entered. Replace and
# Restore do too, but wait for a valid one, as they change the most.
_WITHOUT_INDEX = (
    "read",
    "write",
    "discover",
    "read_names",
    "write_names",
    "read_motion",
    "inhibit",
)

_ACTIONS = {
    "scenes": ("read", "write", "test"),
    "effects": ("read", "write", "start", "stop"),
    "templates": ("read", "write", "test"),
    "inputs": ("read", "write", "discover", "identify", "stop_identify"),
    "ecgs": (
        "read_names",
        "write_names",
        "function",
        "duration",
        "battery",
        "inhibit",
        "replace",
        "restore",
    ),
    "groups": ("read_names", "write_names"),
}
_MOTION_ACTIONS = {
    "names": ("read_names", "write_names"),
    "motion": ("read_motion",),
    "calibration": ("read_calibration", "set_calibration", "save_calibration"),
    "memory": ("read_memory", "write_memory"),
}

if TYPE_CHECKING:
    from editor_gui.plugins.project.ui.dali_commissioning import DaliRunner
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.dali import MdtDaliCommissioner


def _template_actions(device: Device, index: int | None) -> int:
    """How many actions the saved time control ``index`` has."""
    saved = e64pro.backup(device)
    if saved is None or index is None:
        return 0
    path = f"templates/Tpl[@index='{index}']/Commands/TplCmd"
    return len(e64pro.document(saved[1]).findall(path))


@dataclass
class BusView:
    busy: bool = False
    error: str = ""
    section: str = "scenes"
    motion_section: str = "names"
    # The numbers that choose what an action reaches are None while what is typed is no number in
    # the range, which ``typed_numbers`` keeps then; no action that uses them starts.
    index: int | None = 0
    row: int | None = 0
    test_group: int | None = None
    value: int | None = 10
    secondary: int | None = 0
    bank: int | None = 2
    typed_numbers: dict[str, str] = field(default_factory=dict[str, str])
    lock: bool = False
    confirmation: str = ""
    result: dict[str, Any] = field(default_factory=dict[str, Any])
    # The queue's entry of the last operation, until its outcome was shown.
    operation: QueueItem | None = None

    def _number(
        self, label: str, key: str, value: int | None, minimum: int, maximum: int
    ) -> int | None:
        if value is not None and not minimum <= value <= maximum:
            # Chosen for another section or template, which has more of them.
            self.typed_numbers[key] = str(value)
            value = None
        return number_field(label, value, minimum, maximum, self.typed_numbers, key)

    def _refused(self, action: str) -> bool:
        """Whether a number ``action`` uses is not valid."""
        numbers: list[int | None] = []
        if action not in _WITHOUT_INDEX:
            numbers.append(self.index)
        if action in ("set_calibration", "save_calibration", "write_memory"):
            numbers.append(self.value)
        if action == "test" and self.section == "templates":
            numbers.append(self.row)
        if action in ("save_calibration", "read_memory", "write_memory"):
            numbers.append(self.secondary)
        if action in ("read_memory", "write_memory"):
            numbers.append(self.bank)
        return None in numbers

    def start(
        self, device: Device, project: ProjectService, run: DaliRunner, action: str
    ) -> None:
        if self._refused(action):
            return
        try:
            plan = prepare_workspace_operation(
                device,
                action,
                self.section,
                # Only what the action does not use can be None here.
                self.index or 0,
                self.row or 0,
                self.value or 0,
                self.secondary or 0,
                2 if self.bank is None else self.bank,
                self.lock,
                test_group=self.test_group
                if action == "test" and self.section == "templates"
                else None,
            )
            generation = project.generation
            pending: list[dict[str, Any]] = []
            errors: list[str] = []
            self.error = ""
            self.busy = True
            self.operation = None

            async def operation(commissioner: MdtDaliCommissioner) -> object:
                try:
                    result = await plan.execute(commissioner)
                    pending.append(result)
                    return result
                except Exception as exc:
                    errors.append(str(exc))
                    raise

            def ended() -> None:
                self.busy = False
                if errors:
                    self.error = errors[0]
                if pending:
                    try:
                        self.result = finish_workspace_operation(
                            project, device, plan, generation, pending[0]
                        )
                    except Exception as exc:
                        self.error = failure(exc)
                        if raise_on_refusal.get():
                            raise

            self.operation = run(
                device,
                GuardedDaliOperation(
                    project,
                    device,
                    plan.expected,
                    generation,
                    project.dali_lamps.renumbering(device.node_id, 0, operation)
                    if action in ("replace", "restore")
                    else operation,
                    identifies=plan.identifies,
                ),
                0,
                M.E64_BUS_ACTIONS[action],
                ended,
                plan.writes,
            )
        except Exception as exc:
            self.busy = False
            self.error = failure(exc)

    def render(self, device: Device, project: ProjectService, run: DaliRunner) -> None:
        sections = {
            "scenes": S.E64_SCENES,
            "effects": M.E64_EFFECTS,
            "templates": S.E64_TIME_CONTROL,
            "inputs": M.E64_INPUT_DEVICES,
            "ecgs": M.E64_ECG,
            "groups": S.E64_GROUPS,
            "mds": S.E64_MOTION_BRIGHTNESS,
        }
        motion_sections = {
            "names": S.E64_DESCRIPTIONS,
            "motion": M.E64_STATUS,
            "calibration": S.E64_CALIBRATION,
            "memory": S.E64_MEMORY_BANK,
        }
        app_id = device.app.id if device.app is not None else None

        def offered(actions: tuple[str, ...], section: str) -> tuple[str, ...]:
            return tuple(
                a for a in actions if workspace_action_offered(app_id, a, section)
            )

        # A gateway that is only read has no action for some of them.
        motion_sections = {
            key: label
            for key, label in motion_sections.items()
            if offered(_MOTION_ACTIONS[key], "mds")
        }
        sections = {
            key: label
            for key, label in sections.items()
            if key == "mds" or offered(_ACTIONS[key], key)
        }
        if self.section not in sections:
            self.section = next(iter(sections))
        if self.motion_section not in motion_sections:
            self.motion_section = next(iter(motion_sections))
        if (
            not self.busy
            and self.operation is not None
            and (reason := not_done(self.operation))
        ):
            self.error = self.error or reason
            self.operation = None
        imgui.begin_disabled(self.busy)
        self.section = pick(S.E64_TARGET, self.section, sections)
        maximum = (
            64
            if self.section in ("inputs", "ecgs")
            else 8
            if self.section == "mds"
            else 16
        )
        number = self._number(
            S.E64_DEVICE if maximum == 64 else S.E64_TARGET + "##number",
            "index",
            None if self.index is None else self.index + 1,
            1,
            maximum,
        )
        self.index = None if number is None else number - 1
        if self.section == "templates":
            number = self._number(
                S.E64_ACTIONS,
                "row",
                None if self.row is None else self.row + 1,
                1,
                max(1, _template_actions(device, self.index)),
            )
            self.row = None if number is None else number - 1
            selected = pick(
                S.E64_TEST + "##target",
                "members" if self.test_group is None else str(self.test_group),
                {"members": S.E64_TEMPLATE_MEMBERS}
                | {str(i): f"{S.E64_GROUP} {i + 1}" for i in range(16)},
            )
            self.test_group = None if selected == "members" else int(selected)
        if self.section == "mds":
            self.motion_section = pick(
                S.E64_SERVICE,
                self.motion_section,
                motion_sections,
            )
            if self.motion_section in ("calibration", "memory"):
                calibration = self.motion_section == "calibration"
                self.value = self._number(
                    M.E64_BRIGHTNESS if calibration else S.E64_VALUE,
                    "value",
                    self.value,
                    CALIBRATION_LEVELS[0] if calibration else 0,
                    CALIBRATION_LEVELS[-1] if calibration else 255,
                )
                self.secondary = self._number(
                    S.E64_LUX if calibration else S.E64_ADDRESS,
                    "secondary",
                    self.secondary,
                    0,
                    65535 if calibration else 255,
                )
            if self.motion_section == "memory":
                self.bank = self._number(S.E64_MEMORY_BANK, "bank", self.bank, 2, 199)
                _, self.lock = checkbox(S.E64_MEMORY_LOCK, self.lock)
        actions = offered(
            _MOTION_ACTIONS[self.motion_section]
            if self.section == "mds"
            else _ACTIONS[self.section],
            self.section,
        )
        for i, action in enumerate(actions):
            label = M.E64_BUS_ACTIONS[action]
            if i:
                same_line_if_fits(button_width(label))
            imgui.begin_disabled(self._refused(action))
            if imgui.button(label):
                if action in ("replace", "restore"):
                    self.confirmation = action
                    imgui.open_popup(M.E64_BUS_ACTIONS[action])
                else:
                    self.start(device, project, run, action)
            imgui.end_disabled()
        imgui.end_disabled()
        if self.confirmation and begin_dialog(
            M.E64_BUS_ACTIONS[self.confirmation], width=QUESTION_WIDTH
        ):
            imgui.text_wrapped(
                S.E64_RESTORE_CONFIRM
                if self.confirmation == "restore"
                else S.E64_REPLACE_CONFIRM
            )
            choice = dialog_buttons(S.DALI_CONTINUE, S.DALI_CANCEL)
            if choice is not None:
                action = self.confirmation
                self.confirmation = ""
                imgui.close_current_popup()
                if choice == 0:
                    self.start(device, project, run, action)
            end_dialog()
        if self.error:
            imgui.text_wrapped(self.error)
        self.show_result()

    def show_result(self) -> None:
        result = self.result
        if "names" in result:
            with table("##names", [S.E64_DEVICE, S.E64_DESCRIPTION]) as opened:
                if opened:
                    for index, name in enumerate(result["names"]):
                        cells([str(index + 1), name])
        if "devices" in result:
            with table(
                "##inputs",
                [S.E64_ADDRESS, S.E64_INSTANCE, S.E64_TYPE, M.E64_STATUS, S.E64_VALUE],
            ) as opened:
                if opened:
                    for device in result["devices"]:
                        for instance in device["instances"]:
                            cells(
                                [
                                    str(device["address"] + 1),
                                    str(instance["number"]),
                                    S.E64_INPUT_TYPES.get(
                                        instance["kind"], S.E64_INPUT_TYPES[255]
                                    ),
                                    str(instance["status"]),
                                    str(instance["value"]),
                                ]
                            )
        if "controllers" in result:
            with table(
                "##motion",
                [
                    S.E64_DEVICE,
                    M.E64_STATUS,
                    S.E64_ERRORS,
                    M.E64_BRIGHTNESS,
                    S.E64_TARGET,
                    S.E64_VALUE,
                ],
            ) as opened:
                if opened:
                    for controller in result["controllers"]:
                        cells(
                            [
                                str(controller["index"] + 1),
                                str(controller["motion"]),
                                str(controller["error"]),
                                str(controller["brightness"]),
                                str(controller["setpoint"]),
                                str(controller["output"]),
                            ]
                        )
        if "minimum_level" in result:
            with table(
                "##calibration",
                [S.E64_CALIBRATION, S.E64_VALUE, S.E64_LUX, M.E64_BRIGHTNESS],
            ) as opened:
                if opened:
                    for prefix, label in [
                        ("minimum", S.E64_MIN_BRIGHTNESS),
                        ("maximum", S.E64_MAX_BRIGHTNESS),
                    ]:
                        cells(
                            [
                                label,
                                str(result[prefix + "_level"]),
                                str(result[prefix + "_lux"]),
                                str(result[prefix + "_sensor"]),
                            ]
                        )
        for key in ("value", "level", "result"):
            if key in result:
                imgui.text(f"{S.E64_RESULT}: {result[key]}")
