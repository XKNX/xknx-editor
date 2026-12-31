"""The Griesser JAX tab of the device editor: the configuration Griesser's JAX app made for a JAX
actuator, read only (the project service's ``griesser_jax``)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.theme import status_color
from editor_gui.widgets.fonts import bold
from editor_gui.widgets.tables import begin_data_table, data_table_headers
from editor_gui.widgets.tree import collapsing_header, node_label, tree_node
from xknxeditor.app.plugins.project.griesser_jax.strings import S
from xknxeditor.vendor.griesser import jax

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.app.plugins.project.service_mixins.griesser_jax import (
        JaxFunction,
        JaxIo,
        JaxSetting,
        JaxSummary,
    )

_TABLE_FLAGS = imgui.TableFlags_.borders_inner_h | imgui.TableFlags_.row_bg
_FIXED = imgui.TableColumnFlags_.width_fixed
_STRETCH = imgui.TableColumnFlags_.width_stretch

# Durations by their largest whole unit.
_DURATIONS = ((3_600_000, "h"), (60_000, "min"), (1000, "s"))


def duration_text(ms: int) -> str:
    for size, unit in _DURATIONS:
        if ms >= size and ms % size == 0:
            return f"{ms // size} {unit}"
    return f"{ms / 1000:g} s" if ms >= 1000 else f"{ms} ms"


def value_text(setting: JaxSetting) -> str:
    """A setting's value as the tab shows it."""
    value = setting.value
    if isinstance(value, bool):
        text = S.YES if value else S.NO
    elif value is None:
        text = ""
    elif isinstance(value, int) and setting.unit == "ms":
        text = duration_text(value)
    else:
        text = str(value)
        if setting.known and isinstance(value, str):
            text = S.value(setting.key, value)
        if setting.unit:
            text = f"{text} {setting.unit}"
    return f"{text} ({setting.detail})" if setting.detail else text


def ranges_text(numbers: Sequence[int]) -> str:
    """Numbers in a row as a range: "1-3, 5"."""
    parts: list[str] = []
    start = previous = None
    for number in [*sorted(numbers), None]:
        if previous is not None and number == previous + 1:
            previous = number
            continue
        if start is not None:
            parts.append(str(start) if start == previous else f"{start}-{previous}")
        start = previous = number
    return ", ".join(parts)


def size_text(bits: int) -> str:
    """A size as the group object lists show it ("1 Bit", "2 Bytes")."""
    if bits < 8:
        return f"{bits} Bit"
    count = bits // 8
    return f"{count} Byte" if count == 1 else f"{count} Bytes"


# A row of a settings table: label, value, whether it is a heading of the rows below.
type _Row = tuple[str, str, bool]


def setting_rows(settings: Sequence[JaxSetting]) -> tuple[_Row, ...]:
    """The rows of settings, each group of known ones under its heading."""
    rows: list[_Row] = []
    group = ""
    for setting in settings:
        if setting.known:
            key = setting.key.partition(".")[0]
            if key != group and key in S.GROUPS:
                rows.append((S.group(setting.key), "", True))
            group = key
            label = S.setting(setting.key)
        else:
            label = setting.key
        rows.append((label, value_text(setting), False))
    return tuple(rows)


@dataclass(frozen=True, slots=True)
class _Io:
    kind: str
    number: str
    group_object: int | None
    name: str
    settings: tuple[_Row, ...]


def _io(io: JaxIo) -> _Io:
    return _Io(
        kind=S.io_kind(io.kind),
        number="" if io.number is None else str(io.number),
        group_object=io.group_object,
        name=io.name or io.description,
        settings=setting_rows(io.settings),
    )


@dataclass(frozen=True, slots=True)
class _Function:
    ident: str
    label: str
    shared: str
    settings: tuple[_Row, ...]
    inputs: tuple[_Io, ...]
    outputs: tuple[_Io, ...]
    children: tuple[_Function, ...]


def _function(function: JaxFunction) -> _Function:
    kind = S.function_kind(function.kind)
    channels = function.channels
    return _Function(
        ident=f"function_{function.ref_id}",
        label=f"{kind}: {function.description}" if function.description else kind,
        shared=S.shared(ranges_text(channels), len(channels))
        if function.shared
        else "",
        settings=setting_rows(function.settings),
        inputs=tuple(_io(i) for i in function.inputs),
        outputs=tuple(_io(o) for o in function.outputs),
        children=tuple(_function(c) for c in function.children),
    )


@dataclass(frozen=True, slots=True)
class _Channel:
    number: int
    title: str
    functions: tuple[_Function, ...]


@dataclass(frozen=True, slots=True)
class _GroupObject:
    number: int
    size: str
    name: str
    function: str
    channels: str


@dataclass(frozen=True, slots=True)
class View:
    """The texts of the tab, made once for each summary."""

    status: tuple[tuple[str, str, str], ...]
    # Texts with the kind of their colour ("warning", "error").
    warnings: tuple[tuple[str, str], ...]
    device: tuple[_Row, ...]
    local_inputs: tuple[_Io, ...]
    leds: tuple[_Io, ...]
    channels: tuple[_Channel, ...]
    group_objects: tuple[_GroupObject, ...]
    capabilities: tuple[tuple[str, str], ...]
    # The database id of the device's group object by its number.
    objects: dict[int, int]


