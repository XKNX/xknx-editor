"""The whole editor in the browser UI on a phone's screen, used with nothing but what a finger and
the phone's keyboard send (or with a mouse, on a screen of any size). It runs in a process of its own (see :func:`run_app`): the app and
hello_imgui leave more behind than a test may."""

from __future__ import annotations

import io
import json
import os
import sys
import time
import traceback
import zipfile
from collections.abc import Callable, Generator
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from editor_gui.classic import KnxGuiApp
    from editor_gui.web.server import WebHub
    from editor_gui.web.touch import TouchGestures

SCREEN = (375, 667)
_PRODUCT_FILE = (
    Path(__file__).parents[5]
    / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)
APP = "M-0008_A-7072-21-5CC3-O000A"
# A script of a test: it uses the app and yields the number of frames to let pass.
Steps = Generator[int]

_TYPES = {
    "Text": '<TypeText SizeInBit="160" />',
    "Number": '<TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="200" />',
    "Checkbox": '<TypeNumber SizeInBit="1" Type="unsignedInt" minInclusive="0" maxInclusive="1" UIHint="CheckBox" />',
    "Slider": '<TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="100" UIHint="Slider" />',
    "Radio": '<TypeRestriction Base="Value" SizeInBit="8"><Enumeration Text="Left" Value="0" Id="{id}_EN-0" /><Enumeration Text="Right" Value="1" Id="{id}_EN-1" /></TypeRestriction>',
    "Choice": '<TypeRestriction Base="Value" SizeInBit="8"><Enumeration Text="Red" Value="0" Id="{id}_EN-0" /><Enumeration Text="Green" Value="1" Id="{id}_EN-1" /><Enumeration Text="Blue" Value="2" Id="{id}_EN-2" /></TypeRestriction>',
    "Float": '<TypeFloat Encoding="IEEE-754 Single" minInclusive="0" maxInclusive="100" />',
    "Time": '<TypeTime SizeInBit="16" Unit="Seconds" minInclusive="0" maxInclusive="7200" UIHint="Duration_hhmmss" />',
    "Color": '<TypeColor Space="RGB" />',
    "Date": '<TypeDate Encoding="DPT 11" />',
}
VALUES = {
    "Text": "Hall",
    "Number": "10",
    "Checkbox": "0",
    "Slider": "0",
    "Radio": "0",
    "Choice": "0",
    "Float": "1",
    "Time": "60",
    "Color": "#FF0000",
    "Date": "2026-12-24",
}


def ref(kind: str) -> str:
    """The parameter of this kind."""
    n = list(_TYPES).index(kind)
    return f"{APP}_P-{n}_R-{n}"


def _application() -> bytes:
    types = parameters = refs = shown = ""
    for n, (kind, body) in enumerate(_TYPES.items()):
        type_id = f"{APP}_PT-{n}"
        types += (
            f'<ParameterType Id="{type_id}" Name="T{n}">'
            f"{body.format(id=type_id)}</ParameterType>"
        )
        parameters += (
            f'<Parameter Id="{APP}_P-{n}" Name="{kind}" ParameterType="{type_id}"'
            f' Text="{kind}" Value="{VALUES[kind]}" />'
        )
        refs += f'<ParameterRef Id="{ref(kind)}" RefId="{APP}_P-{n}" />'
        shown += f'<ParameterRefRef RefId="{ref(kind)}" />'
    flags = (
        'ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag="Enabled"'
        ' TransmitFlag="Enabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled"'
    )
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-0008"><ApplicationPrograms>
<ApplicationProgram Id="{APP}" ApplicationNumber="28786" ApplicationVersion="33"
  ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Touch"
  LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
  DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
<Static><ParameterTypes>{types}</ParameterTypes><Parameters>{parameters}</Parameters>
<ParameterRefs>{refs}</ParameterRefs><ComObjectTable>
<ComObject Id="{APP}_O-1" Name="Lamp" Text="Lamp" Number="1" FunctionText="Switch"
  ObjectSize="1 Bit" DatapointType="DPST-1-1" {flags} /></ComObjectTable>
