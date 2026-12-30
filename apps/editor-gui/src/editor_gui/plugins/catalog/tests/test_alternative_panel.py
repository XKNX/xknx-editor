"""Expanded registration and settings retain unique widget IDs at desktop and phone widths."""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any
from unittest.mock import ANY, MagicMock

import httpx
import pytest
from imgui_bundle import imgui

from editor_gui.plugins.catalog.plugin import CatalogPlugin
from editor_gui.plugins.catalog.strings import S
from editor_gui.plugins.catalog.ui import alternative as alternative_ui
from editor_gui.plugins.catalog.ui.alternative import (
    AlternativeCatalogPanel,
    error_text,
)
from editor_gui.strings import S as AppS
from editor_gui.widgets import tables
from xknxeditor.app.plugins.catalog import alternative as alt
from xknxeditor.app.plugins.catalog.alternative import (
    AlternativeCatalogClient,
    AlternativeSettings,
)
from xknxeditor.app.plugins.catalog.tests.alternative_support import index, large_index


@pytest.mark.parametrize("width", [360, 1600])
def test_expanded_forms_and_product_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, width: int
) -> None:
    monkeypatch.setattr("xknxeditor.app.settings.config_dir", lambda: tmp_path)
    client = AlternativeCatalogClient(
        tmp_path,
        settings=AlternativeSettings("https://catalog.example"),
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json=index())),
    )
    client.refresh()
    panel = AlternativeCatalogPanel(client, lambda _id: 1)
    panel._selected = client.search()[0][0]
    panel._registration_requested = True
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(width, 1500)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    original_button = imgui.button
    original_header = alternative_ui.collapsing_header
    ids: dict[int, str] = {}
    columns: list[str] = []
    widths: list[float] = []
    original_column = imgui.table_setup_column

    def record(label: str) -> None:
        widget_id = imgui.get_id(label)
        assert widget_id not in ids, (
            f"conflicting IDs: {label} and {ids.get(widget_id)}"
        )
        ids[widget_id] = label

    def button(label, *args, **kwargs):
        record(label)
        return original_button(label, *args, **kwargs)

    def header(label, *args, **kwargs):
        record(label)
        imgui.set_next_item_open(True, imgui.Cond_.always)
        return original_header(label, *args, **kwargs)

    def column(label, *args, **kwargs):
        columns.append(label)
        widths.append(args[1] if len(args) > 1 else 0)
        return original_column(label, *args, **kwargs)

    monkeypatch.setattr(imgui, "button", button)
    monkeypatch.setattr(alternative_ui, "collapsing_header", header)
    monkeypatch.setattr(imgui, "table_setup_column", column)
    try:
        for _ in range(3):
            ids.clear()
            columns.clear()
            widths.clear()
            imgui.new_frame()
            imgui.set_next_window_size(imgui.ImVec2(width, 1450), imgui.Cond_.always)
            imgui.set_next_window_pos(imgui.ImVec2(0, 0), imgui.Cond_.always)
            imgui.begin("Catalog")
            panel.render()
            assert AppS.SETTINGS_TITLE in ids.values()
            # The registration is in its dialog, opened by its button.
            assert S.ALTERNATIVE_REGISTER_OPEN in ids.values()
            assert list(ids.values()).count(S.ALTERNATIVE_REGISTER) == 1
            assert all(
                label in columns
                for label in (
                    S.ALTERNATIVE_FILE,
                    S.CATALOG_DETAIL_APPLICATION,
                    S.ALTERNATIVE_VERSION,
                    S.ALTERNATIVE_MASK,
                    S.ALTERNATIVE_SIZE,
                    S.ALTERNATIVE_UPDATED,
                )
            )
            assert columns[:4] == [
                S.CATALOG_DETAIL_MANUFACTURER,
                S.CATALOG_DETAIL_NAME,
                S.CATALOG_DETAIL_ORDER,
                S.ALTERNATIVE_VERSION,
            ]
            assert 0 < widths[0] <= 100
            assert columns[4] == S.ALTERNATIVE_FILE
            assert 0 < widths[3] < 80
            assert 0 < widths[1] <= 200
            imgui.end()
            imgui.end_frame()
    finally:
        imgui.destroy_context(context)
        panel.stop()


