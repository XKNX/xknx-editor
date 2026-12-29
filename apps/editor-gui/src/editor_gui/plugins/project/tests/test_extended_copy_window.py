"""The Extended Copy tab of the Tools window, wired as in the editor, over a real project and with
real mouse and keyboard input: what is chosen there is what the preview shows, what a click on the
button copies and what the MCP tool copies with the same options; the preview goes when the project
changes, and a question about losses is asked again when they are others by then. The copy is made
on a worker, with what was chosen at the click, and tells its result afterwards."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data
from fastmcp import Client
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import extended_copy as tab_module
from editor_gui.plugins.project.ui import tools
from editor_gui.tests.mcp.server_support import _build_project_plugin
from editor_gui.widgets import dialog
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.plugins.project.extended_copy import (
    AddressOption,
    ExtendedCopyOptions,
    General,
    PageOptions,
    SourceKind,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import ProjectService, SecurityTablesFull
from xknxeditor.app.plugins.project.service_mixins import undo_paste

_WIDTH, _HEIGHT = 700, 2600
_SHARED = "The copies use 2 group addresses of the source: 1/1/10, 1/2/20"
_HINT = (
    "The copies use the group addresses of the source. To give them new ones, choose "
    "“Create” under “Associations”."
)


class _Recorder:
    """``imgui`` for one module, remembering where the items ``names`` were drawn last."""

    def __init__(self, places: dict[str, imgui.ImVec2], *names: str) -> None:
        self._places = places
        self._names = names

    def __getattr__(self, name: str) -> Any:
        real = getattr(imgui, name)
        return _recorded(real, self._places) if name in self._names else real


def _recorded(
    real: Callable[..., Any], places: dict[str, imgui.ImVec2]
) -> Callable[..., Any]:
    """``real``, an item with its label first, remembering its left end by its label."""

    def item(label: str, *args: Any, **kwargs: Any) -> Any:
        result = real(label, *args, **kwargs)
        low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
        places[label] = imgui.ImVec2(low.x + 6, (low.y + high.y) / 2)
        return result

    return item


class _Window:
    def __init__(self, ctx: McpContext, monkeypatch: pytest.MonkeyPatch) -> None:
        self.ctx = ctx
        self.proj: ProjectService = ctx.api.project
        self.plugin = _build_project_plugin(ctx.api)
        self.panel = self.plugin._tools_panel  # pyright: ignore[reportPrivateUsage]
        self.tab = self.panel._copy_tab  # pyright: ignore[reportPrivateUsage]
        self._places: dict[str, imgui.ImVec2] = {}
        for module, name in (
            (tab_module, "combo"),
            (tab_module, "checkbox"),
            (tab_module, "collapsing_header"),
            (tab_module, "radio_beside_field"),
            (tools, "checkbox"),
        ):
            monkeypatch.setattr(
                module, name, _recorded(getattr(module, name), self._places)
            )
        monkeypatch.setattr(
            tab_module,
            "imgui",
            _Recorder(
                self._places,
                "button",
                "input_int",
                "input_text",
                "input_text_with_hint",
                "input_text_multiline",
                "text_colored",
            ),
        )
        monkeypatch.setattr(dialog, "imgui", _Recorder(self._places, "button"))
        self.texts: list[str] = []
        real_text = imgui.text_colored

        def text_colored(color: imgui.ImVec4, text: str) -> None:
            self.texts.append(text)
            real_text(color, text)

        tab_module.imgui.text_colored = text_colored  # type: ignore[attr-defined]

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            self._places.clear()
            self.texts.clear()
            imgui.get_io().delta_time = 1 / 60
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(_WIDTH, _HEIGHT))
            imgui.begin("Tools")
            self.panel.render()
            imgui.end()
            imgui.end_frame()

    def shows(self, label: str) -> bool:
        self.frames(2)
        return label in self._places

    def click(self, label: str) -> None:
        self.frames(2)
        place = self._places[label]
        io = imgui.get_io()
        io.add_mouse_pos_event(place.x, place.y)
        self.frames()
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frames()
        self.frames(2)

    def key(self, key: imgui.Key, *, ctrl: bool = False) -> None:
        io = imgui.get_io()
        if ctrl:
            io.add_key_event(imgui.Key.mod_ctrl, True)
        for down in (True, False):
            io.add_key_event(key, down)
            self.frames()
        if ctrl:
            io.add_key_event(imgui.Key.mod_ctrl, False)
        self.frames(2)

    def choose(self, label: str, steps: int) -> None:
        """Open the drop-down ``label`` with a click and choose the entry ``steps`` below the
        chosen one with the keyboard."""
        self.click(label)
        for _ in range(abs(steps)):
            self.key(imgui.Key.down_arrow if steps > 0 else imgui.Key.up_arrow)
        self.key(imgui.Key.enter)

    def type(self, label: str, text: str) -> None:
        self.click(label)
        self.key(imgui.Key.a, ctrl=True)
        imgui.get_io().add_input_characters_utf8(text)
        self.frames()
        self.key(imgui.Key.enter)

    @property
    def status(self) -> str:
        return self.panel._status  # pyright: ignore[reportPrivateUsage]


@pytest.fixture
def window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Window]:
    stored: dict[str, Any] = {}
    monkeypatch.setattr(
        "xknxeditor.app.settings.load_settings", lambda _n: dict(stored)
    )
    monkeypatch.setattr(
        "xknxeditor.app.settings.save_settings", lambda _n, data: stored.update(data)
    )
    ctx = _build_ctx(tmp_path)
    ctx.api.catalog.import_knxprod(_FIXTURE)
    (product,) = ctx.api.catalog.get_products()
    project = ctx.api.project
    project.new(tmp_path / "p.xknx")
    app = ctx.api.catalog.get_application(product.application_id)
    node = project.add_device(
        product.product_ref_id, product.hardware2program_ref_id, "Button", app
    )
    assert node is not None
    device = project.find_device_by_node_id(node)
    objects = [c for c in device.get_visible_com_objects() if c.db_id is not None]
    for co, address in zip(objects, ("1/1/10", "1/2/20"), strict=False):
        ga = project.create_group_address(address, f"Light {address}")
        project.link_com_object_to_ga(co.db_id, ga, is_sending=True)
    context = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(_WIDTH, _HEIGHT)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_flags |= imgui.ConfigFlags_.nav_enable_keyboard
    io.config_input_trickle_event_queue = False
    yield _Window(ctx, monkeypatch)
    imgui.destroy_context(context)
    project.close()


def _project(proj: ProjectService) -> tuple[Any, ...]:
    """The devices with what they link, and the group addresses."""
    names = {g.id: f"{g.address} {g.name}" for g in proj.group_addresses}
    return (
        sorted(
            (
                d.individual_address,
                d.name,
                d.description,
                tuple(
                    (co.number, names[link.group_address_id], link.is_sending)
                    for co in d.get_visible_com_objects()
                    if co.db_id is not None
                    for link in proj.get_links_for_com_object(co.db_id)
                ),
            )
            for d in proj.devices
        ),
        sorted(names.values()),
    )


def _choose_device(window: _Window) -> int:
    node = window.proj.devices[0].node_id
    window.click(f"##cp{node}")
    assert window.tab.selected == {node}
    return node


async def test_what_is_chosen_is_previewed_copied_and_the_same_over_mcp(
    window: _Window,
) -> None:
    proj = window.proj
    node = _choose_device(window)
    window.type("##copy_count", "2")
    window.click(S.COPY_DEVICES)
    window.choose("##address", -1)  # from Offset up to Start With
    window.type(f"{S.COPY_VALUE}##value", "20")
    window.choose("##renaming", 1)
    window.type("##from", "Button")
    window.type("##to", "Switch")
    window.choose("##extension", 2)
    window.click(f"{S.COPY_AUTOMATIC}##auto_choice")
    window.type("##start", "5")
    window.click(S.COPY_DEVICES)  # closed again: every label is there once
    window.click(S.COPY_ASSOCIATIONS)
    window.choose("##associations", 1)
    window.click(S.COPY_ASSOCIATIONS)
    window.click(S.COPY_GROUP_ADDRESSES)
    window.choose("##address", -3)  # Fill Up
    window.click(S.COPY_GROUP_ADDRESSES)

    options = window.tab.options
    assert (options.count, options.associations) == (2, General.CREATE)
    assert (options.devices.address, options.devices.value) == (
        AddressOption.START_WITH,
        20,
    )
    assert options.group_addresses.address is AddressOption.FILL_UP

    before = _project(proj)
    window.click(S.COPY_PREVIEW)
    preview = window.tab.preview
    assert preview is not None
    assert [(d["individual_address"], d["name"]) for d in preview["devices"]] == [
        ("1.1.20", "Switch5"),
        ("1.1.21", "Switch6"),
    ]
    assert [g["address"] for g in preview["group_addresses"]] == [
        "1/1/0",
        "1/2/0",
        "1/1/1",
        "1/2/1",
    ]
    assert _project(proj) == before
    steps = len(proj.history())

    window.click(S.TOOLS_COPY_RUN)
    assert window.status == "Created 2 copies"
    # Its preview is gone, the options are kept for the next time.
    assert window.tab.preview is None
    assert window.plugin.extended_copy_options().devices == options.devices
    devices, addresses = copied = _project(proj)
    assert [d[:2] for d in devices] == [
        ("1.1.1", "Button"),
        ("1.1.20", "Switch5"),
        ("1.1.21", "Switch6"),
    ]
    assert [[link[1] for link in d[3]] for d in devices[1:]] == [
        ["1/1/0 Light 1/1/10", "1/2/0 Light 1/2/20"],
        ["1/1/1 Light 1/1/10", "1/2/1 Light 1/2/20"],
    ]
    assert len(addresses) == 6
    assert len(proj.history()) == steps + 1
    assert proj.undo()
    assert _project(proj) == before

    # The same options over MCP.
    given = {
        name: value
        for name, value in options.to_dict().items()
        if name not in ("source", "target_id")
    }
    async with Client(build_server(window.ctx)) as client:
        shown = await _data(
            client, "project_extended_copy", node_ids=[node], preview=True, **given
        )
        del preview["is_current"]
        assert shown == {"preview": preview}
        result = await _data(client, "project_extended_copy", node_ids=[node], **given)
    assert (result["copied"], result["errors"]) == (2, [])
    assert _project(proj) == copied
    assert len(proj.history()) == steps + 1


def test_the_source_type_and_the_target_are_chosen_with_the_keyboard(
    window: _Window,
) -> None:
    proj = window.proj
    window.choose("##copy_kind", 7)
    assert window.tab.kind is SourceKind.GROUP_ADDRESSES
    ga = next(g for g in proj.group_addresses if g.address == "1/1/10")
    window.click(f"1/1/10 {ga.name}##cp{ga.id}")
    # Own group, 1/1, 1/2.
    window.choose("##copy_target", 2)
    window.click(S.TOOLS_COPY_RUN)
    assert window.status == "Created 1 copy"
    assert "1/2/10" in {g.address for g in proj.group_addresses}


@pytest.mark.parametrize("change", ["edit", "undo"])
def test_the_preview_goes_when_the_project_changes(
    window: _Window, change: str
) -> None:
    _choose_device(window)
    window.proj.create_group_address("5/5/5", "Before")
    window.click(S.COPY_PREVIEW)
    window.frames(3)
    assert window.tab.preview is not None  # it stays while nothing changes
    if change == "edit":
        window.proj.create_group_address("5/5/6", "Meanwhile")
    else:
        assert window.proj.undo()
    window.frames()
    assert window.tab.preview is None


def test_why_there_is_no_preview_is_shown(window: _Window) -> None:
    proj = window.proj
    house = proj.create_space(None, "Building", "House")
    assert house is not None
    window.tab.set_kind(SourceKind.BUILDING_PARTS)
    window.click(f"House##cp{house}")
    window.choose("##copy_target", 1)  # below itself
    window.click(S.COPY_PREVIEW)
    window.frames(3)
    assert window.tab.preview is None
    assert window.texts == [M.COPY_BAD_TARGET]
    # Until something else is chosen, which can be previewed.
    window.choose("##copy_target", -1)
    assert window.texts == []
    window.click(S.COPY_PREVIEW)
    assert window.tab.preview is not None


def _fill(proj: ProjectService, middle: int) -> None:
    """Take every free address of the middle group 1/``middle``."""
    used = {g.address for g in proj.group_addresses}
    with proj.one_undo_step():
        for sub in range(256):
            if (address := f"1/{middle}/{sub}") not in used:
                proj.create_group_address(address, f"Taken {sub}")


def _full_group(window: _Window) -> None:
    """New group addresses for both objects of the device, with no room for that of 1/1."""
    _fill(window.proj, 1)
    _choose_device(window)
    window.tab.options = ExtendedCopyOptions(associations=General.CREATE)


def test_losses_are_asked_about_and_refused_or_accepted(window: _Window) -> None:
    proj = window.proj
    _full_group(window)
    before = _project(proj)
    window.click(S.TOOLS_COPY_RUN)
    assert window.shows(S.BTN_YES) and M.COPY_LOST_ASSOCIATIONS in (
        window.tab._confirm_text  # pyright: ignore[reportPrivateUsage]
    )
    window.key(imgui.Key.escape)
    assert not window.shows(S.BTN_YES)
    assert _project(proj) == before

    window.click(S.TOOLS_COPY_RUN)
    window.click(S.BTN_YES)
    assert window.status == "Created 1 copy"
    copy = max(proj.devices, key=lambda d: d.node_id)
    (links,) = (d[3] for d in _project(proj)[0] if d[0] == copy.individual_address)
    assert [link[1] for link in links] == ["1/2/0 Light 1/2/20"]


def test_other_losses_than_those_accepted_are_asked_about_again(
    window: _Window,
) -> None:
    proj = window.proj
    _full_group(window)
    window.click(S.TOOLS_COPY_RUN)
    assert window.shows(S.BTN_YES)
    # Another program changes the project while the question is open.
    _fill(proj, 2)
    before = _project(proj)
    window.click(S.BTN_YES)
    assert _project(proj) == before
    assert window.shows(S.BTN_YES)
    window.click(S.BTN_YES)
    assert window.status == "Created 1 copy"


def test_a_source_deleted_while_the_question_is_open_is_not_copied(
    window: _Window,
) -> None:
    proj = window.proj
    _full_group(window)
    proj.clone_device(proj.devices[0].node_id)
    window.click(S.TOOLS_COPY_RUN)
    assert window.shows(S.BTN_YES)
    (chosen,) = window.tab.selected
    before = [d.node_id for d in proj.devices]
    proj.remove_device(chosen)
    window.click(S.BTN_YES)
    assert window.status == "Created 0 copies"
    assert [d.node_id for d in proj.devices] == [n for n in before if n != chosen]


def test_a_broken_regular_expression_turns_both_buttons_off(window: _Window) -> None:
    _choose_device(window)
    window.click(S.COPY_DEVICES)
    window.choose("##renaming", 2)
    window.type("##from", "(")
    window.frames()
    assert any(t.startswith("Invalid regular expression") for t in window.texts)
    before = _project(window.proj)
    window.click(S.TOOLS_COPY_RUN)
    window.click(S.COPY_PREVIEW)
    assert _project(window.proj) == before and window.tab.preview is None


@pytest.mark.parametrize(
    ("option", "typed", "kept"),
    [
        (AddressOption.OFFSET, "-999", -255),
        (AddressOption.START_WITH, "-3", 0),
        (AddressOption.START_WITH, "999", 255),
    ],
)
def test_a_value_out_of_range_becomes_the_nearest_one(
    window: _Window, option: AddressOption, typed: str, kept: int
) -> None:
    window.frames(2)
    window.tab.options = ExtendedCopyOptions(
        devices=PageOptions(General.CREATE, option, 1)
    )
    window.click(S.COPY_DEVICES)
    window.type(f"{S.COPY_VALUE}##value", typed)
    assert window.tab.options.devices.value == kept


class _Worker:
    """Edits wait here until the test runs them on another thread; what they hand over to the
    window's thread waits for :meth:`finish`."""

    def __init__(self, window: _Window) -> None:
        self.waiting: list[tuple[str, Callable[[], None]]] = []
        self._window = window
        self._queue = MainThreadExecutor()
        api = window.ctx.api
        api.main_thread = self._queue
        api.run_short = lambda text, work: self.waiting.append((text, work))

    def work(self) -> str:
        """Run the edit that waits; its progress text."""
        ((text, work),) = self.waiting
        self.waiting.clear()
        failed: list[BaseException] = []

        def run() -> None:
            try:
                work()
            except BaseException as error:
                failed.append(error)

        thread = threading.Thread(target=run)
        thread.start()
        thread.join(60)
        assert not thread.is_alive() and failed == []
        return text

    def finish(self) -> None:
        self._queue.drain()
        self._window.frames(2)