<ComObjectRefs><ComObjectRef Id="{APP}_O-1_R-1" RefId="{APP}_O-1" /></ComObjectRefs></Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{APP}_PB-1" Text="Main">
{shown}<ComObjectRefRef RefId="{APP}_O-1_R-1" /></ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>""".encode()


def _product() -> tuple[bytes, bytes]:
    """A product file with a parameter of each kind, and the master data in it."""
    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(_PRODUCT_FILE) as real,
        zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as made,
    ):
        for name in real.namelist():
            if "Baggages" not in name and not name.endswith(".signature"):
                own = name == f"M-0008/{APP}.xml"
                made.writestr(name, _application() if own else real.read(name))
        master = real.read("knx_master.xml")
    return buffer.getvalue(), master


class Phone:
    """The app on the phone. ``rects`` has where each item was drawn in the last frame, by its
    label, as far as it can be seen."""

    def __init__(
        self,
        app: KnxGuiApp,
        hub: WebHub,
        clock: list[float],
        fingers: list[TouchGestures],
    ) -> None:
        self.app = app
        self._clock = clock
        self._fingers = fingers
        self.hub = hub
        from editor_gui.web.server import _Client

        self._page: Any = _Client(cast("Any", None))  # nothing is sent to it
        self.rects: dict[str, tuple[float, float, float, float]] = {}
        self.drawing: dict[str, tuple[float, float, float, float]] = {}
        self.sent: set[str] = set()

    @property
    def project(self) -> Any:
        return self.app._project_service  # pyright: ignore[reportPrivateUsage]

    @property
    def touching(self) -> bool:
        """The app takes a finger to be down, or its content still moves: it draws all the
        time then."""
        return self._fingers[0].active

    # What the page sends (web/static/client.js), as the server receives it.

    def send(self, **event: Any) -> None:
        self.sent.add(event["t"])
        hub: Any = self.hub
        hub._controller = self._page  # connected, again after a lost connection
        hub._receive(self._page, json.dumps([event]))

    def finger(self, phase: str, x: float, y: float) -> None:
        self.send(t="touch", p=phase, x=x, y=y, ms=self._clock[0] * 1000)

    def lose_connection(self) -> None:
        """The page is gone, without a word about the finger on it."""
        hub: Any = self.hub
        hub._loop.call_soon_threadsafe(hub._on_disconnect, self._page)

    def show_on(self, width: float, height: float) -> Steps:
        """The browser's window gets this size."""
        self.send(t="size", w=width, h=height, r=1)
        yield 4

    # What the user does

    def click_at(self, x: float, y: float) -> Steps:
        """With the mouse."""
        self.send(t="move", x=x, y=y)
        yield 2
        self.send(t="button", b=0, d=True)
        yield 2
        self.send(t="button", b=0, d=False)
        yield 6

    def click(self, text: str) -> Steps:
        yield from self.wait(text)
        yield from self.click_at(*self.middle(text))

    def find(self, text: str) -> str | None:
        """The label drawn now with this text: the whole of it, or what is shown of it."""
        for label in self.rects:
            if text in (label, label.split("##")[0]):
                return label
        return None

    def middle(self, text: str) -> tuple[float, float]:
        label = self.find(text)
        if label is None:
            raise AssertionError(f"{text!r} is not shown, but {sorted(self.rects)}")
        x0, y0, x1, y1 = self.rects[label]
        return (x0 + x1) / 2, (y0 + y1) / 2

    def until(self, true: Callable[[], bool], what: str) -> Steps:
        """Wait for what the app does in the background; long enough on any computer."""
        deadline = time.monotonic() + 60
        while not true():
            if time.monotonic() > deadline:
                raise AssertionError(f"{what} did not come, but {sorted(self.rects)}")
            time.sleep(0.002)  # the threads that work for it get their turn
            yield 1

    def wait(self, text: str) -> Steps:
        yield from self.until(lambda: self.find(text) is not None, repr(text))
        yield 6  # windows settle for a few frames
        self.middle(text)

    def tap(self, text: str) -> Steps:
        yield from self.wait(text)
        yield from self.tap_at(*self.middle(text))

    def tap_at(self, x: float, y: float, rest: int = 2) -> Steps:
        """The finger is down for ``rest`` frames."""
        self.finger("down", x, y)
        yield rest
        self.finger("up", x, y)
        yield 12

    def hold(self, text: str) -> Steps:
        yield from self.wait(text)
        x, y = self.middle(text)
        self.finger("down", x, y)
        yield 2
        self.send(t="touch", p="hold")
        yield 2
        self.finger("up", x, y)
        yield 12

    def swipe(self, start: tuple[float, float], dx: float, dy: float) -> Steps:
        x, y = start
        self.finger("down", x, y)
        yield 2
        for step in range(1, 11):
            self.finger("move", x + dx * step / 10, y + dy * step / 10)
            yield 1
        yield 10  # at rest: no momentum
        self.finger("up", x + dx, y + dy)
        yield 6

    def scroll_to(self, text: str) -> Steps:
        """Swipe the parameter page up until the item can be seen whole."""
        for _ in range(20):
            if (label := self.find(text)) is not None:
                _, y0, _, y1 = self.rects[label]
                if y1 < SCREEN[1] - 45 and y1 - y0 > 12:
                    return
            # Left of the scroll bar, over names and fields alike.
            yield from self.swipe((300, 600), 0, -40)
        self.middle(text)

    def type(self, text: str) -> Steps:
        """Replace the text of the field tapped, with the keys of the phone's keyboard, and
        confirm."""
        assert self.hub.text_input, "the phone shows no keyboard"
        for key in ["End", *["Backspace"] * 24]:
            self.send(t="key", code=key, d=True)
            yield 1
            self.send(t="key", code=key, d=False)
            yield 1
        self.send(t="text", s=text)
        yield 3
        self.send(t="key", code="Enter", d=True)
        yield 2
        self.send(t="key", code="Enter", d=False)
        yield 8


