"""The monitor window drawn without a screen, driven by the labels of its buttons."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui import file_dialogs


@dataclass
class FileDialog:
    """A file dialog that stays open until :meth:`choose`."""

    suggested: str = ""
    _chosen: str | None = None

    def choose(self, path: Path | str) -> None:
        self._chosen = str(path)

    def ready(self, timeout: int = 0) -> bool:
        return self._chosen is not None

    def kill(self) -> bool:
        return True


class SaveDialog(FileDialog):
    def result(self) -> str:
        return self._chosen or ""


class OpenDialog(FileDialog):
    def result(self) -> list[str]:
        return [self._chosen] if self._chosen else []


@dataclass
class Screen:
    """Draws ``draw`` in a window; :meth:`click` presses a button or radio button by its label
    (without the ``##`` part unless given), as a user could: only one that is shown and enabled."""

    monkeypatch: pytest.MonkeyPatch
    draw: Callable[[], None]
    # What the last frame showed.
    texts: list[str] = field(default_factory=list[str])
    buttons: dict[str, bool] = field(default_factory=dict[str, bool])
    # Where each text is, its middle.
    places: dict[str, imgui.ImVec2] = field(default_factory=dict[str, imgui.ImVec2])
    # The file dialogs opened so far.
    saving: list[SaveDialog] = field(default_factory=list[SaveDialog])
    opening: list[OpenDialog] = field(default_factory=list[OpenDialog])
    size: tuple[float, float] = (1000, 700)
    _press: str | None = None

    def __post_init__(self) -> None:
        for name in ("button", "radio_button"):
            self.monkeypatch.setattr(imgui, name, self._pressable(getattr(imgui, name)))
        for name, position in (
            ("text", 0),
            ("text_unformatted", 0),
            ("text_disabled", 0),
            ("text_colored", 1),
            ("text_wrapped", 0),
        ):
            self.monkeypatch.setattr(
                imgui, name, self._noted(getattr(imgui, name), position)
            )

        def save_file(_title: str, name: str = "", *_args: Any) -> SaveDialog:
            self.saving.append(SaveDialog(name))
            return self.saving[-1]

        def open_file(*_args: Any) -> OpenDialog:
            self.opening.append(OpenDialog())
            return self.opening[-1]

        self.monkeypatch.setattr(file_dialogs, "save_file", save_file)
        self.monkeypatch.setattr(file_dialogs, "open_file", open_file)

    def _pressable(self, real: Callable[..., Any]) -> Callable[..., bool]:
        def widget(label: str, *args: Any) -> bool:
            flags = imgui.get_current_context().current_item_flags
            enabled = not flags & imgui.ItemFlags_.disabled
            self.buttons[label] = enabled
            real(label, *args)
            if enabled and self._press in (label, label.split("##")[0]):
                self._press = None
                return True
            return False

        return widget

    def _noted(self, real: Callable[..., None], position: int) -> Callable[..., None]:
        def text(*args: Any) -> None:
            self.texts.append(args[position])
            real(*args)
            self.places[args[position]] = (
                imgui.get_item_rect_min() + imgui.get_item_rect_max()
            ) * 0.5

        return text

    def frame(self) -> None:
        self.texts, self.buttons, self.places = [], {}, {}
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(*self.size))
        imgui.begin("monitor")
        self.draw()
        imgui.end()
        imgui.end_frame()

    def click(self, label: str) -> None:
        self._press = label
        self.frame()
        assert self._press is None, f"{label!r} not enabled in {self.buttons}"
        # What the click opened or changed.
        self.frame()

    def hover(self, text: str) -> None:
        """Move the mouse onto ``text``, which the last frame showed."""
        place = self.places[text]
        imgui.get_io().add_mouse_pos_event(place.x, place.y)
        # The window under the mouse is known from the frame before.
        self.frame()
        self.frame()

    def shows(self, text: str) -> bool:
        return text in self.texts
