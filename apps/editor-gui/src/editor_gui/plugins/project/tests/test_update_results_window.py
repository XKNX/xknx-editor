"""The window with what all updates since the project was opened did, the button that opens it, and
"Copy All" in it and in the window after an update."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import datetime
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _data
from fastmcp import Client
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.application_update_loss_support import (
    CHANGED,
    DialogFrames,
    UpdateSetup,
)
from editor_gui.plugins.project.ui import configure
from editor_gui.plugins.project.ui.configure import ConfigurePanel
from editor_gui.plugins.project.ui.update_loss import (
    UpdateLossDialog,
    UpdateResultsDialog,
)
from editor_gui.tests.mcp.server_support import _build_project_plugin
from editor_gui.widgets.strings import S as WIDGET_S
from xknxeditor.app.local_time import date_time_text
from xknxeditor.app.plugins.project.application_update import (
    ApplicationUpdateLoss,
    LostParameter,
)
from xknxeditor.app.plugins.project.service_mixins.app_change import (
    ApplicationUpdateResult,
    ApplicationUpdates,
    DeviceUpdate,
    NotUpdated,
    UpdateApplicationResult,
)

_TIME = datetime.datetime.now(datetime.UTC)
_LOSS = ApplicationUpdateLoss(
    parameters=(LostParameter("General > Mode", "Timed"),), channels=("Hall",)
)


def _updated(node_id: int, name: str, loss: ApplicationUpdateLoss) -> DeviceUpdate:
    return DeviceUpdate(
        node_id,
        name,
        UpdateApplicationResult(new_version=2, kept=1, dropped=1, lost=loss),
    )


_MADE = ApplicationUpdates(
    (
        _updated(1, "1.1.1 A", _LOSS),
        _updated(2, "1.1.2 B", ApplicationUpdateLoss()),
        DeviceUpdate(3, "1.1.3 C", why=NotUpdated.NO_NEWER_VERSION, reason="None"),
        DeviceUpdate(4, "1.1.4 D", why=NotUpdated.PROGRAMMING, reason="Busy"),
    )
)


@pytest.fixture
def window(monkeypatch: pytest.MonkeyPatch) -> Iterator[DialogFrames]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield DialogFrames(monkeypatch)
    imgui.destroy_context(context)


@pytest.fixture
def copied(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What was copied, kept out of the clipboard of the computer."""
    texts: list[str] = []
    monkeypatch.setattr(imgui, "set_clipboard_text", texts.append)
    return texts


def _count(text: Any, count: int) -> str:
    return text(count).format(count=count)


_RESULT_TEXTS = [
    _count(S.UPDATE_APP_NOT_UPDATED, 1),
    "1.1.4 D: Busy",
    S.UPDATE_APP_REMOVED,
    "1.1.1 A",
    S.EDITOR_TAB_PARAMETERS.format(count=1),
    "General > Mode: Timed",
    S.CHANGE_APP_LOSS_CHANNELS.format(count=1),
    "Hall",
    S.UPDATE_APP_NOTHING_REMOVED,
    "1.1.2 B",
    _count(S.UPDATE_APP_WITHOUT, 1),
    "1.1.3 C",
]


def _lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line]


def test_the_newest_is_shown_and_all_are_copied(
    window: DialogFrames, copied: list[str]
) -> None:
    older = ApplicationUpdates((_updated(9, "1.1.9 Older", _LOSS),))
    results = [
        ApplicationUpdateResult(_TIME, _MADE, (2, _TIME)),
        ApplicationUpdateResult(_TIME, older, (1, _TIME), undone=True),
    ]
    dialog = UpdateResultsDialog(lambda: results)
    assert window.frame(dialog) == []
    dialog.open()
    for _ in range(3):
        shown = window.frame(dialog)
    # Older ones are folded up.
    assert shown == _RESULT_TEXTS
    assert window.buttons == (WIDGET_S.COPY_ALL, S.BTN_CLOSE)
    window.frame(dialog, answer=0)
    (text,) = copied
    newest, _, rest = text.partition("\n\n\n")
    assert _lines(newest)[1:] == _RESULT_TEXTS
    time = _lines(newest)[0]
    # With the date, also today.
    assert time == date_time_text(_TIME, seconds=True)
    assert _lines(rest)[0] == S.UPDATE_APP_UNDONE.format(time=time)
    assert "1.1.9 Older" in rest
    # Copying leaves it open.
    assert window.frame(dialog) == _RESULT_TEXTS
    window.frame(dialog, answer=1)
    assert window.frame(dialog) == []


def test_another_project_closes_it(window: DialogFrames) -> None:
    result = ApplicationUpdateResult(_TIME, _MADE, (1, _TIME))
    dialog = UpdateResultsDialog(lambda: [result])
    dialog.open()
    for _ in range(3):
        assert window.frame(dialog)
    dialog.cancel()
    window.frame(dialog)
    assert window.frame(dialog) == []
    # Not closed right away the next time.
    dialog.cancel()
    window.frame(dialog)
    dialog.open()
    assert all(window.frame(dialog) for _ in range(3))