def test_download_imports_on_polling_thread_and_shutdown_discards_result(
    tmp_path: Path,
) -> None:
    calls: list[tuple[int, bytes]] = []
    c = AlternativeCatalogClient(
        tmp_path,
        settings=AlternativeSettings("https://catalog.example"),
        transport=httpx.MockTransport(lambda r: httpx.Response(200)),
    )
    panel = AlternativeCatalogPanel(
        c, lambda data: calls.append((threading.get_ident(), data)) or 1
    )
    panel._submit("download", lambda: b"verified knxprod")
    assert panel._future is not None
    panel._future.result(timeout=60)
    assert calls == []
    panel.poll()
    assert calls == [(threading.get_ident(), b"verified knxprod")]
    pending: Future[bytes] = Future()
    pending.set_result(b"must not import after shutdown")
    panel._future = pending
    panel.stop()
    panel.poll()
    assert len(calls) == 1


def test_a_downloaded_product_database_is_converted_on_the_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.app.plugins.catalog.tests.alternative_support import vd_entry

    workers: list[int] = []

    def convert(data: bytes, **_: object) -> bytes:
        workers.append(threading.get_ident())
        return b"converted " + data

    monkeypatch.setattr(CatalogService, "knxprod_bytes", staticmethod(convert))
    c = AlternativeCatalogClient(
        tmp_path,
        settings=AlternativeSettings("https://catalog.example"),
        transport=httpx.MockTransport(lambda r: httpx.Response(200)),
    )
    monkeypatch.setattr(c, "download", lambda _id: b"database")
    imported: list[bytes] = []
    panel = AlternativeCatalogPanel(c, lambda data: imported.append(data) or 1)
    entry = alt.parse_index({"count": 1, "entries": [vd_entry()]})[0]
    panel._submit("download", lambda: panel._download(entry))
    assert panel._future is not None
    panel._future.result(timeout=60)
    panel.poll()
    assert imported == [b"converted database"]
    assert workers and workers[0] != threading.get_ident()
    c.close()


