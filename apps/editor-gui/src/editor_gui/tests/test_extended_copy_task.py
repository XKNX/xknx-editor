"""Tools, Extended Copy runs on a worker like pasting: a toast at once, the progress after a moment
and the result below the tab once the copy is over. With the app's own frame order, worker threads
and queue, and real clicks in the tab where it matters."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui import classic as main
from editor_gui.app import background
from editor_gui.plugins.project import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.plugins.project.ui import extended_copy as tab_module
from xknxeditor.app.plugins.project.extended_copy import (
    AddressOption,
    ExtendedCopyOptions,
    General,
    PageOptions,
    SourceKind,
)
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.paste import Paster
from xknxeditor.proj import ProjectWriteError, WriteProblem

from .short_tasks_support import _Tasks

# pyright: reportPrivateUsage=false


class _Copying:
    """The app with the Tools window showing group addresses to copy."""

    def __init__(self, app: _Tasks) -> None:
        self.app = app
        self.project = app._project_service
        app.api.operations = OperationsService(app.api)
        self.plugin: Any = ProjectPlugin(app.api)
        self.panel = self.plugin._tools_panel
        self.tab = self.panel._copy_tab
        app.panel = self.panel.render
        for address in ("1/1/10", "1/2/20"):
            self.project.create_group_address(address, f"Light {address}")
        app.frames(2)
        self.tab.set_kind(SourceKind.GROUP_ADDRESSES)
        self.choose("1/1/10")
        app.frames(2)

    def choose(self, *addresses: str) -> None:
        self.tab.selected = {
            ga.id for ga in self.project.group_addresses if ga.address in addresses
        }

    def fill(self, middle: int) -> None:
        """Take every free address of the middle group 1/``middle``."""
        used = {ga.address for ga in self.project.group_addresses}
        with self.project.one_undo_step():
            for sub in range(256):
                if (address := f"1/{middle}/{sub}") not in used:
                    self.project.create_group_address(address, "Taken")

    def copy(self) -> None:
        """What a click on the button does."""
        self.tab.copy(self.tab.source_ids(self.project.devices))

    def addresses(self) -> list[tuple[str, str]]:
        return sorted((ga.address, ga.name) for ga in self.project.group_addresses)

    def steps(self) -> int:
        return len(self.project.history())

    @property
    def status(self) -> str:
        return self.panel._status


@pytest.fixture
def settings_file(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    stored: dict[str, Any] = {}
    monkeypatch.setattr(
        "xknxeditor.app.settings.load_settings", lambda _n: dict(stored)
    )
    monkeypatch.setattr(
        "xknxeditor.app.settings.save_settings", lambda _n, data: stored.update(data)
    )
    return stored


@pytest.fixture
def window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, settings_file: dict[str, Any]
) -> Iterator[_Copying]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(1000, 2000)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    params = SimpleNamespace(fps_idling=SimpleNamespace(fps_idle=0.0, fps_max=0.0))
    monkeypatch.setattr(background.hello_imgui, "get_runner_params", lambda: params)
    # The window stands still no longer than needed for what a test holds up on purpose.
    monkeypatch.setattr(background, "_SHORT_TASK", 0.01)
    app = _Tasks(tmp_path, Clicks(monkeypatch, main))
    yield _Copying(app)
    app.finish_tasks()
    app._project_service.close()
    imgui.destroy_context(context)


class _Held:
    """The copy stops halfway, on whatever thread makes it, until ``over`` is set."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.halfway, self.over = threading.Event(), threading.Event()
        self.threads: list[threading.Thread] = []
        real = Paster.copy_planned

        def copy_planned(paster: Paster, plan: Any) -> list[int]:
            created = real(paster, plan)
            self.threads.append(threading.current_thread())
            self.halfway.set()
            # On the window's own thread nobody could set it.
            if threading.current_thread() is not threading.main_thread():
                self.over.wait(20)
            return created

        monkeypatch.setattr(Paster, "copy_planned", copy_planned)


def _directly(window: _Copying, _patch: pytest.MonkeyPatch) -> None:
    window.copy()


def _after_the_question(window: _Copying, monkeypatch: pytest.MonkeyPatch) -> None:
    window.fill(2)
    window.choose("1/1/10", "1/2/20")
    window.app.frames(1)
    window.copy()
    assert window.app.toasts() == []
    window.app.frames(1)
    with monkeypatch.context() as patched:
        patched.setattr(tab_module, "dialog_buttons", lambda *_a, **_k: 0)
        window.app.frames(1)


@pytest.mark.parametrize("start", [_directly, _after_the_question])
def test_the_window_goes_on_drawing_and_tells_what_it_does(
    window: _Copying,
    monkeypatch: pytest.MonkeyPatch,
    start: Callable[[_Copying, pytest.MonkeyPatch], None],
) -> None:
    app, held = window.app, _Held(monkeypatch)
    start(window, monkeypatch)
    # Seen at once, before anything is copied.
    assert app.toasts() == [S.COPYING] and held.threads == []
    count = len(window.addresses())
    steps = window.steps()
    app.frames(4)
    assert held.halfway.wait(20)
    assert held.threads != [threading.main_thread()]
    app.frames(2)
    assert app.dialogs[-1] and app._progress_text == S.COPYING and app.toasts() == []
    assert window.status == ""
    held.over.set()
    app.finish_tasks()
    app.frames(2)
    assert not app.dialogs[-1]
    assert window.status == "Created 1 copy"
    assert len(window.addresses()) == count + 1 and window.steps() == steps + 1


def test_undo_pressed_during_the_copy_takes_it_back_as_one_step(
    window: _Copying, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, held = window.app, _Held(monkeypatch)
    window.tab.options = ExtendedCopyOptions(
        source=SourceKind.GROUP_ADDRESSES,
        count=3,
        group_addresses=PageOptions(General.CREATE, AddressOption.FILL_UP),
    )
    before = window.addresses()
    window.copy()
    app.frames(4)
    assert held.halfway.wait(20)
    app._undo()
    app.frames(2)
    held.over.set()
    app.finish_tasks()
    assert window.addresses() == before
    app._redo()
    app.finish_tasks()
    assert [a for a, _name in window.addresses() if a.startswith("1/1/")] == [
        "1/1/0",
        "1/1/1",
        "1/1/10",
        "1/1/2",
    ]


def test_a_project_that_cannot_be_written_stays_as_it_was(
    window: _Copying, monkeypatch: pytest.MonkeyPatch, settings_file: dict[str, Any]
) -> None:
    app, real = window.app, Paster.copy_planned

    def fails(paster: Paster, plan: Any) -> list[int]:
        real(paster, plan)
        raise ProjectWriteError(WriteProblem.READ_ONLY, "write-protected")

    window.copy()
    app.finish_tasks()
    assert window.status == "Created 1 copy"
    settings_file.clear()
    before, steps = window.addresses(), window.steps()
    with monkeypatch.context() as patched:
        patched.setattr(Paster, "copy_planned", fails)
        window.copy()
        app.finish_tasks()
    assert app.toasts() == ["write-protected"]
    # Not the result of the copy before either.
    assert window.status == "" and settings_file == {}
    assert window.addresses() == before and window.steps() == steps
    # The button works again.
    window.copy()
    app.finish_tasks()
    assert window.status == "Created 1 copy"
    assert len(window.addresses()) == len(before) + 1
