"""The parameter window of the editor on a project with equal devices, used with real mouse and
keyboard input. The product is made for these tests."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.ui import (
    configure,
    ip_secure_section,
    ip_settings_section,
)
from editor_gui.widgets import module_table, parameter_widgets
from editor_gui.widgets.tests._tree_input import LEFT, RIGHT, input_context
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.base.api import API_VERSION, PluginAPI
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.namespaces.intermediate import ApplicationProgram
from xknxeditor.prod.application import parse_application_xml

APP = "M-00FA_A-0002-01-0000"
OTHER_APP = "M-00FA_A-0003-01-0000"
_LAMP = f"{APP}_MD-1"


def ref(n: int, app: str = APP) -> str:
    return f"{app}_P-{n}_R-{n}"


def lamp(n: int, parameter: int = 1) -> str:
    """A parameter of lamp ``n``, one of three equal channels."""
    return f"{_LAMP}_M-1_MI-{n}_P-{parameter}_R-{parameter}"


# On the page "Main": "Mode" adds a linked group object when it is not 0, "Other" hides the time
# when it is 9, and a time above 10 needs the mode.
MODE, TIME, OTHER = ref(1), ref(2), ref(3)
# On the page "Texts".
TITLE, NOTE = ref(4), ref(5)


def application(
    app: str = APP,
    *,
    lamps: int = 3,
    many: int = 0,
    more_of_lamps: bool = False,
    highest: int = 100,
) -> ApplicationProgram:
    """The product: two pages and ``lamps``, which are channels of their own. ``many``: a page
    with that many parameters more. ``more_of_lamps``: each has a limit (3) in percent, which
    needs a speed above 10 when it is above 20, a serial number (4) and an age (5) in days that
    are read-only, a delay (6) in minutes, a lock (7), a read-only check box, and a run time (8)
    of up to 100 hours as hh:mm:ss. ``highest``: the highest number, also of minutes."""
    lamp_def = f"{app}_MD-1"
    extra = (
        (3, "Limit", "N", "10", 'SuffixText="%"'),
        (4, "Serial", "T", "AB12", 'Access="Read"'),
        (5, "Age", "N", "8", 'Access="Read" SuffixText="days"'),
        (6, "Delay", "M", "4", ""),
        (7, "Lock", "C", "1", 'Access="Read"'),
        (8, "Run Time", "H", "300", ""),
    )
    extra = extra if more_of_lamps else ()
    lamp_parameters = "".join(
        f'<Parameter Id="{lamp_def}_P-{n}" Name="{name}" Text="{name}"'
        f' ParameterType="{app}_PT-{kind}" Value="{value}" {more} />'
        for n, name, kind, value, more in extra
    )
    lamp_refs = "".join(
        f'<ParameterRef Id="{lamp_def}_P-{n}_R-{n}" RefId="{lamp_def}_P-{n}" />'
        for n, *_ in extra
    )
    lamp_shown = "".join(
        f'<ParameterRefRef RefId="{lamp_def}_P-{n}_R-{n}" />' for n, *_ in extra
    )
    lamp_validation = (
        f"""<ParameterValidations>
<ParameterValidation Id="{lamp_def}_PV-1" Name="LimitNeedsSpeed"
  ValidationFunc="limitNeedsSpeed">
