"""The B.E.G. DALI tab of the device editor: the configuration B.E.G.'s DALI app keeps for a
B.E.G. DALI KNX gateway (the project service's ``beg_dali``), changed through its
``beg_dali_set_*`` operations."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog
from imgui_bundle import imgui

from editor_gui.plugins.project.ui.refused_edit import refused
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dpi import px
from editor_gui.widgets.finished_edit import finished_edit
from editor_gui.widgets.flow import checkbox_width, same_line_if_fits
from editor_gui.widgets.fonts import bold
from editor_gui.widgets.number_field import number_in_range, range_text
from editor_gui.widgets.tables import (
    begin_data_table,
    data_table_headers,
    row_selectable,
)
from editor_gui.widgets.tree import collapsing_header
from xknxeditor.app.plugins.project.beg_dali.strings import S
from xknxeditor.dali.beg.blob import SCENE_COUNT
from xknxeditor.dali.beg.parameters import MASK

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.app.plugins.project.service_mixins.beg_dali import (
        BegDevice,
        BegParameter,
        BegSummary,
    )

_log = structlog.get_logger(__name__)

_TABLE_FLAGS = imgui.TableFlags_.borders_inner_h | imgui.TableFlags_.row_bg
_FIXED = imgui.TableColumnFlags_.width_fixed
_STRETCH = imgui.TableColumnFlags_.width_stretch
_GROUPS = 16
# The level a lamp gets in a scene it is put into.
_SCENE_LEVEL = 100


@dataclass(frozen=True, slots=True)
class ParameterView:
    key: str
    name: str
    kind: str
    value: int
    """The value shown, which a drop-down selects."""
    enabled: bool
    text: str
    """The value as the app shows it with its unit, beside a number field; "" when it is
    the number alone."""
    choices: tuple[str, ...]
    choice_values: tuple[int, ...]
    minimum: int
    maximum: int


@dataclass(frozen=True, slots=True)
class DeviceView:
    id: int
    cells: tuple[str, ...]
    """Name, type, short address, device number, location and groups, as the list shows them."""
    title: str
    location: str
    device_number: int | None
    number_choices: tuple[str, ...]
    """"Not bound" and each device number the device can be bound to."""
    role: str
    groups: frozenset[int]
    scenes: tuple[tuple[str, int | None], ...]
    """Each scene's name and the level of a lamp in it; empty for other devices."""
    sections: tuple[tuple[str, tuple[ParameterView, ...]], ...]
    parameter_count: int


@dataclass(frozen=True, slots=True)
class View:
    message: str
    warnings: tuple[str, ...]
    model: str
    hardware_version: str
    name: str
    description: str
    devices: tuple[DeviceView, ...]
    group_labels: tuple[str, ...]


def _parameter_view(parameter: BegParameter) -> ParameterView:
    number = parameter.kind in ("level", "number")
    return ParameterView(
        key=parameter.key,
        name=parameter.name,
        kind=parameter.kind,
        value=parameter.shown_value,
        enabled=parameter.enabled,
        text=parameter.text
        if number and parameter.text != str(parameter.shown_value)
        else "",
        choices=tuple(c.text for c in parameter.choices),
        choice_values=tuple(c.value for c in parameter.choices),
        minimum=parameter.minimum,
        # A level takes the value that leaves it unset too.
        maximum=MASK if parameter.kind == "level" else parameter.maximum,
    )


def _sections(
    parameters: tuple[BegParameter, ...],
) -> tuple[tuple[str, tuple[ParameterView, ...]], ...]:
    """The parameters by their section, in the order the app lists them."""
    found: dict[str, list[ParameterView]] = {}
    for parameter in parameters:
        found.setdefault(parameter.section, []).append(_parameter_view(parameter))
    return tuple((section, tuple(views)) for section, views in found.items())


def _number_choices(highest: int) -> tuple[str, ...]:
    return (S.NOT_BOUND, *(S.device_slot(n) for n in range(highest + 1)))