def test_what_a_product_database_lacks_is_told(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.prod.vd import LeftOut

    lost = [LeftOut("program", "Dimmer v1", "Broken")]

    def convert(data: bytes, **options: Any) -> bytes:
        for part in lost:
            options["left_out"](part)
        return data

    monkeypatch.setattr(CatalogService, "knxprod_bytes", staticmethod(convert))
    c = AlternativeCatalogClient(
        tmp_path,
        settings=AlternativeSettings("https://catalog.example"),
        transport=httpx.MockTransport(lambda r: httpx.Response(200)),
    )
    panel = AlternativeCatalogPanel(c, lambda _data: 1)

    def message() -> str:
        panel._submit("download", lambda: panel._convert(b"db"))
        assert panel._future is not None
        panel._future.result(timeout=60)
        panel.poll()
        return panel._message

    imported, _, named = message().partition("\n\n")
    assert "Dimmer v1: Broken" in named
    # The next file lacks nothing.
    lost.clear()
    assert message() == imported
    c.close()


def test_a_product_database_password_is_asked_for_and_the_download_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.app.plugins.catalog.tests.alternative_support import vd_entry
    from xknxeditor.prod.errors import PasswordRequired

    known: list[bool] = [False]

    def convert(data: bytes, **_: object) -> bytes:
        if not known[0]:
            raise PasswordRequired("A password is required")
        return b"converted " + data

    monkeypatch.setattr(CatalogService, "knxprod_bytes", staticmethod(convert))
    c = AlternativeCatalogClient(
        tmp_path,
        settings=AlternativeSettings("https://catalog.example"),
        transport=httpx.MockTransport(lambda r: httpx.Response(200)),
    )
    downloads: list[str] = []
    monkeypatch.setattr(c, "download", lambda key: downloads.append(key) or b"db")
    asked: list[Callable[[], None]] = []
    imported: list[bytes] = []
    panel = AlternativeCatalogPanel(
        c, lambda data: imported.append(data) or 1, request_password=asked.append
    )
    entry = alt.parse_index({"count": 1, "entries": [vd_entry()]})[0]

    def finish() -> None:
        assert panel._future is not None
        panel._future.exception(timeout=60)
        panel.poll()

    panel._submit("download", lambda: panel._download(entry))
    finish()
    assert imported == [] and len(asked) == 1 and panel._message == ""
    # A wrong password: asked again, still without downloading again.
    asked.pop()()
    finish()
    assert len(asked) == 1
    known[0] = True
    asked.pop()()
    finish()
    assert imported == [b"converted db"] and downloads == ["old"]
    c.close()


def test_without_a_password_dialog_the_refusal_is_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.app.plugins.catalog.tests.alternative_support import vd_entry
    from xknxeditor.prod.errors import PasswordRequired

    def convert(data: bytes, **_: object) -> bytes:
        raise PasswordRequired("A password is required")

    monkeypatch.setattr(CatalogService, "knxprod_bytes", staticmethod(convert))
    c = AlternativeCatalogClient(
        tmp_path,
        settings=AlternativeSettings("https://catalog.example"),
        transport=httpx.MockTransport(lambda r: httpx.Response(200)),
    )
    monkeypatch.setattr(c, "download", lambda _key: b"db")
    panel = AlternativeCatalogPanel(c, lambda _data: 1)
    entry = alt.parse_index({"count": 1, "entries": [vd_entry()]})[0]
    panel._submit("download", lambda: panel._download(entry))
    assert panel._future is not None
    panel._future.exception(timeout=60)
    panel.poll()
    assert "password" in panel._message
    c.close()


def test_shutdown_does_not_wait_for_stalled_network(tmp_path: Path) -> None:
    entered = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    def serve(_r):
        entered.set()
        assert release.wait(60)
        finished.set()
        return httpx.Response(200, json=index())

    c = AlternativeCatalogClient(
        tmp_path,
        settings=AlternativeSettings("https://catalog.example"),
        transport=httpx.MockTransport(serve),
    )
    panel = AlternativeCatalogPanel(
        c, lambda _data: pytest.fail("imported at shutdown")
    )
    panel._submit("refresh", c.refresh)
    assert entered.wait(60)
    stopped = threading.Event()
    thread = threading.Thread(target=lambda: (panel.stop(), stopped.set()))
    thread.start()
    try:
        assert stopped.wait(0.5)
    finally:
        release.set()
        thread.join(60)
        assert finished.wait(60)


@pytest.mark.parametrize("width", [360, 1600])
def test_all_results_scroll_select_and_filter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, width: int
) -> None:
    monkeypatch.setattr("xknxeditor.app.settings.config_dir", lambda: tmp_path)
    client = AlternativeCatalogClient(
        tmp_path,
        settings=AlternativeSettings("https://catalog.example"),
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json=large_index())
        ),
    )
    client.refresh()
    panel = AlternativeCatalogPanel(client, lambda _data: 1)
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(width, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    rendered: list[str] = []
    positions: dict[str, tuple[float, float]] = {}
    texts: list[str] = []
    scroll: list[float] = []
    move_to_bottom = False
    original_selectable = imgui.selectable
    original_text = imgui.text_unformatted
    original_headers = tables.headers_row

    def selectable(label, *args, **kwargs):
        rendered.append(label)
        result = original_selectable(label, *args, **kwargs)
        lo, hi = imgui.get_item_rect_min(), imgui.get_item_rect_max()
        positions[label] = (150, (lo.y + hi.y) / 2)
        return result

    def text(value, *args, **kwargs):
        texts.append(value)
        return original_text(value, *args, **kwargs)

    def headers(*args, **kwargs):
        original_headers(*args, **kwargs)
        scroll[:] = [imgui.get_scroll_y(), imgui.get_scroll_max_y()]
        if move_to_bottom:
            imgui.set_scroll_y(scroll[1])

    original_disabled = imgui.text_disabled

    def disabled(value, *args, **kwargs):
        texts.append(value)
        return original_disabled(value, *args, **kwargs)

    monkeypatch.setattr(imgui, "selectable", selectable)
    monkeypatch.setattr(imgui, "text_unformatted", text)
    monkeypatch.setattr(imgui, "text_disabled", disabled)
    # The table's header row, drawn after the rows' scroll position is known.
    monkeypatch.setattr(tables, "headers_row", headers)

    def frame() -> None:
        rendered.clear()
        texts.clear()
        positions.clear()
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(width, 700), imgui.Cond_.always)
        imgui.set_next_window_pos(imgui.ImVec2(0, 0), imgui.Cond_.always)
        imgui.begin("Catalog")
        panel.render()
        imgui.end()
        imgui.end_frame()
        assert len(rendered) < 60
        assert not any("\n" in text for text in rendered + texts)

    try:
        for _ in range(3):
            frame()
        assert len(panel._entries) == 1205
        # No search: the status line gives the number of products, no count of matches.
        assert S.ONLINE_MATCH_COUNT(1205).format(count=1205) not in texts
        assert "Product 0" in rendered and "Product 1204" not in rendered
        move_to_bottom = True
        frame()
        move_to_bottom = False
        for _ in range(3):
            frame()
        assert scroll[0] > 10000
        assert "Product 1204" in rendered
        io.add_mouse_pos_event(*positions["Product 1204"])
        io.add_mouse_button_event(0, True)
        frame()
        io.add_mouse_button_event(0, False)
        frame()
        assert panel._selected is not None
        assert panel._selected.id == "product-1204"
        panel._query = "missing"
        for _ in range(3):
            frame()
        assert panel._entries == [] and rendered == []
        assert S.ONLINE_MATCH_COUNT(0).format(count=0) in texts
        panel._query = ""
        for _ in range(3):
            frame()
        assert "Product 0" in rendered and scroll[0] == 0
    finally:
        imgui.destroy_context(context)
        panel.stop()