<Parameters><ParameterRefRef RefId="{lamp_def}_P-1_R-1" AliasName="speed" />
<ParameterRefRef RefId="{lamp_def}_P-3_R-3" AliasName="limit" /></Parameters>
</ParameterValidation></ParameterValidations>"""
        if more_of_lamps
        else ""
    )

    def parameter(n: int, name: str, kind: str = "N", value: str = "0") -> str:
        return (
            f'<Parameter Id="{app}_P-{n}" Name="{name}" Text="{name}"'
            f' ParameterType="{app}_PT-{kind}" Value="{value}" />'
        )

    names = {1: "Mode", 2: "Time", 3: "Other"}
    more = range(100, 100 + many)
    parameters = (
        "".join(parameter(n, name) for n, name in names.items())
        + parameter(4, "Title", "T", "Hall")
        + parameter(5, "Note", "T", "")
        + "".join(parameter(n, f"Value {n}") for n in more)
    )
    refs = "".join(
        f'<ParameterRef Id="{ref(n, app)}" RefId="{app}_P-{n}" />'
        for n in (1, 2, 3, 4, 5, *more)
    )

    def shown(*numbers: int) -> str:
        return "".join(f'<ParameterRefRef RefId="{ref(n, app)}" />' for n in numbers)

    many_page = (
        f'<ParameterBlock Id="{app}_PB-9" Text="Many">{shown(*more)}</ParameterBlock>'
        if many
        else ""
    )
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
<ApplicationProgram Id="{app}" ApplicationNumber="2" ApplicationVersion="1"
  ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Timer"
  LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
  DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
<Static>
<ParameterTypes>
<ParameterType Id="{app}_PT-N" Name="N">
<TypeNumber SizeInBit="32" Type="unsignedInt" minInclusive="0" maxInclusive="{highest}" />
</ParameterType>
<ParameterType Id="{app}_PT-T" Name="T"><TypeText SizeInBit="160" /></ParameterType>
<ParameterType Id="{app}_PT-M" Name="M">
<TypeTime SizeInBit="32" Unit="Minutes" minInclusive="0" maxInclusive="{highest}" />
</ParameterType>
<ParameterType Id="{app}_PT-H" Name="H">
<TypeTime SizeInBit="24" Unit="Seconds" UIHint="Duration_hhmmss" minInclusive="0"
  maxInclusive="360000" />
</ParameterType>
<ParameterType Id="{app}_PT-C" Name="C">
<TypeNumber SizeInBit="1" Type="unsignedInt" minInclusive="0" maxInclusive="1"
  UIHint="CheckBox" />
</ParameterType>
</ParameterTypes>
<Parameters>{parameters}</Parameters>
<ParameterRefs>{refs}</ParameterRefs>
<ComObjectTable>
<ComObject Id="{app}_O-1" Name="O1" Text="Switch" Number="1" FunctionText="On/Off"
  ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag="Enabled"
  TransmitFlag="Enabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled" />
</ComObjectTable>
<ComObjectRefs><ComObjectRef Id="{app}_O-1_R-1" RefId="{app}_O-1" /></ComObjectRefs>
<ParameterValidations>
<ParameterValidation Id="{app}_PV-1" Name="TimeNeedsMode" ValidationFunc="timeNeedsMode">
<Parameters><ParameterRefRef RefId="{ref(1, app)}" AliasName="mode" />
<ParameterRefRef RefId="{ref(2, app)}" AliasName="time" /></Parameters>
</ParameterValidation></ParameterValidations>
<Script>
function timeNeedsMode(input, changed, value) {{
  return input.time &lt;= 10 || input.mode != 0 ? true : "needs the mode";
}}
function limitNeedsSpeed(input, changed, value) {{
  return input.limit &lt;= 20 || input.speed > 10 ? true : "needs more speed";
}}
</Script>
</Static>
<ModuleDefs><ModuleDef Id="{lamp_def}" Name="Lamp">
<Static>
<Parameters>
<Parameter Id="{lamp_def}_P-1" Name="Speed" Text="Speed" ParameterType="{app}_PT-N" Value="5" />
<Parameter Id="{lamp_def}_P-2" Name="Place" Text="Place" ParameterType="{app}_PT-T" Value="" />
{lamp_parameters}</Parameters>
<ParameterRefs>
<ParameterRef Id="{lamp_def}_P-1_R-1" RefId="{lamp_def}_P-1" />
<ParameterRef Id="{lamp_def}_P-2_R-2" RefId="{lamp_def}_P-2" />
{lamp_refs}</ParameterRefs>
{lamp_validation}
</Static>
<Dynamic><Channel Id="{lamp_def}_CH-1" Number="1" Name="Lamp" Text="Lamp">
<ParameterBlock Id="{lamp_def}_PB-1" Text="Lamp Settings">
<ParameterRefRef RefId="{lamp_def}_P-1_R-1" /><ParameterRefRef RefId="{lamp_def}_P-2_R-2" />
{lamp_shown}</ParameterBlock></Channel></Dynamic>
</ModuleDef></ModuleDefs>
<Dynamic>
<ChannelIndependentBlock>
<ParameterBlock Id="{app}_PB-1" Text="Main">
{shown(1, 3)}
<choose ParamRefId="{ref(3, app)}"><when test="!=9">{shown(2)}</when></choose>
<choose ParamRefId="{ref(1, app)}"><when test="!=0">
<ComObjectRefRef RefId="{app}_O-1_R-1" /></when></choose>
</ParameterBlock>
<ParameterBlock Id="{app}_PB-2" Text="Texts">{shown(4, 5)}</ParameterBlock>
{many_page}
</ChannelIndependentBlock>
<Repeat Id="{app}_X-1" Name="Lamps" Count="{lamps}">
<Module Id="{lamp_def}_M-1" RefId="{lamp_def}" /></Repeat>
</Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""
    return parse_application_xml(xml.encode(), "M-00FA")[0]


Rect = tuple[float, float, float, float]


class ParameterWindow:
    """The panel "editor" of the project plugin in a window, with the notices it shows. ``rects``
    has where each item was drawn last, by its label or, for a page, by its text; ``pages`` the
    pages in the tree by their keys, which find them in ``rects`` too."""

    def __init__(
        self, tmp_path: Path, rects: dict[str, Rect], pages: dict[str, str]
    ) -> None:
        self.rects = rects
        self.pages = pages
        self.warned: list[str] = []
        self.notified: list[str] = []
        self.texts: list[str] = []
        self.hints: dict[str, str] = {}
        # The text of each field.
        self.shown: dict[str, str] = {}
        catalog = CatalogService(tmp_path / "c.xknxcatalog")
        self.project = ProjectService(catalog)
        self.project.set_logger(Logger(LogService(), "project"))
        self.project.new(tmp_path / "p.xknx")
        api = PluginAPI(
            API_VERSION,
            self.project,
            catalog,
            ConnectionService(),
            LogService(),
            notify=self.notified.append,
            warn=self.warned.append,
        )
        api.operations = OperationsService(api)
        self.plugin = ProjectPlugin(api)
        self.panel: Any = self.plugin._configure_panel  # pyright: ignore[reportPrivateUsage]
        self.draw: Callable[[], None] = self.panel.render

    def add(self, name: str, app: ApplicationProgram) -> int:
        node_id = self.project.add_device("P-1", f"HP-{app.id}", name, app)
        assert node_id is not None
        return node_id

    def device(self, node_id: int) -> Device:
        device = self.project.find_device_by_node_id(node_id)
        assert device is not None
        return device

    def values(self, ref_id: str) -> list[str | None]:
        """The parameter's value in every device, in the order they were added."""
        devices = sorted(self.project.devices, key=lambda d: d.node_id)
        return [d.get_param_value(ref_id) for d in devices]

    def select(self, *node_ids: int) -> None:
        """Select devices in the tree, the first one is shown."""
        self.project.set_multi_selection(node_ids[0], list(node_ids))
        self.frames(3)

    @property
    def differing(self) -> list[str]:
        """The labels of the fields shown as "<differs>"."""
        return [label for label, hint in self.hints.items() if hint == "<differs>"]

    @property
    def steps(self) -> int:
        return len(self.project.history())

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            imgui.get_io().delta_time = 1 / 60
            imgui.new_frame()
            self.rects.clear()
            self.pages.clear()
            self.texts.clear()
            self.hints.clear()
            self.shown.clear()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(1000, 700))
            imgui.begin("Editor")
            self.draw()
            imgui.end()
            imgui.end_frame()

    def open_channels(self) -> None:
        """The tab "Channels" with its table open."""
        self.click("editor_tab_modules")
        self.click(next(label for label in self.rects if "##mod_" in label), x=0.1)

    def cell(self, node_id: int, n: int, parameter: int = 1) -> str:
        """The label of a lamp's field in the table of the channels."""
        return f"##mt_{node_id}_{_LAMP}_M-1_{n}_P-{parameter}_R-{parameter}"

    def field(self, node_id: int, ref_id: str) -> str:
        """The label of a parameter's field."""
        return f"##{node_id}_{ref_id}"

    def shown_fields(self, node_id: int) -> set[str]:
        """The parameters whose fields are drawn for the device."""
        start = f"##{node_id}_"
        return {label.removeprefix(start) for label in self.rects if start in label}

    def click(self, label: str, x: float = 0.5, button: int = LEFT) -> None:
        self.press(label, x, button)
        imgui.get_io().add_mouse_button_event(button, False)
        self.frames(3)

    def press(self, label: str, x: float = 0.5, button: int = LEFT) -> None:
        left, top, right, bottom = self.rects[label]
        io = imgui.get_io()
        io.add_mouse_pos_event(left + (right - left) * x, (top + bottom) / 2)
        self.frames(2)
        io.add_mouse_button_event(button, True)
        self.frames()

    def key(self, key: imgui.Key, *held: imgui.Key) -> None:
        io = imgui.get_io()
        for modifier in held:
            io.add_key_event(modifier, True)
        io.add_key_event(key, True)
        self.frames()
        io.add_key_event(key, False)
        for modifier in held:
            io.add_key_event(modifier, False)
        self.frames(2)

    def type(self, label: str, text: str) -> None:
        """Type ``text`` in place of a field's text, and stay in the field."""
        self.click(label, x=0.1)
        self.key(imgui.Key.a, imgui.Key.mod_ctrl)
        self.key(imgui.Key.delete)
        imgui.get_io().add_input_characters_utf8(text)
        self.frames(2)

    def enter(self, label: str, text: str) -> None:
        self.type(label, text)
        self.key(imgui.Key.enter)

    def reset(self, label: str) -> None:
        """Right-click a field and choose "Reset to Default"."""
        self.click(label, x=0.1, button=RIGHT)
        self.click("Reset to Default")