@pytest.fixture
def worker(window: _Window) -> _Worker:
    return _Worker(window)


def test_the_copy_is_what_was_chosen_at_the_click(
    window: _Window, worker: _Worker
) -> None:
    proj = window.proj
    node = _choose_device(window)
    window.type("##copy_count", "2")
    before, steps = _project(proj), len(proj.history())
    options = window.tab.options
    window.click(S.TOOLS_COPY_RUN)
    assert _project(proj) == before and window.status == ""
    # Chosen for the next copy, while this one waits for its turn.
    window.type("##copy_count", "5")
    window.click(f"##cp{node}")
    assert window.tab.selected == set()
    assert worker.work() == S.COPYING
    # The worker has read what the views show, but its result waits for the window's thread.
    assert window.status == ""
    worker.finish()
    assert window.status == f"Created 2 copies  {_SHARED}"
    assert window.tab.options.count == 5
    copied = _project(proj)
    assert [d[:2] for d in copied[0]] == [
        ("1.1.1", "Button"),
        ("1.1.2", "Button"),
        ("1.1.3", "Button"),
    ]
    assert window.plugin.extended_copy_options().devices == options.devices
    assert len(proj.history()) == steps + 1
    assert proj.undo() and _project(proj) == before
    assert proj.redo() and _project(proj) == copied


