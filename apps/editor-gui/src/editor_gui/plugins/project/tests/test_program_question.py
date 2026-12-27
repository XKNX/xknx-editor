"""The question a Program press asks belongs to the device it was pressed for: it names that
device, and once another device is shown it closes without starting anything."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import configure
from xknxeditor.app.device import device_label
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.download.scope import DownloadScope

from ._clicks import Clicks
from .project_switch_support import _FIRST, _SECOND, Editor, _frames, _popup_open
from .project_switch_support import editor as editor
from .project_switch_support import files as files

# What asks, as (scope, whether the plugin is missing, whether the serial number is used twice).
_ASKING = pytest.mark.parametrize(
    ("scope", "plugin", "serial"),
    [
        (DownloadScope.UNLOAD, False, False),
        (DownloadScope.UNLOAD_ALL, False, False),
        (DownloadScope.OVERWRITE_INDIVIDUAL_ADDRESS, False, False),
        (DownloadScope.FULL, True, False),
        (DownloadScope.INDIVIDUAL_ADDRESS, False, True),
    ],
    ids=["unload", "unload all", "overwrite address", "plugin", "serial number"],
)


class Question:
    """The editor panel with the second device shown and its question open."""

    def __init__(self, editor: Editor, monkeypatch: pytest.MonkeyPatch) -> None:
        self.project = editor.project
        self.panel = editor.configure
        self.started: list[tuple[int, DownloadScope]] = []
        self.texts: list[str] = []
        self.clicks = Clicks(monkeypatch, configure)
        # Not loaded in the background.
        self.panel._application_ready = None
        self.panel._on_program_device = lambda device, request: self.started.append(
            (device.node_id, request.scope)
        )
        real_text = imgui.text_wrapped
        monkeypatch.setattr(
            imgui,
            "text_wrapped",
            lambda text: (self.texts.append(text), real_text(text)),
        )

    def select(self, node_id: int) -> None:
        self.project.selected_device = self.project.find_device_by_node_id(node_id)

    def frames(self, count: int = 2) -> None:
        self.texts.clear()
        _frames(self.panel.render, count)

    def ask(self, scope: DownloadScope = DownloadScope.UNLOAD) -> None:
        self.panel._download_scope = scope
        self.select(_SECOND)
        self.frames()
        self.clicks.items.add(S.BTN_PROGRAM_DEVICE)
        self.frames(3)
        assert _popup_open()
        assert self.started == []

    def confirm(self) -> None:
        self.clicks.button = {
            DownloadScope.UNLOAD: M.SCOPE_UNLOAD,
            DownloadScope.UNLOAD_ALL: M.SCOPE_UNLOAD,
            DownloadScope.OVERWRITE_INDIVIDUAL_ADDRESS: S.BTN_OVERWRITE_ADDRESS,
        }.get(self.panel._download_scope, S.BTN_PROGRAM_DEVICE)
        self.frames()


@pytest.fixture
def question(editor: Editor, monkeypatch: pytest.MonkeyPatch) -> Question:
    return Question(editor, monkeypatch)


@pytest.fixture
def ask(question: Question, monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    def asked(scope: DownloadScope, plugin: bool, serial: bool) -> None:
        monkeypatch.setattr(
            configure,
            "download_needs_plugin_confirmation",
            lambda *_args, **_kwargs: plugin,
        )
        if serial:
            panel: Any = question.panel
            panel._project_serial = lambda _device: b"\x00\x08\x01\x02\x03\x04"
            panel._use_serial_number_default = lambda: True
            panel._find_serial_owner = lambda _device, _serial: "Dimmer"
        question.ask(scope)

    return asked


@_ASKING
def test_the_question_closes_when_another_device_is_shown(
    question: Question,
    ask: Callable[..., None],
    scope: DownloadScope,
    plugin: bool,
    serial: bool,
) -> None:
    ask(scope, plugin, serial)
    # As an MCP client does: the window behind the question takes no click.
    question.select(_FIRST)
    question.confirm()
    assert question.started == []
    assert not _popup_open()


@_ASKING
def test_the_question_names_its_device_and_starts_it(
    question: Question,
    ask: Callable[..., None],
    scope: DownloadScope,
    plugin: bool,
    serial: bool,
) -> None:
    ask(scope, plugin, serial)
    device = question.project.find_device_by_node_id(_SECOND)
    assert device is not None
    assert device_label(device) == "1.1.2  A device 2"
    assert question.texts.count(device_label(device)) == 3
    question.confirm()
    assert question.started == [(_SECOND, scope)]
    assert not _popup_open()


def test_the_question_stays_while_its_device_changes(question: Question) -> None:
    question.ask()
    # The device is built again.
    question.project.set_device_name(_SECOND, "A device 2", "Renamed")
    question.frames(1)
    assert "1.1.2  Renamed" in question.texts
    question.confirm()
    assert question.started == [(_SECOND, DownloadScope.UNLOAD)]


def test_the_question_closes_when_its_device_is_deleted(question: Question) -> None:
    question.ask()
    question.project.remove_device(_SECOND)
    question.project.set_multi_selection(None, [])
    question.confirm()
    assert question.started == []
    assert not _popup_open()


def test_the_question_closes_when_no_device_is_shown(question: Question) -> None:
    question.ask()
    for node_id in (_FIRST, _SECOND):
        question.project.remove_device(node_id)
    question.project.set_multi_selection(None, [])
    question.frames()
    # Left open, it would take every click without being seen.
    assert not _popup_open()
    question.project.undo()
    question.confirm()
    assert question.started == []
    assert not _popup_open()


def test_the_question_of_a_device_still_shown_goes_with_it(
    question: Question, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The former device stays shown while a field stores its edit: the question is still its
    own, and closes with it."""
    question.ask()
    stored = False
    monkeypatch.setattr(configure, "edit_being_stored", lambda: not stored)
    question.select(_FIRST)
    question.frames(1)
    assert _popup_open()
    assert "1.1.2  A device 2" in question.texts
    stored = True
    question.confirm()
    assert question.started == []
    assert not _popup_open()


def test_a_question_asked_for_a_device_still_shown_is_not_the_next_ones(
    question: Question, monkeypatch: pytest.MonkeyPatch
) -> None:
    question.panel._download_scope = DownloadScope.UNLOAD
    question.select(_SECOND)
    question.frames()
    stored = False
    monkeypatch.setattr(configure, "edit_being_stored", lambda: not stored)
    question.select(_FIRST)
    question.clicks.items.add(S.BTN_PROGRAM_DEVICE)
    question.frames(1)
    assert _popup_open()
    stored = True
    question.confirm()
    assert question.started == []
    assert not _popup_open()