def test_settings_closed_and_the_catalog_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("xknxeditor.app.settings.config_dir", lambda: tmp_path)
    client = AlternativeCatalogClient(
        tmp_path,
        settings=AlternativeSettings("https://catalog.example"),
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json=index())),
    )
    panel = AlternativeCatalogPanel(client, lambda _id: 1)
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 900)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    opened: list[bool] = []
    greyed: list[str] = []
    original_header = alternative_ui.collapsing_header
    original_disabled = imgui.text_disabled

    def header(label, *args, **kwargs):
        shown = original_header(label, *args, **kwargs)
        opened.append(shown)
        return shown

    def disabled(value, *args, **kwargs):
        greyed.append(value)
        return original_disabled(value, *args, **kwargs)

    monkeypatch.setattr(alternative_ui, "collapsing_header", header)
    monkeypatch.setattr(imgui, "text_disabled", disabled)

    def frame() -> None:
        opened.clear()
        greyed.clear()
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(1200, 900), imgui.Cond_.always)
        imgui.set_next_window_pos(imgui.ImVec2(0, 0), imgui.Cond_.always)
        imgui.begin("Catalog")
        panel.render()
        imgui.end()
        imgui.end_frame()

    try:
        frame()
        # Closed, also before signing in.
        assert opened == [False]
        client.refresh()
        panel._query = "MDT"
        frame()
        frame()
        # While searching, the count of matches, greyed, as in the Online tab.
        assert (
            S.ONLINE_MATCH_COUNT(len(client.search("MDT")[0])).format(
                count=len(client.search("MDT")[0])
            )
            in greyed
        )
    finally:
        imgui.destroy_context(context)
        panel.stop()


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (
            alt.AlternativeCatalogError(
                "Ungültiger Login.", status=401, code="INVALID_CREDENTIALS"
            ),
            "ALTERNATIVE_ERROR_LOGIN",
        ),
        (
            alt.AlternativeCatalogError("limit", code="DOWNLOAD_DAILY_LIMIT"),
            "ALTERNATIVE_ERROR_DAILY_LIMIT",
        ),
        (
            alt.AlternativeCatalogError("Zu viele Anfragen", status=429),
            "ALTERNATIVE_ERROR_BUSY",
        ),
        (
            alt.AlternativeInputError("bad name", "USERNAME"),
            "ALTERNATIVE_ERROR_USERNAME",
        ),
        (alt.AlternativeInputError("weak", "PASSWORD"), "ALTERNATIVE_ERROR_PASSWORD"),
        (
            alt.AlternativeInputError("code", "VERIFICATION_CODE"),
            "ALTERNATIVE_ERROR_CODE",
        ),
        (
            alt.AlternativeInputError("no account", "NO_ACCOUNT"),
            "ALTERNATIVE_ERROR_NO_ACCOUNT",
        ),
    ],
)
def test_known_errors_are_said_in_the_ui_language(error: Exception, text: str) -> None:
    """The server words its errors in its own language; the known ones get a text of ours."""
    assert error_text(error) == getattr(S, text)


