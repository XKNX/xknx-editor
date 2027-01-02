"""The export dialogs of the main window over two projects, with the exports themselves replaced."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui
from sqlalchemy.orm import Session

from editor_gui import classic as main
from editor_gui import file_dialogs
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.tests.project_switch_dialogs_support import _App, _FileDialog
from xknxeditor.app import export_snapshot, settings
from xknxeditor.proj import EtsDetection, EtsInstall
from xknxeditor.proj.core.knxproj_export import ExportResult
from xknxeditor.proj.core.project_store import StoreFormat
from xknxeditor.proj.core.project_store_serialize import StoreStreams
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Project

# pyright: reportPrivateUsage=false


_INSTALL = EtsInstall("ETS", version="6.4.0", tested=True)
_ETS_FOUND = EtsDetection(True, _INSTALL, _INSTALL, True, True, ())


class _ExportApp(_App):
    """Project A is open. Its group address and that of B have the project's letter as name."""

    def __init__(self, folder: Path, clicks: Clicks) -> None:
        super().__init__(folder, clicks)
        for letter in "BA":
            self.switch(letter)
            self._project_service.create_group_address("1/0/1", f"GA {letter}")
        self._ga_export_options = {}
        self._ga_export_options_requested = False
        self._ga_export_empty_requested = False
        self._export_schema = "23"
        self._export_for_editor = False
        self._export_method = self._export_method_ets5 = "none"
        self._export_pending = None
        self._myknx_prompt_requested = False
        self._myknx_login_thread = None
        self._myknx_username = self._myknx_password = ""
        self._myknx_products = None
        self._myknx_login_error = self._myknx_oauth_user_code = ""
        self._myknx_2fa_prompt = self._myknx_open_oauth_config = False
        self._render_signing_key_modal = MagicMock()
        self._render_myknx_oauth_modal = MagicMock()
        self._dongle_steps_wrapped = (("", 0.0), "")
        self._probe_ets = MagicMock()
        self._ets_detection = None
        self._ets_is5 = False
        self._ets_accept_untested = False
        self._ets_add_to_store = False
        self._ets_replace_in_store = False
        self._signing_warning_acknowledged = False
        self._signing_warning_pending = None
        self._projectstore_format = StoreFormat.ETS6
        self._projectstore_confirm = None
        self._projectstore_keys_confirm = None
        self._projectstore_left_out_confirm = None
        self._pending_store = None
        # The projects written, by name.
        self.exported: list[str] = []
        # Opens B right after the next click on a dialog's button, before the click has an effect.
        self.switch_on_click = False
        # The same, but from another thread that has the project lock until B is open.
        self.switch_while_waiting = False

    def switch_in_background(self) -> None:
        """Another thread takes the project lock and opens B while the caller goes on."""
        locked = threading.Event()

        def work() -> None:
            with self._catalog_service.io_lock:
                locked.set()
                time.sleep(0.2)
                self.switch()

        threading.Thread(target=work, daemon=True).start()
        assert locked.wait(timeout=60)

    def replace_popup(self) -> None:
        """Another dialog opens and closes the one open now, as the command palette does."""
        imgui.new_frame()
        imgui.begin("Window")
        imgui.open_popup("Other")
        if imgui.begin_popup("Other"):
            imgui.close_current_popup()
            imgui.end_popup()
        imgui.end()
        imgui.end_frame()
        assert not _popup_open()

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            imgui.new_frame()
            imgui.begin("Window")
            self._poll_dialogs()
            self._render_overwrite_modal()
            self._render_ga_export_options_modal()
            self._render_projectstore_left_out_modal()
            self._render_projectstore_keys_modal()
            self._render_projectstore_confirm_modal()
            self._render_myknx_sign_modal()
            self._render_export_summary_modal()
            self._render_signing_warning_modal()
            imgui.end()
            imgui.end_frame()
            self.wait_for_export()

    def wrote(self, source: Path) -> None:
        engine = make_engine(url_for(source))
        with Session(engine) as session:
            self.exported.append(session.query(Project).one().name)
        engine.dispose()


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_ExportApp]:
    # Use the fake file picker directly unless the test installs a fake Linux portal.
    patch_app_global(monkeypatch, "sys", SimpleNamespace(platform="win32"))
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setattr(settings, "config_dir", lambda: config)
    patch_app_global(monkeypatch, "config_dir", lambda: config)
    patch_app_global(monkeypatch, "signing_key_is_placeholder", lambda: False)
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "ProgramData"))
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    made = _ExportApp(tmp_path, Clicks(monkeypatch, main))

    def export(source: Path, dest: Path, **_options: Any) -> ExportResult:
        made.wrote(source)
        dest.write_bytes(b"exported")
        return ExportResult(schema="23")

    def sign(_staged: Path, dest: str, **_options: Any) -> SimpleNamespace:
        Path(dest).write_bytes(b"signed")
        return SimpleNamespace(
            certificate_written=True,
            validation_ok=True,
            license_name="Owner",
            licensed_devices=1,
            notes=(),
        )

    def write_store(
        folder: Path, project: Project, *_args: Any, **_options: Any
    ) -> StoreStreams:
        made.exported.append(project.name)
        return StoreStreams(pid=folder.name, guid="", streams={})

    monkeypatch.setattr(export_snapshot, "export_knxproj", export)
    patch_app_global(monkeypatch, "ets_local_sign", sign)
    monkeypatch.setattr(export_snapshot, "write_project_store", write_store)
    buttons = main.dialog_buttons

    def dialog_buttons(*labels: str, **options: Any) -> int | None:
        clicked = buttons(*labels, **options)
        if clicked is not None and made.switch_on_click:
            made.switch_on_click = False
            made.switch()
        if clicked is not None and made.switch_while_waiting:
            made.switch_while_waiting = False
            made.switch_in_background()
        return clicked

    patch_app_global(monkeypatch, "dialog_buttons", dialog_buttons)
    yield made
    made._project_service.close()
    imgui.destroy_context(context)


@pytest.fixture
def dialog(monkeypatch: pytest.MonkeyPatch) -> _FileDialog:
    """Every file and folder dialog, one after the other."""
    made = _FileDialog()

    def show(*_args: Any, **_options: Any) -> _FileDialog:
        made.answer = None
        return made

    for name in ("save_file", "select_folder", "open_file"):
        monkeypatch.setattr(file_dialogs, name, show)
    return made


@pytest.fixture
def dialogs(monkeypatch: pytest.MonkeyPatch) -> list[_FileDialog]:
    """The file and folder dialogs in the order they opened; all stay open until answered."""
    opened: list[_FileDialog] = []

    def show(*_args: Any, **_options: Any) -> _FileDialog:
        opened.append(_FileDialog())
        return opened[-1]

    for name in ("save_file", "select_folder", "open_file"):
        monkeypatch.setattr(file_dialogs, name, show)
    return opened


def _popup_open() -> bool:
    return bool(imgui.get_current_context().open_popup_stack)


@pytest.fixture
def target(tmp_path: Path) -> Path:
    return tmp_path / "chosen.knxproj"


def _choose(app: _ExportApp, dialog: _FileDialog, target: Path) -> None:
    app._export_knxproj()
    app.frames()
    dialog.answer = str(target)
    app.frames()