def _device_view(
    device: BegDevice,
    scene_names: tuple[str, ...],
    number_choices: dict[int, tuple[str, ...]],
) -> DeviceView:
    short = S.NONE if device.short_address is None else str(device.short_address)
    number = S.NONE if device.device_number is None else str(device.device_number)
    groups = ", ".join(map(str, device.groups))
    return DeviceView(
        id=device.id,
        cells=(device.name, device.type_name, short, number, device.location, groups),
        title=f"{device.name} ({device.type_name})",
        location=device.location,
        device_number=device.device_number,
        number_choices=number_choices[device.highest_device_number],
        role=device.role,
        groups=frozenset(device.groups),
        scenes=tuple(
            (scene_names[n] if n < len(scene_names) else f"{S.SCENE} {n}", level)
            for n, level in enumerate(device.scenes)
        ),
        sections=_sections(device.parameters),
        parameter_count=len(device.parameters),
    )


def view_of(summary: BegSummary) -> View:
    """The texts of the tab for ``summary``, made once for it."""
    message = ""
    if summary.error is not None:
        message = S.UNREADABLE.format(error=summary.error)
    elif not summary.stored:
        message = S.NOTHING_STORED
    warnings: list[str] = []
    if summary.mismatches:
        numbers = ", ".join(map(str, summary.mismatches))
        warnings.append(S.mismatches(numbers, len(summary.mismatches)))
    if summary.error is None and not summary.binding_checked:
        warnings.append(S.NOT_CHECKED)
    highest = {d.highest_device_number for d in summary.devices}
    number_choices = {h: _number_choices(h) for h in highest}
    return View(
        message=message,
        warnings=tuple(warnings),
        model=summary.model,
        hardware_version=summary.hardware_version,
        name=summary.name,
        description=summary.description,
        devices=tuple(
            _device_view(d, summary.scene_names, number_choices)
            for d in summary.devices
        ),
        group_labels=tuple(S.GROUP.format(number=n) for n in range(_GROUPS)),
    )