def _stored_text(summary: JaxSummary) -> str:
    if not summary.stored:
        return S.NOT_STORED
    app = summary.config_app
    return S.STORED_HERE if app in (None, "DCA") else S.OTHER_APP.format(app=app)


def _warnings(summary: JaxSummary) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    if summary.in_sync is False:
        found.append((S.NOT_IN_SYNC_WARNING, "warning"))
    if summary.parameters_error:
        found.append(
            (S.PARAMETERS_UNREADABLE.format(error=summary.parameters_error), "error")
        )
    if summary.error:
        version = summary.storage_version
        if version is not None and 0 < version < jax.STORAGE_VERSION:
            text = S.OLDER_STORAGE.format(version=version)
        elif version is not None and version > jax.STORAGE_VERSION:
            text = S.NEWER_STORAGE.format(version=version)
        else:
            text = S.UNREADABLE.format(error=summary.error)
        found.append((text, "error"))
    return found


def view_of(summary: JaxSummary, device: Device) -> View:
    status: list[tuple[str, str, str]] = [
        (S.MODE, S.MODE_APP if summary.app_mode else S.MODE_CLASSIC, ""),
        (S.STORED, _stored_text(summary), ""),
    ]
    if summary.storage_version:
        status.append((S.STORAGE_VERSION, str(summary.storage_version), ""))
    if summary.app_version:
        status.append((S.APP_VERSION, summary.app_version, ""))
    if summary.in_sync is not None:
        status.append(
            (S.PARAMETERS, S.IN_SYNC, "success")
            if summary.in_sync
            else (S.PARAMETERS, S.NOT_IN_SYNC, "warning")
        )
    channels: list[_Channel] = []
    for channel in summary.channels:
        title = S.CHANNEL.format(number=channel.number)
        if channel.name:
            title = f"{title}: {channel.name}"
        if not channel.active:
            title = f"{title} ({S.INACTIVE})"
        functions = tuple(_function(f) for f in channel.functions)
        channels.append(_Channel(channel.number, title, functions))
    return View(
        status=tuple(status),
        warnings=tuple(_warnings(summary)),
        device=setting_rows(summary.device_settings),
        local_inputs=tuple(_io(i) for i in summary.local_inputs),
        leds=tuple(_io(o) for o in summary.leds),
        channels=tuple(channels),
        group_objects=tuple(
            _GroupObject(
                number=go.number,
                size=size_text(go.bit_size),
                name=go.name,
                function=go.function,
                channels=ranges_text(go.channels),
            )
            for go in summary.group_objects
        ),
        capabilities=tuple((str(c.bit), c.name) for c in summary.capabilities),
        objects={
            co.number: co.db_id for co in device.com_objects if co.db_id is not None
        },
    )