# imgui's items a test looks for by their label.
_ITEMS = (
    "button",
    "small_button",
    "arrow_button",
    "invisible_button",
    "selectable",
    "checkbox",
    "radio_button",
    "menu_item",
    "begin_menu",
    "begin_combo",
    "begin_tab_item",
    "tree_node_ex",
    "input_text",
    "input_text_with_hint",
    "input_text_multiline",
    "slider_float",
    "text",
    "text_unformatted",
    "text_colored",
)


def _note_items(phone: Phone) -> None:
    from imgui_bundle import imgui

    def noted(real: Callable[..., Any]) -> Callable[..., Any]:
        def item(*args: Any, **kwargs: Any) -> Any:
            result = real(*args, **kwargs)
            label = args[1] if real is text_colored else args[0]
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            window = imgui.internal.get_current_window()
            if real is begin_menu and result:
                window = window.parent_window
            clip = window.clip_rect
            seen = (
                max(low.x, clip.min.x),
                max(low.y, clip.min.y),
                min(high.x, clip.max.x),
                min(high.y, clip.max.y),
            )
            if seen[2] - seen[0] > 4 and seen[3] - seen[1] > 4 and not window.hidden:
                phone.drawing[label] = seen
                if real is menu_item:  # a tab can have the same label
                    phone.drawing[f"menu:{label}"] = seen
            return result

        return item

    begin_menu, menu_item = imgui.begin_menu, imgui.menu_item
    text_colored = imgui.text_colored
    for name in _ITEMS:
        setattr(imgui, name, noted(getattr(imgui, name)))


def _note_panels(phone: Phone) -> None:
    """The tabs of the panels, drawn by imgui itself."""
    from imgui_bundle import imgui

    seen: set[int] = set()
    for window in imgui.get_current_context().windows:
        node = window.dock_node
        if node is None or node.id_ in seen or node.tab_bar is None:  # pyright: ignore[reportUnnecessaryComparison]
            continue
        seen.add(node.id_)
        bar = node.tab_bar
        left, right = bar.bar_rect.min.x, bar.bar_rect.max.x
        for tab in bar.tabs:
            x0 = bar.bar_rect.min.x + tab.offset - bar.scrolling_anim
            x0, x1 = max(x0, left), min(x0 + tab.width, right)
            if tab.window is not None and x1 - x0 > 8:  # pyright: ignore[reportUnnecessaryComparison]
                name = tab.window.name.split("###")[-1]
                phone.drawing[f"tab:{name}"] = (
                    x0,
                    bar.bar_rect.min.y,
                    x1,
                    bar.bar_rect.max.y,
                )


def _make_project(product: bytes, files: Path) -> None:
    from xknxeditor.app.plugins.base import Logger
    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.app.plugins.logger.service import LogService
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.app.settings import config_dir

    catalog = CatalogService(config_dir() / "catalog.xknxcatalog")
    catalog.import_knxprod_data(product)
    (entry,) = catalog.get_products()
    project = ProjectService(catalog)
    project.set_logger(Logger(LogService(), "test"))
    files.mkdir()
    project.new(files / "house.xknx")
    for name in ("Hall", "Kitchen"):
        project.add_device(
            entry.product_ref_id,
            entry.hardware2program_ref_id,
            name,
            catalog.get_application(APP),
        )
    project.create_group_address("1/1/1", "Light", "1.001")
    (building,) = project.get_space_tree()
    project.create_space(building.id, "Room", "Room")
    project.close()