def test_the_window_after_an_update_copies_all_it_shows(
    window: DialogFrames, copied: list[str]
) -> None:
    many = tuple(LostParameter(f"Page > Setting {n}", "On") for n in range(200))
    dialog = UpdateLossDialog()
    dialog.open(
        ApplicationUpdates(
            (*_MADE.devices, _updated(5, "1.1.5 E", ApplicationUpdateLoss(many)))
        )
    )
    for _ in range(3):
        shown = window.frame(dialog)
    assert window.buttons == (WIDGET_S.COPY_ALL, S.BTN_OK)
    window.frame(dialog, answer=0)
    (text,) = copied
    # Also what is scrolled out of view.
    assert _lines(text) == shown
    assert "Page > Setting 199: On" in shown
    assert S.UPDATE_APP_LOST in shown
    assert window.frame(dialog)
    window.frame(dialog, answer=1)
    assert window.frame(dialog) == []


@pytest.mark.parametrize("width", [320, 1000])
def test_long_lines_wrap(
    window: DialogFrames, monkeypatch: pytest.MonkeyPatch, width: int
) -> None:
    imgui.get_io().display_size = imgui.ImVec2(width, 800)
    long = "A long name of a parameter " * 12 + "W" * 200
    loss = ApplicationUpdateLoss(
        parameters=(LostParameter(long, long),), channels=(long,)
    )
    failed = DeviceUpdate(2, long, why=NotUpdated.PROGRAMMING, reason=long)
    made = ApplicationUpdates((_updated(1, long, loss), failed))
    beyond: list[str] = []
    tall: list[str] = []
    draw = imgui.text_wrapped

    def text_wrapped(text: str) -> None:
        draw(text)
        found = imgui.internal.get_current_window()
        if imgui.get_item_rect_max().x > found.work_rect.max.x + 1:
            beyond.append(text)
        if imgui.get_item_rect_size().y > 2 * imgui.get_text_line_height():
            tall.append(text)

    monkeypatch.setattr(imgui, "text_wrapped", text_wrapped)
    after = UpdateLossDialog()
    after.open(made)
    results = UpdateResultsDialog(
        lambda: [ApplicationUpdateResult(_TIME, made, (1, _TIME))]
    )
    for dialog in (after, results):
        if dialog is results:
            results.open()
        for _ in range(5):
            beyond.clear()
            tall.clear()
            window.frame(dialog)
        assert beyond == []
        assert f"{long}: {long}" in tall
        window.frame(dialog, answer=1)
        window.frame(dialog)


class _Button:
    """The button beside "Update"."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.some = self.disabled = False
        self.opened = 0
        self.tooltip = ""
        panel = self.panel = ConfigurePanel.__new__(ConfigurePanel)
        panel._on_show_update_results = self._open
        panel._has_update_results = lambda: self.some
        monkeypatch.setattr(configure, "same_line_if_fits", lambda _width: None)
        monkeypatch.setattr(configure, "button_width", lambda _label: 0.0)
        monkeypatch.setattr(
            configure,
            "imgui",
            SimpleNamespace(
                begin_disabled=lambda value: setattr(self, "disabled", value),
                end_disabled=lambda: None,
                button=lambda _label: not self.disabled,
                is_item_hovered=lambda _flags: True,
                HoveredFlags_=imgui.HoveredFlags_,
                set_tooltip=lambda text: setattr(self, "tooltip", text),
            ),
        )

    def _open(self) -> None:
        self.opened += 1


def test_the_button_is_gray_until_there_is_something_to_show(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    button = _Button(monkeypatch)
    button.panel._render_update_results_button()
    assert button.disabled and not button.opened
    assert button.tooltip == S.UPDATE_APP_RESULTS_NONE
    button.some, button.tooltip = True, ""
    button.panel._render_update_results_button()
    assert button.opened == 1 and not button.tooltip


async def test_an_update_over_mcp_is_shown_and_ends_with_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, window: DialogFrames
) -> None:
    setup = UpdateSetup(tmp_path, monkeypatch)
    plugin = _build_project_plugin(setup.ctx.api)
    panel, dialog = plugin._configure_panel, plugin._update_results_dialog
    assert not panel._has_update_results()
    setup.new_version(CHANGED)
    setup.link_and_describe()
    async with Client(build_server(setup.ctx)) as client:
        await _data(client, "project_update_application", node_id=setup.row.id)
    assert panel._has_update_results()
    assert panel._on_show_update_results is not None
    panel._on_show_update_results()
    for _ in range(3):
        shown = window.frame(dialog)
    assert any("0/0/2 Light" in line for line in shown)
    setup.project.new(tmp_path / "other.xknx")
    assert not panel._has_update_results()
    setup.project.close()
