"""The group addresses of the tunnels in the Device panel: listed below the additional individual
addresses, removed there and chosen in the dialog."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests import (
    tunnel_group_addresses_support as service_tests,
)
from editor_gui.plugins.project.tests.tunnel_group_addresses_support import _Site
from editor_gui.plugins.project.ui import configure, tunnel_group_addresses
from xknxeditor.app.plugins.base.api import API_VERSION, PluginAPI
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.service import (
    ProjectService,
    SuggestedGroupAddresses,
)
from xknxeditor.app.plugins.project.tests.tunnel_group_addresses_support import (
    _FIRST,
    _SECOND,
    _USB,
)

from ._clicks import Clicks

site = service_tests.site


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 900)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


class _Panel:
    """The Device panel of the interface 1.1.5, its sections open."""

    def __init__(self, site: _Site, monkeypatch: pytest.MonkeyPatch) -> None:
        self.site = site
        self.project = site.project
        self.node = site.lines.inside
        self.clicks = Clicks(monkeypatch, tunnel_group_addresses)
        self.nodes: list[str] = []
        self.texts: list[str] = []
        self.headers: list[str] = []
        # The checkboxes shown (their state, "mixed" for a group with only some ticked), and the
        # checkbox or "x" to click, by the text or id it is drawn with.
        self.boxes: dict[str, bool | str] = {}
        self.click: str | None = None
        self.session = 1
        # Whether each tree node is shown open, the text typed into the filter, whether Apply
        # can be pressed and the interface whose "Assign Group Addresses…" is clicked.
        self.expand = True
        self.typed: str | None = None
        self.can_apply: bool | None = None
        self.assign: str | None = None
        # What Home Assistant uses and the tunnels lack (None: not known).
        self.suggested: SuggestedGroupAddresses | None = None
        self._mixed = False
        plugin: Any = ProjectPlugin.__new__(ProjectPlugin)
        plugin._api = SimpleNamespace(project=self.project)

        def unused(*_args: Any) -> Any:
            raise AssertionError("not expected")

        self.panel = configure.ConfigurePanel(
            get_devices=lambda: self.project.devices,
            get_selected_device=lambda: self.project.find_device_by_node_id(self.node),
            set_selected_device=unused,
            on_param_change=unused,
            on_individual_address_change=unused,
            on_name_change=unused,
            on_description_change=unused,
            set_flag=unused,
            get_links_for_com_object=unused,
            get_all_group_addresses=unused,
            on_link_com_object=unused,
            on_unlink_com_object=unused,
            on_auto_create_gas=unused,
            get_device_info=self.project.get_device_info,
            get_ga_range_tree=self.project.get_group_range_tree,
            get_additional_address_count=self.project.additional_address_count,
            get_bus_interfaces=self.project.bus_interfaces,
            on_change_tunnel_group_addresses=plugin._change_tunnel_group_addresses,
            get_coupler_routing=self.project.coupler_routing,
            suggest_tunnel_group_addresses=lambda interface: (
                self.suggested if interface.access == "Tunneling" else None
            ),
            get_session=lambda: self.session,
        )
        self._spy(monkeypatch)

    def _spy(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def header(label: str, *_args: Any) -> bool:
            self.headers.append(label)
            return True

        monkeypatch.setattr(configure, "collapsing_header", header)
        module: Any = tunnel_group_addresses
        real_node = module.tree_node

        def tree_node(label: str, *args: Any) -> bool:
            self.nodes.append(label.split("###")[0])
            if self.expand:
                imgui.set_next_item_open(True)
            return real_node(label, *args)

        monkeypatch.setattr(module, "tree_node", tree_node)
        real_push, real_pop = imgui.push_item_flag, imgui.pop_item_flag

        def push_item_flag(option: int, enabled: bool) -> None:
            self._mixed = option == imgui.ItemFlags_.mixed_value
            real_push(option, enabled)

        def pop_item_flag() -> None:
            self._mixed = False
            real_pop()

        monkeypatch.setattr(imgui, "push_item_flag", push_item_flag)
        monkeypatch.setattr(imgui, "pop_item_flag", pop_item_flag)
        real_checkbox = module.checkbox

        def checkbox(label: str, value: bool, **kwargs: Any) -> tuple[bool, bool]:
            real_checkbox(label, value, **kwargs)
            name = label.split("###")[0]
            self.boxes[name] = "mixed" if self._mixed else value
            return (True, not value) if self._clicked(name) else (False, value)

        monkeypatch.setattr(module, "checkbox", checkbox)
        real_x = module.x_button

        def x_button(str_id: str, size: imgui.ImVec2) -> bool:
            real_x(str_id, size)
            return self._clicked(str_id)

        monkeypatch.setattr(module, "x_button", x_button)
        real_filter = module.filter_box

        def filter_box(widget_id: str, hint: str, text: str) -> str:
            text = real_filter(widget_id, hint, text)
            typed, self.typed = self.typed, None
            return text if typed is None else typed

        monkeypatch.setattr(module, "filter_box", filter_box)
        real_buttons = module.dialog_buttons

        def dialog_buttons(*labels: str, enabled: list[bool]) -> int | None:
            self.can_apply = enabled[0]
            clicked = real_buttons(*labels, enabled=enabled)
            assert clicked is None or enabled[clicked]
            return clicked

        monkeypatch.setattr(module, "dialog_buttons", dialog_buttons)
        real_button, real_push_id = imgui.button, imgui.push_id
        ids: list[str] = []

        def push_id(ident: Any) -> None:
            ids.append(str(ident))
            real_push_id(ident)

        def button(label: str, *args: Any) -> bool:
            clicked = real_button(label, *args)
            if label == S.TUNNEL_GAS_ASSIGN and ids[-1] == self.assign:
                self.assign = None
                return True
            return clicked

        monkeypatch.setattr(imgui, "push_id", push_id)
        monkeypatch.setattr(imgui, "button", button)
        for name in ("text_wrapped", "text", "text_disabled"):
            monkeypatch.setattr(imgui, name, self._text(getattr(imgui, name)))
        real_colored = imgui.text_colored

        def text_colored(color: imgui.ImVec4, text: str) -> None:
            self.texts.append(text)
            real_colored(color, text)

        monkeypatch.setattr(imgui, "text_colored", text_colored)

    def _text(self, real: Callable[[str], None]) -> Callable[[str], None]:
        def shown(text: str) -> None:
            self.texts.append(text)
            real(text)

        return shown

    def _clicked(self, name: str) -> bool:
        if self.click != name:
            return False
        self.click = None
        return True

    def frame(self, click: str | None = None, *, button: str | None = None) -> None:
        """Click the checkbox or "x" ``click``, or the dialog's button ``button``; then what is
        shown."""
        self.click = click
        self.clicks.button = button
        # The click, and the panel as it is after it.
        for _ in range(2):
            self.nodes.clear()
            self.texts.clear()
            self.headers.clear()
            self.boxes.clear()
            self.can_apply = None
            imgui.new_frame()
            imgui.set_next_window_size(imgui.ImVec2(900, 880))
            imgui.begin("Device")
            self.panel.render_device()
            imgui.end()
            imgui.end_frame()
        assert self.click is None and self.clicks.button is None

    def open_dialog(self, ref: str = _FIRST) -> None:
        """Click "Assign Group Addresses…" of the interface ``ref``."""
        self.assign = ref
        self.frame()
        self.frame()
        assert self.assign is None

    def suggest(self, *addresses: str, not_in_project: int = 0) -> None:
        """Home Assistant uses ``addresses``, each for a light; open the dialog with them."""
        self.suggested = SuggestedGroupAddresses(
            {self.site.ga(a): (f"light.ga_{a[-1]}",) for a in addresses},
            not_in_project,
        )
        self.clicks.items.add(S.TUNNEL_GAS_SUGGEST)
        self.frame()
        self.frame()
        assert not self.clicks.items

    def couplers(self) -> list[str]:
        """The numbers of the coupler 1.1.0 before and after the change."""
        at = self.texts.index("1.1.0  Device 0")
        return self.texts[at + 1 : at + 3]

    @property
    def dialog_open(self) -> bool:
        return bool(self.boxes)

    def filter(self, text: str) -> None:
        self.typed = text
        self.frame()

    def assigned(self, ref: str = _FIRST) -> list[str]:
        return [
            ga.address
            for i in self.project.bus_interfaces(self.node)
            if i.ref_id == ref
            for ga in i.group_addresses
        ]

    def name(self, address: str) -> str:
        ga = next(g for g in self.project.group_addresses if g.address == address)
        return f"{ga.address}  {ga.name}"


@pytest.fixture
def panel(
    site: _Site, monkeypatch: pytest.MonkeyPatch, context: None
) -> Iterator[_Panel]:
    yield _Panel(site, monkeypatch)


@contextmanager
def _busy(project: ProjectService) -> Iterator[None]:
    """Another thread holds the project, as a background import does."""
    held, done = threading.Event(), threading.Event()

    def hold() -> None:
        with project._io_lock:
            held.set()
            done.wait(60)

    thread = threading.Thread(target=hold)
    thread.start()
    assert held.wait(60)
    try:
        yield
    finally:
        done.set()
        thread.join()


def _group(panel: _Panel, address: str) -> str:
    """The id of the checkbox of a main or middle group."""
    pending = list(panel.project.get_group_range_tree())
    while pending:
        node = pending.pop()
        if node.address == address:
            return f"##group{node.id}"
        pending += node.children
    raise AssertionError(address)


def test_each_tunnel_lists_its_group_addresses(panel: _Panel) -> None:
    site = panel.site
    site.change(add=[site.ga("1/0/3"), site.ga("1/0/1")])
    panel.frame()
    assert M.CONFIGURE_ADDITIONAL_ADDRESSES in panel.headers
    assert panel.nodes == [
        "USB 1.1.5 (0)",
        "#1  Tunnel 1.1.251  Home Assistant (2)",
        "#2  Tunnel - (0)",
    ]
    # In address order, not in that of their assignment.
    listed = [t for t in panel.texts if t in (panel.name("1/0/1"), panel.name("1/0/3"))]
    assert listed == [panel.name("1/0/1"), panel.name("1/0/3")]
    assert panel.texts.count(S.TUNNEL_GAS_NONE) == 2


def test_a_tunnel_without_an_address_says_it_does_not_count(panel: _Panel) -> None:
    panel.frame()
    # The second tunnel, not the USB interface on the device's own address.
    assert panel.texts.count(S.TUNNEL_GAS_NOT_IN_USE) == 1
    panel.project.set_additional_address(panel.node, 2, "1.1.252")
    panel.frame()
    assert S.TUNNEL_GAS_NOT_IN_USE not in panel.texts
    assert "#2  Tunnel 1.1.252 (0)" in panel.nodes


def test_a_closed_tunnel_without_an_address_still_says_so(
    panel: _Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With group addresses only: an unused tunnel without any needs no note."""
    monkeypatch.setattr(tunnel_group_addresses, "tree_node", lambda _label: False)
    panel.frame()
    assert S.TUNNEL_GAS_NOT_IN_USE not in panel.texts
    panel.site.change(_SECOND, add=[panel.site.ga("1/0/3")])
    panel.frame()
    assert S.TUNNEL_GAS_NOT_IN_USE in panel.texts


