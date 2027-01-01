"""Opening a project that asks a question first, also when it asks for its password after that: its
file on the network drive and local copy both changed, or a newer version has written it."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.widgets.toasts import Toasts
from xknxeditor.app.plugins.project.local_copy import LocalCopyConflict
from xknxeditor.proj import NewerProject, ProjectPasswordRequired


@pytest.fixture(autouse=True)
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


class _App:
    """The parts of the app that open a project, the opening itself recorded."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.opened: list[tuple[str | None, str | None]] = []
        self.password: str | None = None
        # Written by a newer version, instead of changed at two places.
        self.newer = False
        app = self.app = KnxGuiApp.__new__(KnxGuiApp)
        parts: dict[str, Any] = {
            "_project_service": SimpleNamespace(
                switching_project=nullcontext,
                open=self._open,
                path=None,
                generation=0,
                mirroring_active=False,
                read_only_notice=None,
                location_needs_local_copy=lambda _path: False,
            ),
            "_bg_thread": None,
            "_run_bg": lambda _text, work, **_options: work(),
            "_prepare_views": lambda: None,
            "_add_recent": lambda _path: None,
            "_require_password_if_secure": lambda: None,
            "_copy_conflict": None,
            "_newer_project": None,
            "_open_password_newer": None,
            "_open_password_path": None,
            "_open_password_requested": False,
            "_open_password": "",
            "_open_password_error": None,
            "_open_password_conflict": None,
        }
        for name, value in parts.items():
            setattr(app, name, value)

    def _open(
        self,
        path: Path,
        password: str | None,
        *,
        on_conflict: str | None,
        newer: str | None,
    ) -> None:
        if self.newer and newer is None:
            raise NewerProject(path)
        if not self.newer and on_conflict is None:
            raise LocalCopyConflict(self.path, path)
        if password != self.password:
            raise ProjectPasswordRequired("password")
        self.opened.append((password, newer if self.newer else on_conflict))

    def start(self) -> None:
        self.app._open_xknx(str(self.path), lambda *_: None)  # pyright: ignore[reportPrivateUsage]


def _frames(render: Callable[[], None], count: int = 3) -> list[str]:
    for _ in range(count):
        imgui.new_frame()
        render()
        imgui.end_frame()
    return [popup.window.name for popup in imgui.get_current_context().open_popup_stack]


def _answer(monkeypatch: pytest.MonkeyPatch, button: int | None) -> list[list[str]]:
    shown: list[list[str]] = []

    def buttons(*labels: str) -> int | None:
        shown.append(list(labels))
        return button

    patch_app_global(monkeypatch, "dialog_buttons", buttons)
    return shown


@pytest.fixture
def app(tmp_path: Path) -> _App:
    path = tmp_path / "house.xknx"
    path.write_bytes(b"")
    return _App(path)


@pytest.mark.parametrize(
    ("button", "opened"), [(0, [(None, "local")]), (1, [(None, "network")]), (2, [])]
)
def test_the_user_chooses_the_version(
    app: _App,
    monkeypatch: pytest.MonkeyPatch,
    button: int,
    opened: list[tuple[str | None, str | None]],
) -> None:
    render = app.app._render_copy_conflict_modal  # pyright: ignore[reportPrivateUsage]
    app.start()
    shown = _answer(monkeypatch, None)
    (dialog,) = _frames(render)
    assert dialog.startswith(S.COPY_CONFLICT_TITLE)
    assert shown[-1] == [
        S.COPY_CONFLICT_USE_LOCAL,
        S.COPY_CONFLICT_USE_NETWORK,
        S.BTN_CANCEL,
    ]
    _answer(monkeypatch, button)
    _frames(render, 1)
    assert app.opened == opened
    assert _frames(render) == []


def test_the_choice_holds_while_the_password_is_asked_for(
    app: _App, monkeypatch: pytest.MonkeyPatch
) -> None:
    app.password = "secret"
    app.start()
    _answer(monkeypatch, 1)
    _frames(app.app._render_copy_conflict_modal)  # pyright: ignore[reportPrivateUsage]
    assert app.opened == []
    app.app._open_password = "secret"  # pyright: ignore[reportPrivateUsage]
    _answer(monkeypatch, None)
    _frames(app.app._render_open_password_modal)  # pyright: ignore[reportPrivateUsage]
    app.app._open_password = "secret"  # pyright: ignore[reportPrivateUsage]
    _answer(monkeypatch, 0)
    _frames(app.app._render_open_password_modal, 1)  # pyright: ignore[reportPrivateUsage]
    assert app.opened == [("secret", "network")]


def test_messages_about_local_copies_are_shown_once() -> None:
    notices = [("error", "not written"), ("warning", "kept")]
    app = KnxGuiApp.__new__(KnxGuiApp)
    parts: dict[str, Any] = {
        "_mirror_notice": None,
        "_read_only_notice": None,
        "_toasts": Toasts(),
        "_log_service": SimpleNamespace(take_new=list),
        "_catalog_service": SimpleNamespace(take_filled=lambda: None),
        "_project_service": SimpleNamespace(
            take_notices=lambda: [notices.pop(0) for _ in list(notices)]
        ),
    }
    for name, value in parts.items():
        setattr(app, name, value)
    _frames(app._render_toasts)  # pyright: ignore[reportPrivateUsage]
    assert [(t.level, t.text) for t in parts["_toasts"].items] == [
        ("error", "not written"),
        ("warning", "kept"),
    ]


@pytest.mark.parametrize(
    ("button", "opened"), [(0, [(None, "copy")]), (1, [(None, "anyway")]), (2, [])]
)
def test_a_project_of_a_newer_version(
    app: _App,
    monkeypatch: pytest.MonkeyPatch,
    button: int,
    opened: list[tuple[str | None, str | None]],
) -> None:
    app.newer = True
    render = app.app._render_newer_project_modal  # pyright: ignore[reportPrivateUsage]
    app.start()
    shown = _answer(monkeypatch, None)
    (dialog,) = _frames(render)
    assert dialog.startswith(S.NEWER_PROJECT_TITLE)
    assert shown[-1] == [S.NEWER_PROJECT_COPY, S.PROJECT_OPEN_ANYWAY, S.BTN_CANCEL]
    _answer(monkeypatch, button)
    _frames(render, 1)
    assert app.opened == opened
    assert _frames(render) == []


def test_that_answer_holds_while_the_password_is_asked_for(
    app: _App, monkeypatch: pytest.MonkeyPatch
) -> None:
    app.newer, app.password = True, "secret"
    app.start()
    _answer(monkeypatch, 0)
    _frames(app.app._render_newer_project_modal)  # pyright: ignore[reportPrivateUsage]
    assert app.opened == []
    app.app._open_password = "secret"  # pyright: ignore[reportPrivateUsage]
    _frames(app.app._render_open_password_modal)  # pyright: ignore[reportPrivateUsage]
    assert app.opened == [("secret", "copy")]
