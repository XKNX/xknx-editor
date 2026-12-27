from __future__ import annotations

import sqlite3
import threading
import urllib.request
from collections import deque
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui.main import KnxGuiApp
from editor_gui.tests.app_patch import patch_app_global
from xknxeditor.app import master_data, settings
from xknxeditor.app.plugins.catalog import service as catalog_service
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.tests._product_files import MASTER
from xknxeditor.prod.vd import archive

# pyright: reportPrivateUsage=false


class _Log:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def _add(self, event: str, **values: object) -> None:
        self.lines.append(f"{event} {values}")

    debug = info = warning = error = _add


class _App(KnxGuiApp):
    """The parts of the app an import uses."""

    def __init__(self, folder: Path) -> None:
        folder.mkdir()
        self.folder = folder
        self._catalog_service = CatalogService(folder / "catalog.db")
        self.refreshed = 0
        self._project_service = cast(
            Any, SimpleNamespace(refresh_catalog_resolution=self._refresh)
        )
        self.log = _Log()
        self._log = cast(Any, self.log)
        self._bg_thread = None
        self._import_thread = None
        self._bg_followups = deque()
        self._knxprod_result = self._knxprod_msg = None
        self._import_rows_result = self._import_rows = None
        self._product_widths = ((0, 0.0), [])
        self._vd_password_requested = False
        self._vd_password = ""
        self._vd_password_retry = None

    def _refresh(self, *, rebuild: bool) -> None:
        self.refreshed += 1

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            imgui.new_frame()
            self._poll_bg()
            self._render_vd_password_modal()
            self._render_knxprod_result_modal()
            imgui.end_frame()

    def finish(self) -> None:
        """Wait for the import and show its result."""
        while (thread := self._bg_thread) is not None:
            thread.join(30)
            assert not thread.is_alive()
            self.frames()

    def key(self, key: imgui.Key) -> None:
        for down in (True, False):
            imgui.get_io().add_key_event(key, down)
            self.frames(2)

    def enter_password(self, password: str) -> None:
        imgui.get_io().add_input_characters_utf8(password)
        self.frames(2)
        self.key(imgui.Key.enter)

    @property
    def asks_password(self) -> bool:
        return any(
            popup.window is not None and popup.window.name.endswith("###vd-password")  # pyright: ignore[reportUnnecessaryComparison]
            for popup in imgui.get_current_context().open_popup_stack
        )

    @property
    def listed(self) -> list[tuple[str, bool]]:
        """The products of the result window, and whether it calls them new."""
        rows = self._import_rows[1] if self._import_rows is not None else []
        return sorted((row.order, row.new) for row in rows)

    @property
    def summary(self) -> str | None:
        return self._import_rows[0] if self._import_rows is not None else None

    @property
    def in_catalog(self) -> list[str]:
        return sorted(
            {p.order_number or "" for p in self._catalog_service.get_products()}
        )

    def stored(self) -> tuple[list[str], list[str]]:
        """Everything the catalog keeps: its database and its product files."""
        with sqlite3.connect(self.folder / "catalog.db") as db:
            dump = list(db.iterdump())
        db.close()
        store = self.folder / "knxprod"
        return dump, sorted(p.name for p in store.glob("*"))


@pytest.fixture(autouse=True)
def surroundings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """No settings, master data or passwords of this computer."""
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setattr(settings, "config_dir", lambda: config)
    monkeypatch.setattr(master_data, "master_xml_bytes", lambda: MASTER)
    patch_app_global(monkeypatch, "master_xml_bytes", lambda: MASTER)
    monkeypatch.setattr(archive, "configured_passwords", lambda: ())
    monkeypatch.setattr(catalog_service, "_entered_vd_passwords", [])
    return config


@pytest.fixture
def app(tmp_path: Path) -> Iterator[_App]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    made = _App(tmp_path / "data")
    yield made
    made.finish()
    assert not list(tmp_path.rglob("*.tmp"))
    made._catalog_service._service.close()
    imgui.destroy_context(context)


_Answer = Callable[[BaseHTTPRequestHandler], None]


def _send(
    body: bytes, status: int = 200, length: int | None = None, **headers: str
) -> _Answer:
    """An answer with ``body``, which announces ``length`` bytes."""

    def answer(request: BaseHTTPRequestHandler) -> None:
        request.send_response(status)
        size = len(body) if length is None else length
        request.send_header("Content-Length", str(size))
        for name, value in headers.items():
            request.send_header(name, value)
        request.end_headers()
        request.wfile.write(body)

    return answer


class _Server:
    def __init__(self, url: str) -> None:
        self.url = url
        self.answers: dict[str, _Answer] = {}
        self.asked: list[str] = []


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Server]:
    """A server on this computer, which also answers for GitHub's API; no other is reached."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:
            made.asked.append(self.path)
            self.close_connection = True
            made.answers.get(self.path, _send(b"", 404))(self)

        def log_message(self, format: str, *args: object) -> None: ...

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    made = _Server(f"http://127.0.0.1:{http.server_port}")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def urlopen(request: urllib.request.Request, timeout: float) -> Any:
        url = request.full_url.replace("https://api.github.com", made.url)
        assert url.startswith(made.url)
        return opener.open(
            urllib.request.Request(url, headers=dict(request.header_items())),
            timeout=timeout,
        )

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    thread = threading.Thread(target=http.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    yield made
    http.shutdown()
    http.server_close()
    thread.join()


def _write(folder: Path, **files: bytes) -> list[str]:
    """Write ``files``, with ``__`` for the dot of their suffix."""
    folder.mkdir(parents=True, exist_ok=True)
    paths = [folder / name.replace("__", ".") for name in files]
    for path, content in zip(paths, files.values(), strict=True):
        path.write_bytes(content)
    return [str(p) for p in paths]

    # The fixture checks that no temporary file is left.
