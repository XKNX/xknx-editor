"""Comments and installation hints written in the Comment tab: what is typed is stored in the
project once the field is left, as one undo step of the element it was typed for."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui.app.wiring import WiringMixin
from editor_gui.plugins.project.ui.comment import CommentPanel
from editor_gui.widgets.rich_text_edit import RichTextEdit
from editor_gui.widgets.tests._rich_text_input import (
    CTRL,
    RichTextInput,
    headless_context,
    point,
)
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.export_snapshot import capture_export
from xknxeditor.app.plugins.backups.service import BackupService, BackupSettings
from xknxeditor.app.plugins.backups.store import extract_project
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.rich_text import (
    Span,
    parse_rich_text,
    plain_text,
    rich_text_rtf,
)

from .device_config_copy_paste_support import _add, _fixture


class _Tab(RichTextInput):
    """The Comment tab beside an empty part of the window, with two devices and two group
    addresses in the project."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(self._draw, monkeypatch)
        self.folder = folder
        catalog = CatalogService(folder / "c.xknxcatalog")
        catalog.import_knxprod(_fixture())
        self.project = ProjectService(catalog)
        self.log = LogService()
        self.project.set_logger(Logger(self.log, "project"))
        self.project.new(folder / "a.xknx")
        self.devices = [_add(self.project, catalog, f"Device {n}") for n in (1, 2)]
        self.addresses = [
            self.project.create_group_address_value(0x0900 + n, f"Address {n}")
            for n in (1, 2)
        ]
        self.panel = CommentPanel(self.project)
        self.shown = True

    def _draw(self) -> None:
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(600, 600))
        imgui.begin("Comment", None, imgui.WindowFlags_.no_decoration)
        if self.shown:
            self.panel.render()
        imgui.end()
        self.panel.tick()
        imgui.end_frame()
        imgui.render()

    @property
    def hints(self) -> RichTextEdit:
        return self.panel._hints  # pyright: ignore[reportPrivateUsage]

    @property
    def comment(self) -> RichTextEdit:
        return self.panel._comment  # pyright: ignore[reportPrivateUsage]

    def select(self, kind: str, element_id: int) -> None:
        self.project.select_comment_target(kind, element_id)
        self.frame()
        self.frame()

    def write(self, edit: RichTextEdit, text: str) -> None:
        """Type ``text`` at the end of a field, which keeps the focus."""
        self.click(point(edit, 0, 0))
        self.press(imgui.Key.end, CTRL)
        self.type(text)

    def leave(self) -> None:
        self.click((800.0, 700.0))

    def text(self, kind: str, element_id: int, field: str = "comment") -> str:
        stored = self.project.comment(kind, element_id, field)
        assert stored is not None
        return plain_text(parse_rich_text(stored))

    def steps(self) -> int:
        return len(self.project.history())


@pytest.fixture
def tab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Tab]:
    with headless_context():
        made = _Tab(tmp_path, monkeypatch)
        yield made
        made.project.close()


def _elsewhere(tab: _Tab) -> None:
    tab.leave()


def _other_of_its_kind(tab: _Tab) -> None:
    kind, _ = tab.project.comment_target or ("", 0)
    ids = tab.devices if kind == "device" else tab.addresses
    tab.select(kind, ids[1])


def _other_kind(tab: _Tab) -> None:
    kind, _ = tab.project.comment_target or ("", 0)
    if kind == "device":
        tab.select("group_address", tab.addresses[0])
    else:
        tab.select("device", tab.devices[0])


def _other_tab(tab: _Tab) -> None:
    tab.shown = False
    tab.frame()
    tab.frame()


