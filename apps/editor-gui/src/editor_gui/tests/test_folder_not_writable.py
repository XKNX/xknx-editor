"""A project in a folder the editor cannot write to: the dialog says so, and does not promise to
write a local copy back. For a new project or an import it offers another folder."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.proj import ProjectUnreachableError
from xknxeditor.proj.core.addressing import GroupAddressStyle

# pyright: reportPrivateUsage=false


@pytest.fixture(autouse=True)
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


class _App:
    """The parts of the app that ask about the place of a project. What it would do then is
    recorded in ``ran``, the file names it asks for in ``asked``."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, path: Path, notice: str | None
    ) -> None:
        self.monkeypatch = monkeypatch
        self.path = path
        self.ran: list[str] = []
        self.asked: list[str] = []
        self.buttons: list[str] = []
        self.texts: list[str] = []
        self._button: int | None = None
        app = self.app = KnxGuiApp.__new__(KnxGuiApp)
        parts: dict[str, Any] = {
            "_log": Logger(LogService(), "app"),
            "_project_service": SimpleNamespace(
                switching_project=nullcontext,
                new=lambda *_, **__: self.ran.append("new"),
                open=lambda *_, **__: self.ran.append("open"),
                location_needs_local_copy=lambda _path: True,
                unwritable_notice=lambda _path: notice,
                path=None,
                generation=0,
                mirroring_active=True,
                mirror_home=path,
                read_only_notice=None,
                copy_to=lambda _dest: self.ran.append("copied"),
            ),
            "_network_consent": None,
            "_network_consent_requested": False,
            "_mirror_notice": None,
            "_new_project_name": "house",
            "_new_project_style": GroupAddressStyle.THREE_LEVEL,
            "_can_launch_file_dialog": lambda: True,
            "_files": file_dialogs.Asked(),
            "_start_import": lambda _password: self.ran.append("import"),
            "_run_bg": self._run_bg,
            "_run_short": lambda _text, work: work(),
            "_prepare_views": lambda: None,
            "_add_recent": lambda _path: None,
            "_require_password_if_secure": lambda: None,
        }
        for name, value in parts.items():
            setattr(app, name, value)
        monkeypatch.setattr(file_dialogs, "save_file", self._save_file)
        patch_app_global(monkeypatch, "dialog_buttons", self._dialog_buttons)
        monkeypatch.setattr(imgui, "text_wrapped", self.texts.append)

    def _run_bg(self, _text: str, work: Callable[[], None], **_: Any) -> None:
        self.ran.append("work")
        work()

    def _save_file(self, _title: str, name: str, *_: Any, **__: Any) -> None:
        self.asked.append(name)

    def _dialog_buttons(self, *labels: str) -> int | None:
        self.buttons = list(labels)
        return self._button

    def dialog(self) -> str:
        """The title of the dialog shown now, empty when there is none."""
        self._frames(3)
        popups = imgui.get_current_context().open_popup_stack
        return "".join(popup.window.name.split("###")[0] for popup in popups)

    def click(self, button: int) -> None:
        self._button = button
        self._frames(1)
        self._button = None

    def _frames(self, count: int) -> None:
        for _ in range(count):
            self.texts.clear()
            imgui.new_frame()
            self.app._render_network_consent_modal()
            imgui.end_frame()


def _new(app: _App) -> None:
    app.app._do_new_project(str(app.path))


def _import_knxproj(app: _App) -> None:
    app.app._do_import_knxproj("/somewhere/house.knxproj", str(app.path))


def _import_ga_export(app: _App) -> None:
    app.app._do_import_ga_export("/somewhere/house.xml", str(app.path))


@pytest.mark.parametrize("button", [0, 1], ids=["choose folder", "cancel"])
@pytest.mark.parametrize("start", [_new, _import_knxproj, _import_ga_export])
def test_a_new_project_needs_another_folder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    start: Callable[[_App], None],
    button: int,
) -> None:
    app = _App(monkeypatch, tmp_path / "house.xknx", "Changes stay in the copy.")
    start(app)
    assert app.dialog() == "Folder Not Writable"
    assert str(tmp_path) in app.texts[0]
    assert app.buttons == ["Choose Folder…", "Cancel"]

    app.click(button)

    assert app.asked == (["house.xknx"] if button == 0 else [])
    assert app.ran == []
    assert app.dialog() == ""


@pytest.mark.parametrize(
    ("start", "ran"),
    [(_new, "new"), (_import_knxproj, "import")],
)
def test_a_new_project_on_a_network_drive_can_use_a_local_copy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    start: Callable[[_App], None],
    ran: str,
) -> None:
    app = _App(monkeypatch, tmp_path / "house.xknx", None)
    start(app)
    assert app.dialog() == S.NETWORK_CONSENT_TITLE
    assert app.ran == []
    app.click(0)
    assert app.ran == [ran]
    assert app.asked == []


@pytest.mark.parametrize("notice", ["Changes stay in the copy.", None])
def test_opening_tells_what_happens_to_the_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, notice: str | None
) -> None:
    path = tmp_path / "house.xknx"
    app = _App(monkeypatch, path, notice)
    app.app._open_xknx(str(path), lambda *_: None)
    if notice is None:
        assert app.dialog() == "Network Location"
        assert app.texts == [S.NETWORK_CONSENT_PROMPT.format(home=path)]
    else:
        assert app.dialog() == "Folder Not Writable"
        assert app.texts == [notice]
    assert app.buttons == ["Use a Local Copy", "Cancel"]
    assert app.ran == []

    app.click(0)

    assert app.ran == ["work", "open"]
    # The green message promises to write the project back.
    assert app.app._mirror_notice == (str(path) if notice is None else None)


def test_a_drive_gone_while_a_project_is_opened_offers_its_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _App(monkeypatch, tmp_path / "house.xknx", None)
    service = app.app._project_service
    closed: list[bool] = []

    def gone(*_args: Any, **_kwargs: Any) -> None:
        service.generation += 1  # pyright: ignore[reportAttributeAccessIssue]
        raise ProjectUnreachableError("The file cannot be reached.")

    monkeypatch.setattr(service, "open", gone)
    monkeypatch.setattr(
        service, "close", lambda *, write_back: closed.append(write_back), raising=False
    )
    offered: list[str] = []
    backups = SimpleNamespace(offer_restore=lambda path, _closed: offered.append(path))
    app.app._backups_plugin = cast(Any, backups)
    app.app._open_xknx(str(app.path), lambda *_: None, consented=True)
    assert offered == [str(app.path)]
    # Half opened, it does not stay open.
    assert closed == [False]