def test_an_address_is_removed_in_the_list(panel: _Panel) -> None:
    site, project = panel.site, panel.project
    site.change(add=[site.ga("1/0/3"), site.ga("1/0/1")])
    steps = len(project.history())
    panel.frame(f"remove{site.ga('1/0/3')}")
    assert panel.assigned() == ["1/0/1"]
    assert panel.name("1/0/3") not in panel.texts
    assert len(project.history()) == steps + 1
    project.undo()
    panel.frame()
    assert panel.assigned() == ["1/0/3", "1/0/1"]
    assert panel.name("1/0/3") in panel.texts


def test_a_refused_removal_says_why(
    panel: _Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = panel.site
    site.change(add=[site.ga("1/0/3")])
    monkeypatch.setattr(panel.project, "_step_conflict", lambda _step: "Being loaded")
    panel.frame(f"remove{site.ga('1/0/3')}")
    assert "Being loaded" in panel.texts
    assert panel.assigned() == ["1/0/3"]
    monkeypatch.undo()


def test_a_refused_removal_is_told_only_in_the_panel(
    panel: _Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    site, told = panel.site, list[str]()
    site.change(add=[site.ga("1/0/3")])
    panel.project.set_programming_guard(lambda _node: None, told.append)
    monkeypatch.setattr(panel.project, "_step_conflict", lambda _step: "Being loaded")
    panel.frame(f"remove{site.ga('1/0/3')}")
    assert "Being loaded" in panel.texts
    assert told == []
    assert panel.assigned() == ["1/0/3"]


@pytest.mark.parametrize("ref", [_USB, _FIRST, _SECOND])
def test_each_interface_has_its_own_button(panel: _Panel, ref: str) -> None:
    panel.frame()
    assert not panel.dialog_open
    notes = panel.texts.count(S.TUNNEL_GAS_NOT_IN_USE)
    panel.open_dialog(ref)
    assert panel.dialog_open and S.TUNNEL_GAS_SNAPSHOT in panel.texts
    # The dialog says it too when the tunnel has no address.
    in_dialog = panel.texts.count(S.TUNNEL_GAS_NOT_IN_USE) - notes
    assert in_dialog == (1 if ref == _SECOND else 0)
    panel.frame(panel.name("1/0/3"))
    panel.frame(button=S.TUNNEL_GAS_APPLY)
    assert {r: panel.assigned(r) for r in (_USB, _FIRST, _SECOND)} == {
        _USB: [],
        _FIRST: [],
        _SECOND: [],
        ref: ["1/0/3"],
    }


def test_a_tunnel_opens_alone(panel: _Panel) -> None:
    site = panel.site
    site.change(add=[site.ga("1/0/3")])
    panel.frame()
    panel.expand = False
    window = imgui.internal.find_window_by_name("Device")
    storage = window.dc.state_storage
    imgui.new_frame()
    imgui.begin("Device")
    for ref in (_USB, _SECOND):
        imgui.internal.push_override_id(window.get_id(ref))
        storage.set_int(imgui.get_id("###interface"), 0)
        imgui.pop_id()
    imgui.end()
    imgui.end_frame()
    panel.frame()
    assert panel.name("1/0/3") in panel.texts
    assert S.TUNNEL_GAS_NONE not in panel.texts


def test_apply_needs_a_change(panel: _Panel) -> None:
    panel.open_dialog()
    assert panel.can_apply is False
    panel.frame(panel.name("1/0/3"))
    assert panel.can_apply is True
    panel.frame(panel.name("1/0/3"))
    assert panel.can_apply is False


def test_several_changes_in_the_dialog_are_one_step(panel: _Panel) -> None:
    site, project = panel.site, panel.project
    site.change(add=[site.ga("1/0/1")])
    steps = len(project.history())
    panel.open_dialog()
    assert panel.boxes[panel.name("1/0/1")] is True
    assert panel.boxes[panel.name("1/0/3")] is False
    assert panel.boxes[_group(panel, "1/0")] == "mixed"
    for address in ("1/0/1", "1/0/2", "1/0/3"):
        panel.frame(panel.name(address))
    # Nothing is stored before Apply.
    assert panel.assigned() == ["1/0/1"] and len(project.history()) == steps
    assert f"{S.FILTER_TABLE_GROUP_ADDRESSES} (2)" in panel.texts
    panel.frame(button=S.TUNNEL_GAS_APPLY)
    assert not panel.dialog_open
    assert panel.assigned() == ["1/0/2", "1/0/3"]
    assert len(project.history()) == steps + 1
    project.undo()
    assert panel.assigned() == ["1/0/1"]
    project.redo()
    assert panel.assigned() == ["1/0/2", "1/0/3"]


def test_cancel_changes_nothing(panel: _Panel) -> None:
    panel.open_dialog()
    panel.frame(panel.name("1/0/3"))
    panel.frame(button=S.BTN_CANCEL)
    assert not panel.dialog_open and panel.assigned() == []
    # What was ticked is not kept for the next time.
    panel.open_dialog()
    assert panel.boxes[panel.name("1/0/3")] is False


def test_a_main_group_takes_the_addresses_it_has_now(panel: _Panel) -> None:
    site, project = panel.site, panel.project
    other = project.create_group_address("2/0/1", "Other")
    assert other is not None
    inside = [g.address for g in project.group_addresses if g.address[0] == "1"]
    panel.open_dialog()
    panel.frame(_group(panel, "1"))
    assert panel.boxes[_group(panel, "1")] is True
    assert panel.boxes[_group(panel, "1/0")] is True
    assert panel.boxes[_group(panel, "2")] is False
    panel.frame(button=S.TUNNEL_GAS_APPLY)
    assert panel.assigned() == inside
    # One created later is not in it.
    assert project.create_group_address("1/0/99", "Later") is not None
    assert panel.assigned() == inside
    panel.open_dialog()
    assert panel.boxes[_group(panel, "1")] == "mixed"
    # A group with only some of them gets all, the next click takes all.
    panel.frame(_group(panel, "1"))
    assert panel.boxes[panel.name("1/0/99")] is True
    panel.frame(_group(panel, "1"))
    panel.frame(button=S.TUNNEL_GAS_APPLY)
    assert panel.assigned() == []
    assert site.table() == ["1/0/1"]


def test_a_group_ticks_only_what_the_filter_shows(panel: _Panel) -> None:
    site = panel.site
    site.change(add=[site.ga("1/0/1")])
    panel.open_dialog()
    panel.filter("1/0/3")
    assert panel.name("1/0/3") in panel.boxes
    assert panel.name("1/0/1") not in panel.boxes
    panel.frame(_group(panel, "1"))
    panel.frame(button=S.TUNNEL_GAS_APPLY)
    # The one hidden by the filter stays.
    assert panel.assigned() == ["1/0/1", "1/0/3"]


def test_the_filter_finds_a_group_by_its_name(panel: _Panel) -> None:
    project = panel.project
    assert project.create_group_address("2/0/1", "Lamp") is not None
    (group,) = [r for r in project.get_group_range_tree() if r.address == "2"]
    project.rename_group_range(group.id, "Garden")
    panel.open_dialog()
    panel.filter("garden")
    assert panel.name("2/0/1") in panel.boxes
    assert panel.name("1/0/1") not in panel.boxes
    panel.filter("nothing like this")
    assert not panel.boxes


def test_a_refused_choice_stays_in_the_dialog(panel: _Panel) -> None:
    project = panel.project
    project.set_project_password("test-only")
    ga = project.create_group_address("1/0/9", "Secured")
    assert ga is not None
    project.set_group_address_security(ga, "On")
    panel.open_dialog()
    panel.frame(panel.name("1/0/9"))
    panel.frame(button=S.TUNNEL_GAS_APPLY)
    assert any(
        text.endswith(f", 1/0/9: {M.GA_SECURE_TUNNEL_REFUSED}") for text in panel.texts
    )
    assert panel.boxes[panel.name("1/0/9")] is True and panel.assigned() == []
    # Taken out again, the rest is stored.
    panel.frame(panel.name("1/0/9"))
    panel.frame(panel.name("1/0/3"))
    panel.frame(button=S.TUNNEL_GAS_APPLY)
    assert not panel.dialog_open and panel.assigned() == ["1/0/3"]


def test_an_address_deleted_while_the_dialog_is_open(panel: _Panel) -> None:
    site, project = panel.site, panel.project
    panel.open_dialog()
    panel.frame(panel.name("1/0/2"))
    panel.frame(panel.name("1/0/3"))
    project.remove_group_address(site.ga("1/0/2"))
    panel.frame(button=S.TUNNEL_GAS_APPLY)
    assert not panel.dialog_open and panel.assigned() == ["1/0/3"]


def test_another_change_while_the_dialog_is_open_is_kept(panel: _Panel) -> None:
    """Only what was ticked or unticked here is changed."""
    site = panel.site
    panel.open_dialog()
    panel.frame(panel.name("1/0/3"))
    site.change(add=[site.ga("1/0/2")])
    panel.frame(button=S.TUNNEL_GAS_APPLY)
    assert panel.assigned() == ["1/0/2", "1/0/3"]


def test_the_choice_waits_while_the_project_is_busy(panel: _Panel) -> None:
    """A background task holds the project: the panel has no device then."""
    panel.open_dialog()
    panel.frame(panel.name("1/0/3"))
    with _busy(panel.project):
        panel.frame()
        assert not panel.dialog_open
    panel.frame()
    assert panel.boxes[panel.name("1/0/3")] is True
    panel.frame(button=S.TUNNEL_GAS_APPLY)
    assert panel.assigned() == ["1/0/3"] and not panel.dialog_open


def test_nothing_is_applied_when_the_interface_cannot_be_read(panel: _Panel) -> None:
    """The project got busy after the panel had read its device."""
    panel.open_dialog()
    panel.frame(panel.name("1/0/3"))
    dialog: Any = panel.panel._tunnel_group_addresses
    real = dialog._get_interfaces
    dialog._get_interfaces = lambda _node: []
    panel.frame()
    assert panel.dialog_open and panel.can_apply is False
    dialog._get_interfaces = real
    panel.frame()
    assert panel.can_apply is True


def test_another_device_closes_the_dialog(
    panel: _Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its interfaces have the same ids when it is of the same product."""
    site = panel.site
    site.change(add=[site.ga("1/0/1")])
    with monkeypatch.context() as patch:
        patch.setattr(panel.project, "_step_conflict", lambda _step: "Being loaded")
        panel.frame(f"remove{site.ga('1/0/1')}")
    assert "Being loaded" in panel.texts
    panel.open_dialog()
    panel.frame(panel.name("1/0/3"))
    panel.node = site.lines.outside
    panel.frame()
    assert not panel.dialog_open and "Being loaded" not in panel.texts
    assert panel.assigned() == []
    panel.node = site.lines.inside
    panel.frame()
    assert not panel.dialog_open and panel.assigned() == ["1/0/1"]


def test_another_project_closes_the_dialog(panel: _Panel) -> None:
    panel.open_dialog()
    panel.frame(panel.name("1/0/3"))
    panel.session = 2
    panel.frame()
    assert not panel.dialog_open and panel.assigned() == []


def test_a_device_with_only_a_usb_interface(
    panel: _Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    project: Any = panel.project
    usb = [i for i in project.bus_interfaces(panel.node) if i.ref_id == _USB]
    panel.panel._get_additional_address_count = lambda _device: 0
    panel.panel._get_device_info = lambda _node: None
    panel.panel._get_bus_interfaces = lambda _node: usb
    dialog: Any = panel.panel._tunnel_group_addresses
    dialog._get_interfaces = lambda _node: usb
    panel.frame()
    assert S.TUNNEL_GAS_SECTION in panel.headers
    assert M.CONFIGURE_ADDITIONAL_ADDRESSES not in panel.headers
    assert panel.nodes == ["USB 1.1.5 (0)"]
    # Without any there is no section.
    panel.panel._get_bus_interfaces = lambda _node: []
    panel.frame()
    assert S.TUNNEL_GAS_SECTION not in panel.headers


def test_the_dialog_shows_what_passes_the_couplers(panel: _Panel) -> None:
    panel.open_dialog()
    assert S.TUNNEL_GAS_COUPLERS in panel.texts
    assert panel.couplers() == ["1", "1"]
    # Only linked on the interface's own line: it crosses no coupler.
    panel.frame(panel.name("1/0/2"))
    assert panel.couplers() == ["1", "1"]
    panel.frame(panel.name("1/0/3"))
    assert panel.couplers() == ["1", "2 (+1)"]
    panel.frame(button=S.TUNNEL_GAS_APPLY)
    assert len(panel.site.table()) == 2
    panel.open_dialog()
    assert panel.couplers() == ["2", "2"]
    panel.frame(panel.name("1/0/3"))
    assert panel.couplers() == ["2", "1 (-1)"]


def test_the_couplers_stay_shown_while_the_project_is_busy(panel: _Panel) -> None:
    panel.open_dialog()
    dialog: Any = panel.panel._tunnel_group_addresses
    dialog._coupler_routing = lambda *_change: None
    panel.frame()
    assert panel.couplers() == ["1", "1"]


def test_a_project_without_couplers(panel: _Panel) -> None:
    coupler = panel.site.lines.coupler
    assert panel.project.set_device_individual_address(coupler, "1.1.0", "1.1.9")
    panel.open_dialog()
    assert S.TUNNEL_GAS_NO_COUPLERS in panel.texts
    assert S.TUNNEL_GAS_COUPLERS not in panel.texts


def test_what_home_assistant_uses_is_suggested(panel: _Panel) -> None:
    site, project = panel.site, panel.project
    site.change(add=[site.ga("1/0/1")])
    cursor = project.cursor
    panel.suggest("1/0/2", "1/0/3", not_in_project=2)
    # Only that is shown, all of it ticked, with what uses it.
    lights = {a: f"{panel.name(a)}  (light.ga_{a[-1]})" for a in ("1/0/2", "1/0/3")}
    shown = {name: v for name, v in panel.boxes.items() if not name.startswith("##")}
    assert shown == dict.fromkeys(lights.values(), True)
    assert S.TUNNEL_GAS_SUGGEST_HINT in panel.texts
    assert S.TUNNEL_GAS_SNAPSHOT not in panel.texts
    assert any("uses 2 group addresses the project" in t for t in panel.texts)
    assert f"{S.FILTER_TABLE_GROUP_ADDRESSES} (2/2)" in panel.texts
    assert panel.couplers() == ["1", "2 (+1)"]
    panel.frame(lights["1/0/3"])
    assert f"{S.FILTER_TABLE_GROUP_ADDRESSES} (1/2)" in panel.texts
    assert panel.couplers() == ["1", "1"]
    panel.frame(lights["1/0/3"])

    # Nothing is stored before Apply, then all in one step beside what is assigned.
    assert project.cursor == cursor
    steps = len(project.history())
    panel.frame(button=S.TUNNEL_GAS_APPLY)
    assert not panel.dialog_open
    assert panel.assigned() == ["1/0/1", "1/0/2", "1/0/3"]
    assert len(project.history()) == steps + 1
    project.undo()
    assert panel.assigned() == ["1/0/1"]


def test_suggested_groups_can_be_closed(panel: _Panel) -> None:
    panel.frame()
    panel.expand = False
    panel.suggest("1/0/3")
    row = f"{panel.name('1/0/3')}  (light.ga_3)"
    # They start open, also when the same groups were left closed before.
    assert row in panel.boxes
    area = next(
        w
        for w in imgui.get_current_context().windows
        if "tunnel_gas_suggested" in w.name
    )
    (main,) = [r for r in panel.project.get_group_range_tree() if r.address == "1"]
    area.dc.state_storage.set_int(area.get_id(f"###node{main.id}"), 0)
    panel.frame()
    assert row not in panel.boxes
    panel.filter("light.ga_3")
    assert row in panel.boxes


def test_only_the_suggestion_seen_is_assigned(panel: _Panel) -> None:
    """Home Assistant uses another one while the dialog is open, and one is deleted."""
    site = panel.site
    panel.suggest("1/0/2", "1/0/3")
    ids = [site.ga(a) for a in ("1/0/1", "1/0/2", "1/0/3")]
    panel.suggested = SuggestedGroupAddresses(dict.fromkeys(ids, ()))
    panel.project.remove_group_address(site.ga("1/0/2"))
    panel.frame(button=S.TUNNEL_GAS_APPLY)
    assert panel.assigned() == ["1/0/3"]
    # The next time everything can be chosen again.
    panel.open_dialog()
    assert panel.boxes[panel.name("1/0/1")] is False


@pytest.mark.parametrize("key", [imgui.Key.enter, imgui.Key.keypad_enter])
def test_enter_in_the_filter_applies_nothing(
    panel: _Panel, monkeypatch: pytest.MonkeyPatch, key: imgui.Key
) -> None:
    """It ends the typing there; what the filter hides would be assigned too."""
    module: Any = tunnel_group_addresses
    real_filter = module.filter_box
    focus = True

    def filter_box(*args: Any) -> str:
        if focus:
            imgui.set_keyboard_focus_here()
        return real_filter(*args)

    def press() -> None:
        for down in (True, False):
            imgui.get_io().add_key_event(key, down)
            panel.frame()

    monkeypatch.setattr(module, "filter_box", filter_box)
    panel.suggest("1/0/2", "1/0/3")
    panel.frame()
    assert imgui.is_any_item_active()
    focus = False
    imgui.get_io().add_input_characters_utf8("ga_3")
    panel.frame()
    assert not any("light.ga_2" in name for name in panel.boxes)
    press()
    assert panel.dialog_open and panel.assigned() == []
    # Pressed again, out of the field, it is Apply as in every dialog.
    press()
    assert not panel.dialog_open and panel.assigned() == ["1/0/2", "1/0/3"]


def test_a_refused_suggestion_stays_in_the_dialog(panel: _Panel) -> None:
    project = panel.project
    project.set_project_password("test-only")
    ga = project.create_group_address("1/0/9", "Secured")
    assert ga is not None
    project.set_group_address_security(ga, "On")
    panel.suggest("1/0/9", "1/0/3")
    panel.frame(button=S.TUNNEL_GAS_APPLY)
    assert any(
        text.endswith(f", 1/0/9: {M.GA_SECURE_TUNNEL_REFUSED}") for text in panel.texts
    )
    assert panel.assigned() == []
    panel.frame(f"{panel.name('1/0/9')}  (light.ga_9)")
    panel.frame(button=S.TUNNEL_GAS_APPLY)
    assert panel.assigned() == ["1/0/3"]


def test_a_tunnel_that_lacks_nothing_home_assistant_uses(panel: _Panel) -> None:
    panel.frame()
    assert S.TUNNEL_GAS_NOTHING_MISSING not in panel.texts
    panel.suggested = SuggestedGroupAddresses({}, 1)
    panel.frame()
    # Both tunnels, not the USB interface.
    assert panel.texts.count(S.TUNNEL_GAS_NOTHING_MISSING) == 2
    assert any("uses 1 group address the project" in t for t in panel.texts)


@pytest.mark.parametrize("size", [(375, 667), (667, 375), (1000, 900)])
def test_the_buttons_of_the_dialog_fit_the_screen(
    panel: _Panel, size: tuple[int, int]
) -> None:
    imgui.get_io().display_size = imgui.ImVec2(*size)
    panel.suggest("1/0/2", "1/0/3", not_in_project=2)
    panel.frame()
    dialog = next(
        w
        for w in imgui.get_current_context().windows
        if w.name.endswith("###tunnel_group_addresses") and w.active
    )
    assert dialog.size.x <= size[0] and dialog.size.y <= size[1]
    if size[0] < size[1]:
        # Without scrolling the dialog itself.
        assert dialog.scroll_max.y == 0


def test_a_filter_opens_the_groups_it_finds(panel: _Panel) -> None:
    panel.frame()
    panel.expand = False
    panel.open_dialog()
    assert panel.name("1/0/3") not in panel.boxes
    panel.filter("1/0/3")
    assert panel.name("1/0/3") in panel.boxes


def test_long_lists_scroll(panel: _Panel) -> None:
    project = panel.project
    ids = [project.create_group_address(f"3/0/{n}", f"Many {n}") for n in range(1, 201)]
    names = [panel.name(f"3/0/{n}") for n in range(1, 201)]
    panel.site.change(add=[i for i in ids if i is not None])
    panel.frame()
    shown = [t for t in panel.texts if t in names]
    assert shown and shown == names[: len(shown)] and len(shown) < 100
    window = imgui.internal.find_window_by_name("Device")
    imgui.internal.set_scroll_y(window, window.scroll_max.y / 2)
    panel.frame()
    # The first ones measure the rows, the others are those in view.
    shown = [t for t in panel.texts if t in names]
    first = names.index(shown[-1]) - len(shown) + 2
    assert shown[1:] == names[first : first + len(shown) - 1] and first > 40

    panel.open_dialog()
    panel.filter("many")
    boxes = [t for t in panel.boxes if t in names]
    assert boxes == names[: len(boxes)] and len(boxes) < 100
    tree = next(
        w for w in imgui.get_current_context().windows if "tunnel_gas_tree" in w.name
    )
    imgui.internal.set_scroll_y(tree, tree.scroll_max.y)
    panel.frame()
    boxes = [t for t in panel.boxes if t in names]
    assert boxes[-1] == names[-1] and names[50] not in boxes
    assert len(boxes) < 100


def test_the_interfaces_are_read_once_per_change(
    site: _Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The panel asks every frame."""
    project = site.project
    reads: list[int] = []
    real = project._svc.bus_interface_group_address_ids

    def read(pid: str, node: int) -> dict[str, list[int]]:
        reads.append(node)
        return real(pid, node)

    monkeypatch.setattr(project._svc, "bus_interface_group_address_ids", read)
    for _ in range(5):
        project.bus_interfaces(site.lines.inside)
    assert len(reads) == 1
    site.change(add=[site.ga("1/0/3")])
    (first,) = [
        i for i in project.bus_interfaces(site.lines.inside) if i.ref_id == _FIRST
    ]
    assert [g.address for g in first.group_addresses] == ["1/0/3"]
    # An additional address set later shows too.
    project.set_additional_address(site.lines.inside, 2, "1.1.252")
    assert project.bus_interfaces(site.lines.inside)[2].address == "1.1.252"


def test_the_interfaces_are_not_read_while_the_project_is_busy(site: _Site) -> None:
    with _busy(site.project):
        assert site.project.bus_interfaces(site.lines.inside) == []
    # That is not kept.
    assert len(site.project.bus_interfaces(site.lines.inside)) == 3


@pytest.mark.usefixtures("context")
def test_the_app_gives_the_panel_what_it_needs(site: _Site) -> None:
    project, node = site.project, site.lines.inside
    api = PluginAPI(
        API_VERSION, project, project._catalog, ConnectionService(), LogService()
    )
    api.operations = OperationsService(api)
    plugin = ProjectPlugin(api)
    panel = plugin._configure_panel
    assert panel._get_bus_interfaces(node) == project.bus_interfaces(node)
    tunnels = panel._tunnel_group_addresses
    assert tunnels is not None
    assert tunnels._get_range_tree() == project.get_group_range_tree()
    routing = tunnels._coupler_routing(
        node, _FIRST, frozenset([site.ga("1/0/3")]), frozenset()
    )
    assert routing is not None and [(c.before, c.after) for c in routing] == [(1, 2)]
    # The app sets what Home Assistant tells.
    tunnel = project.bus_interfaces(node)[1]
    assert tunnels._suggest(tunnel) is None
    suggested = SuggestedGroupAddresses({})
    plugin.suggest_tunnel_group_addresses = lambda _interface: suggested
    assert tunnels._suggest(tunnel) is suggested
    assert tunnels._change(node, _FIRST, [site.ga("1/0/3")], []) is None
    assert [g.address for g in project.bus_interfaces(node)[1].group_addresses] == [
        "1/0/3"
    ]


def test_the_kinds_of_interfaces() -> None:
    from xknxeditor.app.plugins.project.service import BusInterfaceInfo

    def label(access: str, index: int = 0, name: str = "") -> str:
        return tunnel_group_addresses.interface_label(
            BusInterfaceInfo("BI", access, index, "1.1.5", name, [])
        )

    assert label("Tunneling", 3, "Tablet") == "#3  Tunnel 1.1.5  Tablet"
    assert label("Routing") == "Routing 1.1.5"
    assert label("Internal") == "Internal 1.1.5"