class BegDaliPanel:
    def __init__(self) -> None:
        self._summary: BegSummary | None = None
        self._view: View | None = None
        # The project the rest is of: the devices are numbered from 1 in every one.
        self._session: int | None = None
        # The DALI device shown below the list, by gateway.
        self._selected: dict[int, int] = {}
        self._error = ""
        # What is being typed into a field, by the field's key.
        self._buffers: dict[str, str] = {}

    def render(self, device: Device, project: ProjectService) -> None:
        session = project.download_generation
        if self._session not in (None, session):
            self._selected.clear()
            self._buffers.clear()
            self._error = ""
        self._session = session
        try:
            summary = project.beg_dali(device.node_id)
        except ValueError as exc:
            imgui.text_wrapped(str(exc))
            return
        # The summary is shared until the next change, so the texts are made once for it.
        if summary is not self._summary or self._view is None:
            self._summary, self._view = summary, view_of(summary)
        # imgui keeps the text being typed by the field's id.
        imgui.push_id(f"beg_dali_{session}_{device.node_id}")
        try:
            self._render(self._view, device.node_id, project)
        finally:
            imgui.pop_id()

    def _render(self, view: View, node_id: int, project: ProjectService) -> None:
        if self._error:
            _coloured("error", self._error)
        for warning in view.warnings:
            _coloured("warning", warning)
        if view.message:
            imgui.text_wrapped(view.message)
        if collapsing_header(f"{S.GATEWAY}###gateway"):
            imgui.push_id("gateway")
            self._gateway(view, node_id, project)
            imgui.pop_id()
        if not collapsing_header(f"{S.DEVICES} ({len(view.devices)})###devices"):
            return
        if not view.devices:
            imgui.text_wrapped(S.NO_DEVICES)
            return
        selected = self._device_list(view, node_id)
        if selected is None:
            imgui.text_disabled(S.SELECT_DEVICE)
            return
        imgui.push_id(f"device_{selected.id}")
        try:
            self._device(view, selected, node_id, project)
        finally:
            imgui.pop_id()

    # -- changes -----------------------------------------------------------------------

    def _run(self, change: Callable[[], None]) -> None:
        """Make a change; its refusal or failure is shown above the tab."""
        try:
            change()
        except ValueError as exc:
            self._error = refused(str(exc))
            return
        except Exception as exc:
            _log.exception("beg_dali_change_failed")
            self._error = refused(str(exc) or type(exc).__name__)
            return
        self._error = ""

    def _text_field(self, key: str, value: str, commit: Callable[[str], None]) -> None:
        """A field that changes ``value`` when it is left (or on Enter) after an edit."""
        before = self._buffers.get(key, value)
        _, text = imgui.input_text(f"##{key}", before)
        self._buffers[key] = text
        if finished_edit(before, text) and text != value:
            commit(text)
        if not imgui.is_item_active():
            self._buffers.pop(key, None)

    def _number_field(
        self,
        key: str,
        value: int,
        limits: tuple[int, int],
        commit: Callable[[int], None],
    ) -> None:
        def typed(text: str) -> None:
            number = number_in_range(text, *limits)
            if number is None:
                self._error = refused(range_text(*limits))
            elif number != value:
                commit(number)

        imgui.set_next_item_width(px(80))
        self._text_field(key, str(value), typed)

    # -- the gateway -------------------------------------------------------------------

    def _gateway(self, view: View, node_id: int, project: ProjectService) -> None:
        if not begin_data_table("gateway", 2, _TABLE_FLAGS, scroll_when_narrow=True):
            return
        imgui.table_setup_column("##label", _FIXED)
        imgui.table_setup_column("##value", _STRETCH)
        for label, value in (
            (S.MODEL, view.model),
            (S.HARDWARE_VERSION, view.hardware_version),
        ):
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.text(label)
            imgui.table_next_column()
            imgui.text_wrapped(value)
        for label, key, value in (
            (S.NAME, "name", view.name),
            (S.DESCRIPTION, "description", view.description),
        ):
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.align_text_to_frame_padding()
            imgui.text(label)
            imgui.table_next_column()
            imgui.set_next_item_width(-1.0)
            self._text_field(
                f"{node_id}_{key}",
                value,
                lambda text, key=key: self._run(
                    lambda: project.beg_dali_set_gateway(node_id, **{key: text})
                ),
            )
        imgui.end_table()

    # -- the DALI devices --------------------------------------------------------------

    def _device_list(self, view: View, node_id: int) -> DeviceView | None:
        """The list of the DALI devices; the one selected in it."""
        chosen = self._selected.get(node_id)
        selected = next((d for d in view.devices if d.id == chosen), None)
        headers = (
            S.NAME,
            S.TYPE,
            S.SHORT_ADDRESS,
            S.DEVICE_NUMBER,
            S.LOCATION,
            S.GROUPS,
        )
        if not begin_data_table(
            "devices", len(headers), _TABLE_FLAGS, scroll_when_narrow=True
        ):
            return selected
        for header in headers:
            imgui.table_setup_column(header, _STRETCH if header == S.NAME else _FIXED)
        data_table_headers()
        for device in view.devices:
            imgui.table_next_row()
            imgui.table_next_column()
            clicked, _ = row_selectable(
                f"{device.cells[0]}##{device.id}",
                device is selected,
                imgui.SelectableFlags_.span_all_columns,
            )
            if clicked:
                self._selected[node_id] = device.id
                selected = device
            for cell in device.cells[1:]:
                imgui.table_next_column()
                imgui.text(cell)
        imgui.end_table()
        return selected

    def _device(
        self, view: View, device: DeviceView, node_id: int, project: ProjectService
    ) -> None:
        imgui.spacing()
        with bold():
            imgui.text_wrapped(device.title)
        imgui.align_text_to_frame_padding()
        imgui.text(S.LOCATION)
        imgui.same_line()
        imgui.set_next_item_width(-1.0)
        self._text_field(
            f"{node_id}_{device.id}_location",
            device.location,
            lambda text: self._run(
                lambda: project.beg_dali_set_location(node_id, device.id, text)
            ),
        )
        imgui.align_text_to_frame_padding()
        imgui.text(S.DEVICE_NUMBER)
        imgui.same_line()
        imgui.set_next_item_width(px(160))
        current = 0 if device.device_number is None else device.device_number + 1
        changed, index = combo("##device_number", current, list(device.number_choices))
        if changed and index != current:
            number = None if index == 0 else index - 1
            self._run(
                lambda: project.beg_dali_set_device_number(node_id, device.id, number)
            )
        if collapsing_header(f"{S.GROUPS}###groups"):
            imgui.push_id("groups")
            self._groups(view, device, node_id, project)
            imgui.pop_id()
        if device.scenes and collapsing_header(f"{S.SCENES}###scenes"):
            imgui.push_id("scenes")
            self._scenes(device, node_id, project)
            imgui.pop_id()
        if collapsing_header(f"{S.PARAMETERS} ({device.parameter_count})###parameters"):
            imgui.push_id("parameters")
            self._parameters(device, node_id, project)
            imgui.pop_id()

    def _groups(
        self, view: View, device: DeviceView, node_id: int, project: ProjectService
    ) -> None:
        if device.role == "push_button":
            imgui.text_wrapped(S.CHANNEL_GROUPS_HINT)
            return
        if device.role == "control":
            imgui.text_wrapped(S.TARGET_GROUP_HINT)
        for group, label in enumerate(view.group_labels):
            if group:
                same_line_if_fits(checkbox_width(label))
            changed, member = checkbox(f"{label}##{group}", group in device.groups)
            if changed:
                self._run(
                    lambda group=group, member=member: project.beg_dali_set_group(
                        node_id, device.id, group, member
                    )
                )

    def _scenes(
        self, device: DeviceView, node_id: int, project: ProjectService
    ) -> None:
        if not begin_data_table("scenes", 3, _TABLE_FLAGS, scroll_when_narrow=True):
            return
        imgui.table_setup_column(S.SCENE, _STRETCH)
        imgui.table_setup_column(S.IN_SCENE, _FIXED)
        imgui.table_setup_column(S.LEVEL, _FIXED)
        data_table_headers()

        def set_level(scene: int, level: int | None) -> None:
            self._run(
                lambda: project.beg_dali_set_scene(node_id, device.id, scene, level)
            )

        for scene, (name, level) in enumerate(device.scenes[:SCENE_COUNT]):
            imgui.push_id(scene)
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.align_text_to_frame_padding()
            imgui.text(name)
            imgui.table_next_column()
            changed, member = checkbox("##in_scene", level is not None, centred=True)
            if changed:
                set_level(scene, _SCENE_LEVEL if member else None)
            imgui.table_next_column()
            if level is not None:
                self._number_field(
                    f"{node_id}_{device.id}_scene_{scene}",
                    level,
                    (0, 100),
                    lambda value, scene=scene: set_level(scene, value),
                )
            imgui.pop_id()
        imgui.end_table()

    def _parameters(
        self, device: DeviceView, node_id: int, project: ProjectService
    ) -> None:
        if not begin_data_table("parameters", 2, _TABLE_FLAGS, scroll_when_narrow=True):
            return
        imgui.table_setup_column(S.PARAMETER, _STRETCH)
        imgui.table_setup_column(S.VALUE, _STRETCH)
        data_table_headers()
        for section, parameters in device.sections:
            imgui.table_next_row()
            imgui.table_next_column()
            with bold():
                imgui.text_wrapped(section)
            for parameter in parameters:
                imgui.table_next_row()
                imgui.table_next_column()
                imgui.align_text_to_frame_padding()
                imgui.text_wrapped(parameter.name)
                imgui.table_next_column()
                self._value(parameter, device.id, node_id, project)
        imgui.end_table()

    def _value(
        self,
        parameter: ParameterView,
        dali_device: int,
        node_id: int,
        project: ProjectService,
    ) -> None:
        """The field of a parameter: a drop-down of its choices, a checkbox or a number;
        grayed while the app does not let it be changed."""

        def commit(value: int) -> None:
            self._run(
                lambda: project.beg_dali_set_parameter(
                    node_id, dali_device, parameter.key, value
                )
            )

        imgui.begin_disabled(not parameter.enabled)
        try:
            if parameter.kind == "choice":
                values = parameter.choice_values
                shown = (
                    values.index(parameter.value) if parameter.value in values else -1
                )
                imgui.set_next_item_width(-1.0)
                changed, index = combo(
                    f"##{parameter.key}", shown, list(parameter.choices)
                )
                # Choosing what is shown changes nothing.
                if changed and index != shown:
                    commit(values[index])
            elif parameter.kind == "switch":
                changed, on = checkbox(
                    f"##{parameter.key}", parameter.value == 1, centred=True
                )
                if changed:
                    commit(int(on))
            else:
                self._number_field(
                    f"{node_id}_{dali_device}_{parameter.key}",
                    parameter.value,
                    (parameter.minimum, parameter.maximum),
                    commit,
                )
                if parameter.text:
                    imgui.same_line()
                    imgui.text_disabled(parameter.text)
        finally:
            imgui.end_disabled()


def _coloured(kind: str, text: str) -> None:
    imgui.push_style_color(imgui.Col_.text, status_color(kind))
    imgui.text_wrapped(text)
    imgui.pop_style_color()
