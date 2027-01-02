"""The Gira DALI window used with the mouse and the keyboard, as a user does."""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from imgui_bundle import imgui

from xknxeditor.app.plugins.project.messages import S as M

from .gira_dali_window import LINE, GiraWindow, imgui_screen


class MouseWindow(GiraWindow):
    """The window with real input, its operations as in :class:`GiraWindow`. ``tab`` is the test
    tab that is open, ``line`` the DALI line that is chosen."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, tab: str = "ecg", line: int = 0
    ) -> None:
        super().__init__(monkeypatch)
        self.tab = tab
        self.frames(4)
        if line:
            self.choose_line(line)

    def _pressed(self, label: str, usable: bool, pressed: bool) -> bool:
        return pressed

    def _entered(
        self, label: str, usable: bool, current: Any, entered: tuple[bool, Any]
    ) -> tuple[bool, Any]:
        return entered

    def _begin_tab_bar(self, real: Any, label: str, *args: Any) -> bool:
        return real(label, *args)

    def _end_tab_bar(self, real: Any) -> None:
        real()

    def _tab_chosen(self, real: Any, label: str, chosen: bool) -> bool:
        return real(label, flags=imgui.TabItemFlags_.set_selected if chosen else 0)[0]

    def _end_tab_item(self, real: Any) -> None:
        super()._end_tab_item(real)
        real()

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            self.frame()

    def click(self, label: str) -> None:
        left, top, _, bottom = self.find(label).rect
        io = imgui.get_io()
        io.add_mouse_pos_event(left + 5, (top + bottom) / 2)
        self.frames()
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frames()
        self.frames(2)

    def choose_line(self, line: int) -> None:
        self.click(LINE)
        self.click(f"{M.DALI_CHANNEL_N.format(n=line + 1)}##{line}")

    def key(self, key: imgui.Key) -> None:
        for down in (True, False):
            imgui.get_io().add_key_event(key, down)
            self.frames()

    def type(self, field: str, text: str, *, enter: bool) -> None:
        self.click(field)
        io = imgui.get_io()
        io.add_key_event(imgui.Key.mod_ctrl, True)
        self.key(imgui.Key.a)
        io.add_key_event(imgui.Key.mod_ctrl, False)
        self.key(imgui.Key.delete)
        io.add_input_characters_utf8(text)
        self.frames(2 + len(text))
        if enter:
            self.key(imgui.Key.enter)

    def sent(self) -> list[tuple[int, bytes]]:
        """What the gateway gets from the operation the last click queued."""
        self.gateway.sent.clear()
        asyncio.run(self.execute(writes=True))
        self.frames(2)  # without the note that it runs, which moves what is below
        return list(self.gateway.sent)


@pytest.fixture(name="mouse")
def gira_mouse(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Callable[..., MouseWindow]]:
    with imgui_screen():
        imgui.get_io().config_mac_osx_behaviors = False
        yield functools.partial(MouseWindow, monkeypatch)