def test_unknown_errors_are_shown_as_they_are() -> None:
    assert (
        error_text(alt.AlternativeCatalogError("Etwas anderes", status=500))
        == "Etwas anderes"
    )


@pytest.mark.parametrize("status", ["unverified", "pending"])
def test_registration_shows_only_its_own_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    """A registration step's server message (in the server's language) is not shown beside the
    text the dialog has for that state."""
    monkeypatch.setattr("xknxeditor.app.settings.config_dir", lambda: tmp_path)
    client = AlternativeCatalogClient(
        tmp_path,
        settings=AlternativeSettings("https://catalog.example"),
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json=index())),
    )
    panel = AlternativeCatalogPanel(client, lambda _id: 1)
    done: Future[Any] = Future()
    done.set_result({"status": status, "message": "E-Mail bestätigt."})
    panel._future, panel._action = done, "registration"
    panel.poll()
    assert panel._registration == status
    assert panel._message == ""
    client.close()


@pytest.mark.parametrize(
    ("count", "message"),
    [
        (2, "Imported 2 product versions. Find them in the Local tab."),
        (0, "Nothing new imported (already in the catalog)"),
    ],
)
def test_download_says_what_is_new(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int, message: str
) -> None:
    """A downloaded product already in the catalog isn't reported as imported."""
    monkeypatch.setattr("xknxeditor.app.settings.config_dir", lambda: tmp_path)
    client = AlternativeCatalogClient(
        tmp_path,
        settings=AlternativeSettings("https://catalog.example"),
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json=index())),
    )
    panel = AlternativeCatalogPanel(client, lambda _data: count)
    done: Future[Any] = Future()
    done.set_result(b"knxprod")
    panel._future, panel._action = done, "download"
    panel.poll()
    assert panel._message == message
    client.close()


def test_the_status_says_while_the_index_is_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("xknxeditor.app.settings.config_dir", lambda: tmp_path)
    seen: list[bool] = []
    client: AlternativeCatalogClient | None = None

    def respond(_request: httpx.Request) -> httpx.Response:
        assert client is not None
        seen.append(client.status()["loading"])
        return httpx.Response(200, json=index())

    client = AlternativeCatalogClient(
        tmp_path,
        settings=AlternativeSettings("https://catalog.example"),
        transport=httpx.MockTransport(respond),
    )
    assert client.status()["loading"] is False
    client.refresh()
    # While the refresh ran (the tab shows it loading), not afterwards.
    assert seen == [True]
    assert client.status()["loading"] is False


def test_the_tab_starts_loading_when_it_is_first_shown(tmp_path: Path) -> None:
    client = AlternativeCatalogClient(
        tmp_path,
        settings=AlternativeSettings("https://catalog.example"),
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json=index())),
    )
    panel = AlternativeCatalogPanel(client, lambda _id: 1)
    started: list[bool] = []
    panel.start = lambda: started.append(True)  # type: ignore[method-assign]
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 900)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    try:
        imgui.new_frame()
        imgui.begin("Catalog")
        panel.render()
        imgui.end()
        imgui.end_frame()
    finally:
        imgui.destroy_context(context)
        client.close()
    assert started == [True]


def test_download_imported_with_catalog_hidden() -> None:
    api = MagicMock()
    plugin = CatalogPlugin(api)
    panel = plugin._alternative
    panel._action = "download"
    panel._future = Future()
    panel._future.set_result(b"product")

    plugin.poll()

    api.catalog.import_alternative_product.assert_called_once_with(
        b"product", differing=ANY
    )
    api.project.refresh_catalog_resolution.assert_called_once_with()