@pytest.mark.parametrize(
    "leave", [_elsewhere, _other_of_its_kind, _other_kind, _other_tab]
)
@pytest.mark.parametrize(
    ("kind", "field"),
    [
        ("device", "comment"),
        ("device", "installation_hints"),
        ("group_address", "comment"),
    ],
)
def test_typed_text_is_one_undo_step_of_its_element(
    tab: _Tab, kind: str, field: str, leave: Callable[[_Tab], None]
) -> None:
    first, second = tab.devices if kind == "device" else tab.addresses
    tab.select(kind, first)
    before = tab.steps()
    tab.write(tab.comment if field == "comment" else tab.hints, "Größe 1\nnew")
    assert tab.steps() == before
    leave(tab)
    tab.frame()
    assert tab.steps() == before + 1
    assert tab.text(kind, first, field) == "Größe 1\nnew"
    assert tab.text(kind, second, field) == ""
    if kind == "device":
        other = "installation_hints" if field == "comment" else "comment"
        assert tab.text(kind, first, other) == ""
    tab.project.undo()
    assert tab.text(kind, first, field) == ""


def test_from_one_field_of_a_device_to_the_other(tab: _Tab) -> None:
    device = tab.devices[0]
    tab.select("device", device)
    tab.write(tab.hints, "hint")
    tab.write(tab.comment, "comment")
    assert tab.text("device", device, "installation_hints") == "hint"
    tab.write(tab.hints, "s")
    assert tab.text("device", device) == "comment"
    tab.leave()
    assert tab.text("device", device, "installation_hints") == "hints"


def test_closing_the_project_stores_the_text_and_its_format(tab: _Tab) -> None:
    device = tab.devices[0]
    tab.select("device", device)
    tab.write(tab.comment, "plain ")
    tab.press(imgui.Key.b, CTRL)
    tab.type("bold")
    tab.project.close()
    tab.frame()
    tab.project.open(tab.folder / "a.xknx")
    assert parse_rich_text(tab.project.comment("device", device) or "") == (
        (Span("plain "), Span("bold", bold=True)),
    )
    # The field shows it so again.
    tab.select("device", device)
    tab.write(tab.comment, "!")
    tab.leave()
    assert parse_rich_text(tab.project.comment("device", device) or "") == (
        (Span("plain "), Span("bold!", bold=True)),
    )


def test_opening_another_project_stores_the_text_in_its_own(tab: _Tab) -> None:
    device = tab.devices[0]
    tab.project.save_as(tab.folder / "b.xknx")
    tab.select("device", device)
    tab.write(tab.hints, "typed in b")
    tab.project.open(tab.folder / "a.xknx")
    tab.select("device", device)
    tab.leave()
    assert tab.text("device", device, "installation_hints") == ""
    tab.project.open(tab.folder / "b.xknx")
    assert tab.text("device", device, "installation_hints") == "typed in b"


def test_save_as_takes_the_text_along(tab: _Tab) -> None:
    device = tab.devices[0]
    tab.select("device", device)
    tab.write(tab.comment, "typed")
    tab.project.save_as(tab.folder / "b.xknx")
    assert tab.text("device", device) == "typed"
    tab.frame()
    assert tab.text("device", device) == "typed"