_ITEMS = (
    "input_text",
    "input_text_with_hint",
    "input_text_multiline",
    "button",
    "selectable",
    "menu_item",
    "begin_tab_item",
    "tree_node_ex",
    "checkbox",
)


@contextmanager
def open_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[ParameterWindow]:
    rects: dict[str, Rect] = {}
    pages: dict[str, str] = {}

    def noted(real: Callable[..., Any]) -> Callable[..., Any]:
        def item(label: str, *args: Any, **kwargs: Any) -> Any:
            result = real(label, *args, **kwargs)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            # A tab is found by its id, a page by its text.
            text, _, name = label.partition("###")
            key = name if name.startswith("editor_tab") else text.strip()
            rects[key] = (low.x, low.y, high.x, high.y)
            if real is tree_node:
                pages[name] = key
                rects[name] = rects[key]
            return result

        return item

    tree_node = imgui.tree_node_ex
    for name in _ITEMS:
        monkeypatch.setattr(imgui, name, noted(getattr(imgui, name)))
    monkeypatch.setattr(
        module_table, "collapsing_header", noted(module_table.collapsing_header)
    )
    for module, *names in (
        (configure, "begin_combo", "checkbox", "collapsing_header"),
        (ip_secure_section, "checkbox", "collapsing_header"),
        (ip_settings_section, "radio_button", "collapsing_header"),
    ):
        for name in names:
            monkeypatch.setattr(module, name, noted(getattr(module, name)))
    # What the pages of a test before are kept as, by the same device ids.
    for name in ("_selected_pages", "_page_cache", "_display_width_cache"):
        monkeypatch.setattr(parameter_widgets, name, {})
    monkeypatch.setattr(parameter_widgets, "_shown_page", [])
    with input_context():
        # Ctrl is the shortcut key on every system.
        imgui.get_io().config_mac_osx_behaviors = False
        window = ParameterWindow(tmp_path, rects, pages)

        def noting(real: Callable[[str], None]) -> Callable[[str], None]:
            def text(value: str) -> None:
                window.texts.append(value)
                real(value)

            return text

        for name in ("text", "text_disabled", "text_unformatted", "text_wrapped"):
            monkeypatch.setattr(imgui, name, noting(getattr(imgui, name)))

        plain = imgui.input_text

        def input_text(label: str, value: str, *args: Any) -> Any:
            window.shown[label] = value
            return plain(label, value, *args)

        monkeypatch.setattr(imgui, "input_text", input_text)
        with_hint = imgui.input_text_with_hint

        def input_text_with_hint(label: str, hint: str, *args: Any) -> Any:
            window.hints[label] = hint
            return with_hint(label, hint, *args)

        monkeypatch.setattr(imgui, "input_text_with_hint", input_text_with_hint)
        yield window
        window.project.close()