def test_the_options_of_the_click_are_remembered(
    window: _Window, worker: _Worker
) -> None:
    _choose_device(window)
    chosen = ExtendedCopyOptions(associations=General.CREATE)
    window.tab.options = chosen
    window.click(S.TOOLS_COPY_RUN)
    window.tab.options = ExtendedCopyOptions(associations=General.LOSE)
    assert window.plugin.extended_copy_options().associations is General.KEEP
    worker.work()
    worker.finish()
    assert window.plugin.extended_copy_options().associations is General.CREATE


def test_a_second_click_does_not_copy_twice(
    window: _Window, worker: _Worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = _choose_device(window)
    window.click(S.TOOLS_COPY_RUN)
    with monkeypatch.context() as patched:
        # The button is grayed out meanwhile.
        clicked: list[list[int]] = []
        patched.setattr(window.tab, "copy", clicked.append)
        window.click(S.TOOLS_COPY_RUN)
        assert clicked == []
    window.tab.copy([node])
    assert len(worker.waiting) == 1
    worker.work()
    # Its result is not there yet.
    window.click(S.TOOLS_COPY_RUN)
    assert worker.waiting == []
    worker.finish()
    assert len(window.proj.devices) == 2
    window.click(S.TOOLS_COPY_RUN)
    assert len(worker.waiting) == 1
    worker.work()
    worker.finish()
    assert len(window.proj.devices) == 3


def test_yes_to_the_question_copies_on_the_worker_too(
    window: _Window, worker: _Worker
) -> None:
    _full_group(window)
    before = _project(window.proj)
    window.click(S.TOOLS_COPY_RUN)
    assert worker.waiting == []
    window.click(S.BTN_YES)
    assert _project(window.proj) == before
    worker.work()
    worker.finish()
    assert window.status == "Created 1 copy"
    assert len(window.proj.devices) == 2


def test_the_preview_and_the_options_stay_when_a_copy_is_refused(
    window: _Window, worker: _Worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = window.proj
    _choose_device(window)
    window.tab.options = chosen = ExtendedCopyOptions(associations=General.CREATE)
    window.click(S.COPY_PREVIEW)
    before, steps = _project(proj), len(proj.history())

    def refuse(*_args: Any, **_kwargs: Any) -> list[int]:
        raise SecurityTablesFull("no room")

    with monkeypatch.context() as patched:
        patched.setattr(proj, "extended_copy", refuse)
        window.click(S.TOOLS_COPY_RUN)
        worker.work()
        worker.finish()
    assert window.status == "Created 0 copies  no room"
    assert window.tab.preview is not None and window.tab.options == chosen
    assert window.plugin.extended_copy_options().associations is General.KEEP
    assert _project(proj) == before and len(proj.history()) == steps
    window.click(S.TOOLS_COPY_RUN)
    worker.work()
    worker.finish()
    assert window.status == "Created 1 copy" and window.tab.preview is None


@pytest.mark.parametrize("opened", ["before the copy", "before its result"])
def test_another_project_gets_neither_the_copy_nor_its_result(
    window: _Window, worker: _Worker, tmp_path: Path, opened: str
) -> None:
    proj = window.proj
    _choose_device(window)
    window.tab.options = ExtendedCopyOptions(associations=General.CREATE)
    window.click(S.TOOLS_COPY_RUN)
    copies = 1
    if opened == "before its result":
        worker.work()
        copies = 2
    proj.close()
    # The same ids mean the same devices here: only the session tells them apart.
    proj.open(tmp_path / "p.xknx")
    if opened == "before the copy":
        worker.work()
    worker.finish()
    assert len(proj.devices) == copies
    assert window.status == ""
    assert window.plugin.extended_copy_options().associations is General.KEEP
    # A copy can be made there.
    _choose_device(window)
    window.click(S.TOOLS_COPY_RUN)
    worker.work()
    worker.finish()
    assert window.status == f"Created 1 copy  {_SHARED}"
    assert len(proj.devices) == copies + 1


def test_the_window_tells_before_and_after_the_copy_what_is_shared(
    window: _Window,
) -> None:
    window.frames(2)
    assert window.texts == []
    _choose_device(window)
    # Neither the preview nor a page was opened.
    assert window.tab.preview is None and window.texts == [_HINT]
    window.click(S.COPY_ASSOCIATIONS)
    window.choose("##associations", 1)
    assert window.tab.options.associations is General.CREATE and window.texts == []
    window.choose("##associations", 1)
    assert window.tab.options.associations is General.LOSE and window.texts == []
    window.choose("##associations", -2)
    assert window.texts == [_HINT]
    window.click(S.TOOLS_COPY_RUN)
    assert window.status == f"Created 1 copy  {_SHARED}"
    window.tab.options = ExtendedCopyOptions(associations=General.CREATE)
    window.click(S.TOOLS_COPY_RUN)
    assert window.status == "Created 1 copy"


def test_what_is_shared_is_worked_out_once(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[int, ...]] = []
    real = undo_paste.keeps_group_addresses

    def keeps(paster: Any, ids: Any, options: ExtendedCopyOptions) -> bool:
        asked.append(tuple(ids))
        return real(paster, ids, options)

    monkeypatch.setattr(undo_paste, "keeps_group_addresses", keeps)
    node = _choose_device(window)
    window.frames(20)
    # Nor again for another number of copies.
    window.type("##copy_count", "3")
    window.frames(5)
    assert asked == [(node,)] and window.texts == [_HINT]
    # An edit can change it.
    device = window.proj.devices[0]
    for co in device.get_visible_com_objects():
        for link in window.proj.get_links_for_com_object(co.db_id or 0):
            window.proj.unlink_com_object_from_ga(link.id)
    window.frames(5)
    assert len(asked) == 2 and window.texts == []


def _rooms(window: _Window) -> tuple[int, int]:
    """A floor with "Room 01" and "Pantry" in it, the room chosen to be copied there."""
    proj = window.proj
    house = proj.create_space(None, "Building", "House")
    floor = proj.create_space(house, "Floor", "Ground Floor")
    room = proj.create_space(floor, "Room", "Room 01")
    pantry = proj.create_space(floor, "Room", "Pantry")
    assert floor is not None and room is not None and pantry is not None
    window.tab.set_kind(SourceKind.BUILDING_PARTS)
    window.click(f"    Room 01##cp{room}")
    return floor, pantry


def _room_names(proj: ProjectService) -> list[str]:
    return [
        text.strip()
        for _ident, text in proj.extended_copy_sources(SourceKind.BUILDING_PARTS)
        if text.startswith("    ")
    ]


def test_each_copy_gets_the_name_typed_for_it(window: _Window) -> None:
    floor, _pantry = _rooms(window)
    # A room cannot be at the top: the message says where it can be.
    window.click(S.COPY_PREVIEW)
    window.frames(3)
    (refused,) = window.texts
    assert refused.startswith("“Room 01”") and M.SPACES_TYPE_FLOOR in refused
    window.choose("##copy_target", 3)  # top, building of the project, House, its floor
    assert window.tab.options.target_id == floor
    window.type("##copy_count", "2")

    window.type("##copy_names", "Kitchen\n  Bath \n\nHall")
    assert window.tab.options.copy_names == ("Kitchen", "Bath", "Hall")
    # As many copies as names, whatever was chosen before.
    assert window.tab.options.count == 3
    assert window.texts == [M.COPY_NAMES_FIND_MISSING]
    window.type("##copy_count", "7")
    assert window.tab.options.count == 3
    window.type("##copy_names_find", "Room 01")
    assert window.texts == []

    window.click(S.COPY_PREVIEW)
    preview = window.tab.preview
    assert preview is not None
    assert [r["name"] for r in preview["building_parts"]] == ["Kitchen", "Bath", "Hall"]
    steps = len(window.proj.history())
    window.click(S.TOOLS_COPY_RUN)
    assert window.status == "Created 3 copies"
    assert _room_names(window.proj) == ["Room 01", "Pantry", "Kitchen", "Bath", "Hall"]
    assert len(window.proj.history()) == steps + 1

    # The names are for this copy only: the fields are empty, the number chosen is back.
    window.frames(2)
    options = window.tab.options
    assert (options.copy_names, options.copy_names_find) == ((), "")
    assert options.count == 2
    assert window.plugin.extended_copy_options(SourceKind.BUILDING_PARTS) == (
        ExtendedCopyOptions(source=SourceKind.BUILDING_PARTS)
    )


def test_a_chosen_room_without_the_text_is_named_in_the_preview(
    window: _Window,
) -> None:
    _floor, pantry = _rooms(window)
    window.click(f"    Pantry##cp{pantry}")
    window.choose("##copy_target", 3)
    window.type("##copy_names_find", "Room 01")
    assert window.texts == [M.COPY_NAMES_MISSING]
    window.type("##copy_names", "Kitchen")
    window.click(S.COPY_PREVIEW)
    window.frames(2)
    assert window.texts == [S.COPY_WITHOUT_TEXT.format(names="Pantry")]


def test_the_names_go_with_the_project(window: _Window) -> None:
    window.type("##copy_names", "Kitchen\nBath")
    # They stay when something else is copied, but not in another project.
    window.tab.set_kind(SourceKind.TRADES)
    window.frames(2)
    assert window.tab.options.copy_names == ("Kitchen", "Bath")
    window.tab.reset()
    window.frames(2)
    assert (window.tab.options.copy_names, window.tab.options.count) == ((), 1)