def run_app(
    folder: Path,
    script: Callable[[Phone], Steps],
    screen: tuple[int, int] = SCREEN,
) -> None:
    """Start the editor with its data in ``folder`` and a project "house.xknx" in the browser
    UI's file folder, go through ``script`` and end it. The same folder again is a restart."""
    for name in ("XDG_DATA_HOME", "XDG_CACHE_HOME", "WIN_PD_OVERRIDE_LOCAL_APPDATA"):
        os.environ[name] = str(folder)
    from imgui_bundle import hello_imgui

    from editor_gui import classic as main
    from editor_gui import main as launcher
    from editor_gui import web
    from editor_gui.web import touch
    from xknxeditor.app import runtime
    from xknxeditor.app.cache import cache_dir
    from xknxeditor.app.master_data import MasterDataInfo
    from xknxeditor.app.settings import config_dir, save_settings
    from xknxeditor.prod.master import parse_master_xml

    # never the user's own data
    assert config_dir().is_relative_to(folder) and cache_dir().is_relative_to(folder)
    files = config_dir() / "files"
    first = not files.exists()
    if first:
        save_settings("app", {"locale": "en", "update_check_enabled": False})
    product, master_xml = _product()
    master = parse_master_xml(master_xml)
    info = MasterDataInfo(version=0, date="", source="cached")
    runtime.load_master = lambda: (master, info)
    if first:
        _make_project(product, files)

    # Every frame takes a sixtieth of a second for the app, however long it really took.
    clock = [time.monotonic()]
    web.time = SimpleNamespace(monotonic=lambda: clock[0], sleep=lambda _seconds: None)  # type: ignore[assignment]
    web.frame_period = lambda **_: 0.0
    fingers: list[touch.TouchGestures] = []

    class Gestures(touch.TouchGestures):
        def __init__(self, ui: touch.TouchUi) -> None:
            super().__init__(ui)
            fingers.append(self)

    touch.TouchGestures = Gestures  # type: ignore[misc]
    failed: list[str] = []
    real_app, real_enable = main.KnxGuiApp, main.enable_web_mode

    from editor_gui.web.program_socket import SocketFactory

    def enable(
        params: hello_imgui.RunnerParams,
        options: web.WebOptions,
        program_sockets: tuple[SocketFactory, ...] = (),
    ) -> WebHub:
        hub = real_enable(params, options, program_sockets)
        params.fps_idling.fps_max = 0.0  # as fast as the frames come
        phone = Phone(apps[0], hub, clock, fingers)
        _note_items(phone)
        phone.send(t="size", w=screen[0], h=screen[1], r=2)
        after_swap = params.callbacks.after_swap
        before_render = params.callbacks.before_imgui_render
        steps = script(phone)
        left = [10]  # frames until the next step

        def note() -> None:
            _note_panels(phone)
            phone.rects, phone.drawing = phone.drawing, {}
            before_render()

        def step() -> None:
            after_swap()
            clock[0] += 1 / 60
            left[0] -= 1
            if left[0] > 0:
                return
            try:
                left[0] = next(steps)
            except StopIteration:
                hello_imgui.get_runner_params().app_shall_exit = True
            except BaseException:
                failed.append(traceback.format_exc())
                hello_imgui.get_runner_params().app_shall_exit = True

        params.callbacks.before_imgui_render = note
        params.callbacks.after_swap = step
        return hub

    apps: list[KnxGuiApp] = []

    def make_app(path: Path, *, browser: bool) -> KnxGuiApp:
        apps.append(real_app(path, browser=browser))
        return apps[0]

    main.KnxGuiApp = make_app  # type: ignore[assignment,misc]
    main.enable_web_mode = enable
    sys.argv = [
        "editor",
        "--web=127.0.0.1:0",
        "--web-no-browser",
        "--web-no-tray",
        "--new-instance",
        "--no-connect",
    ]
    launcher._main()  # pyright: ignore[reportPrivateUsage]
    if failed:
        raise AssertionError(failed[0])