def test_a_text_that_cannot_be_stored_does_not_keep_the_project_open(
    tab: _Tab, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab.select("device", tab.devices[0])
    tab.write(tab.comment, "typed")

    def fail(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(tab.project, "set_comment", fail)
    tab.project.close()
    assert not tab.project.is_open
    assert [r.event for r in tab.log.get_records() if r.level == "error"] == [
        "could not store the text being edited"
    ]


def test_a_visit_makes_no_undo_step_and_keeps_formatting_not_shown(tab: _Tab) -> None:
    device = tab.devices[0]
    stored = "{\\rtf1\\ansi{\\colortbl;\\red255\\green0\\blue0;}\\pard\\cf1\\fs40 Red text\\par}"
    tab.project.set_comment("device", device, stored)
    tab.select("device", device)
    before = tab.steps()
    tab.click(point(tab.comment, 0, 3))
    tab.click(point(tab.hints, 0, 0))
    tab.leave()
    tab.project.save_as(tab.folder / "b.xknx")
    assert tab.steps() == before
    assert tab.project.comment("device", device) == stored


def test_undo_while_the_field_is_open(tab: _Tab) -> None:
    device = tab.devices[0]
    tab.project.set_comment("device", device, rich_text_rtf(((Span("old"),),)))
    tab.project.set_comment("device", device, rich_text_rtf(((Span("newer"),),)))
    tab.select("device", device)
    tab.click(point(tab.comment, 0, 1))
    tab.project.undo()
    tab.frame()
    tab.type("!")
    tab.leave()
    assert tab.text("device", device) == "o!ld"


def test_typed_text_and_the_change_from_elsewhere_are_both_in_the_history(
    tab: _Tab,
) -> None:
    device = tab.devices[0]
    tab.select("device", device)
    tab.write(tab.comment, "typed")
    # As an MCP client does.
    tab.project.set_comment("device", device, rich_text_rtf(((Span("other"),),)))
    tab.frame()
    tab.leave()
    assert tab.text("device", device) == "typed"
    tab.project.undo()
    assert tab.text("device", device) == "other"


# --- copies made while the caret is still in the field ------------------------------


def _hints_in(path: Path, tab: _Tab) -> str:
    copy = ProjectService(CatalogService(tab.folder / "other.xknxcatalog"))
    copy.set_logger(Logger(LogService(), "project"))
    copy.open(path)
    try:
        stored = copy.comment("device", tab.devices[0], "installation_hints")
        assert stored is not None
        return plain_text(parse_rich_text(stored))
    finally:
        copy.close()


def _typing(tab: _Tab) -> None:
    tab.select("device", tab.devices[0])
    tab.write(tab.hints, "still typing")
    assert tab.text("device", tab.devices[0], "installation_hints") == ""


def test_an_export_has_the_text_being_typed(tab: _Tab) -> None:
    _typing(tab)
    project = tab.project
    prepared = capture_export(
        project,
        project._catalog,  # pyright: ignore[reportPrivateUsage]
        project.download_generation,
    )
    try:
        assert _hints_in(prepared.source, tab) == "still typing"
    finally:
        prepared.cleanup()


def test_a_backup_has_the_text_being_typed(tab: _Tab) -> None:
    _typing(tab)
    backups = BackupService(
        tab.project, tab.project.io_lock, Logger(tab.log, "backups")
    )
    backups.set_settings(BackupSettings(folder=str(tab.folder / "backups")))
    backup = backups.create().future.result(60)
    assert backup is not None
    restored = tab.folder / "restored.xknx"
    extract_project(backup.path, restored)
    assert _hints_in(restored, tab) == "still typing"


@pytest.mark.parametrize("busy", [False, True])
def test_a_browser_download_has_the_text_being_typed(tab: _Tab, busy: bool) -> None:
    """It is made on a thread of the web server, also when another one has the project then."""
    _typing(tab)
    executor = MainThreadExecutor()
    app = cast(
        "Any", SimpleNamespace(_project_service=tab.project, _ui_executor=executor)
    )
    copy = tab.folder / "download.xknx"
    threads: list[threading.Thread] = []
    tab.project.subscribe("storing", lambda: threads.append(threading.current_thread()))
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with tab.project.io_lock:
            held.set()
            release.wait(30)

    other = threading.Thread(target=hold)
    if busy:
        other.start()
        assert held.wait(30)
    download = threading.Thread(
        target=WiringMixin._copy_for_download,  # pyright: ignore[reportPrivateUsage]
        args=(app, copy),
    )
    download.start()
    while download.is_alive():
        executor.drain()  # as each frame does
        if busy and not executor.pending:
            release.set()
        download.join(0.01)
    if busy:
        other.join()
    assert threads == [threading.main_thread()]
    assert _hints_in(copy, tab) == "still typing"