class GriesserJaxPanel:
    def __init__(self) -> None:
        self._summary: JaxSummary | None = None
        self._view: View | None = None
        self._show: Callable[[int], object] = lambda _id: None

    def render(self, device: Device, project: ProjectService) -> None:
        try:
            summary = project.griesser_jax(device.node_id)
        except ValueError as exc:
            imgui.text_wrapped(str(exc))
            return
        # The summary is shared until the next change, so the texts are made once for it.
        if summary is not self._summary or self._view is None:
            self._summary, self._view = summary, view_of(summary, device)
        view = self._view
        self._show = project.request_group_object
        imgui.push_id(f"griesser_jax_{device.node_id}")
        try:
            self._render(view)
        finally:
            imgui.pop_id()

    def _render(self, view: View) -> None:
        _status(view)
        if (view.device or view.local_inputs or view.leds) and collapsing_header(
            f"{S.DEVICE}###device"
        ):
            imgui.push_id("device")
            _settings_table("settings", view.device)
            self._io_section("local_inputs", S.LOCAL_INPUTS, view.local_inputs)
            self._io_section("leds", S.LEDS, view.leds)
            imgui.pop_id()
        for channel in view.channels:
            if not collapsing_header(f"{channel.title}###channel_{channel.number}"):
                continue
            imgui.push_id(f"channel_{channel.number}")
            if channel.functions:
                imgui.text_disabled(S.HIGH_PRIORITY)
                for function in channel.functions:
                    self._function(function)
                imgui.text_disabled(S.LOW_PRIORITY)
            else:
                imgui.text_wrapped(S.NO_FUNCTIONS)
            imgui.pop_id()
        if view.group_objects and collapsing_header(
            f"{S.GROUP_OBJECTS} ({len(view.group_objects)})###group_objects"
        ):
            imgui.text_wrapped(S.GROUP_OBJECTS_HINT)
            self._group_objects(view)
        if view.capabilities and collapsing_header(
            f"{S.FIRMWARE_MODULES}###firmware_modules"
        ):
            imgui.text_wrapped(S.FIRMWARE_MODULES_HINT)
            _capabilities(view.capabilities)

    def _function(self, function: _Function) -> None:
        if not tree_node(node_label(function.label, function.ident)):
            return
        imgui.push_id(function.ident)
        if function.shared:
            imgui.text_wrapped(function.shared)
        _settings_table("settings", function.settings)
        self._io_section("inputs", S.INPUTS, function.inputs)
        self._io_section("outputs", S.OUTPUTS, function.outputs)
        for child in function.children:
            self._function(child)
        imgui.pop_id()
        imgui.tree_pop()

    def _object_cell(self, number: int | None) -> None:
        """A group object's number: a click shows it in the Group Objects tab."""
        if number is None:
            return
        db_id = self._view.objects.get(number) if self._view is not None else None
        if imgui.selectable(f"{number}##object_{number}", False)[0] and db_id:
            self._show(db_id)
        imgui.set_item_tooltip(S.SHOW_OBJECT if db_id else S.OBJECT_NOT_SHOWN)

    def _io_section(self, str_id: str, title: str, ios: tuple[_Io, ...]) -> None:
        if not ios:
            return
        with bold():
            imgui.text(title)
        if not begin_data_table(str_id, 5, _TABLE_FLAGS, scroll_when_narrow=True):
            return
        imgui.table_setup_column(S.KIND, _FIXED)
        imgui.table_setup_column(S.NUMBER, _FIXED)
        imgui.table_setup_column(S.GROUP_OBJECT, _FIXED)
        imgui.table_setup_column(S.NAME, _STRETCH, 1.0)
        imgui.table_setup_column(S.SETTING, _STRETCH, 1.0)
        data_table_headers()
        for index, io in enumerate(ios):
            imgui.push_id(index)
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.text(io.kind)
            imgui.table_next_column()
            imgui.text(io.number)
            imgui.table_next_column()
            self._object_cell(io.group_object)
            imgui.table_next_column()
            imgui.text_wrapped(io.name)
            imgui.table_next_column()
            for label, value, _heading in io.settings:
                imgui.text_wrapped(f"{label}: {value}")
            imgui.pop_id()
        imgui.end_table()

    def _group_objects(self, view: View) -> None:
        if not begin_data_table(
            "group_objects", 5, _TABLE_FLAGS, scroll_when_narrow=True
        ):
            return
        imgui.table_setup_column(S.NUMBER, _FIXED)
        imgui.table_setup_column(S.SIZE, _FIXED)
        imgui.table_setup_column(S.NAME, _STRETCH, 2.0)
        imgui.table_setup_column(S.FUNCTION, _STRETCH, 1.0)
        imgui.table_setup_column(S.CHANNELS, _FIXED)
        data_table_headers()
        for go in view.group_objects:
            imgui.table_next_row()
            imgui.table_next_column()
            self._object_cell(go.number)
            imgui.table_next_column()
            imgui.text(go.size)
            imgui.table_next_column()
            imgui.text_wrapped(go.name)
            imgui.table_next_column()
            imgui.text_wrapped(go.function)
            imgui.table_next_column()
            imgui.text(go.channels)
        imgui.end_table()


def _status(view: View) -> None:
    if begin_data_table("status", 2, imgui.TableFlags_.none, scroll_when_narrow=True):
        imgui.table_setup_column("##label", _FIXED)
        imgui.table_setup_column("##value", _STRETCH)
        for label, value, color in view.status:
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.text(label)
            imgui.table_next_column()
            if color:
                imgui.push_style_color(imgui.Col_.text, status_color(color))
            imgui.text_wrapped(value)
            if color:
                imgui.pop_style_color()
        imgui.end_table()
    for text, color in view.warnings:
        imgui.push_style_color(imgui.Col_.text, status_color(color))
        imgui.text_wrapped(text)
        imgui.pop_style_color()


def _settings_table(str_id: str, rows: tuple[_Row, ...]) -> None:
    if not rows or not begin_data_table(
        str_id, 2, _TABLE_FLAGS, scroll_when_narrow=True
    ):
        return
    imgui.table_setup_column(S.SETTING, _FIXED)
    imgui.table_setup_column(S.VALUE, _STRETCH)
    data_table_headers()
    for label, value, heading in rows:
        imgui.table_next_row()
        imgui.table_next_column()
        if heading:
            with bold():
                imgui.text(label)
            continue
        imgui.text(label)
        imgui.table_next_column()
        imgui.text_wrapped(value)
    imgui.end_table()


def _capabilities(capabilities: tuple[tuple[str, str], ...]) -> None:
    if not begin_data_table(
        "firmware_modules", 2, _TABLE_FLAGS, scroll_when_narrow=True
    ):
        return
    imgui.table_setup_column(S.NUMBER, _FIXED)
    imgui.table_setup_column(S.NAME, _STRETCH)
    data_table_headers()
    for bit, name in capabilities:
        imgui.table_next_row()
        imgui.table_next_column()
        imgui.text(bit)
        imgui.table_next_column()
        imgui.text(name)
    imgui.end_table()
