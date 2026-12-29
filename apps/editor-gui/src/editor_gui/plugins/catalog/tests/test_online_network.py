"""The online catalog without a network, with bad answers and with a damaged cache: the editor uses
what it has and says so. The answers come from a server on 127.0.0.1."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.catalog.plugin import CatalogPlugin
from editor_gui.plugins.catalog.strings import S
from xknxeditor.app import master_data
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.base.api import API_VERSION, PluginAPI
from xknxeditor.app.plugins.catalog import online_catalog as oc
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests._catalog_window import OLD, WHITE, knxprod
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService

from ._bad_server import FAILURES, BadServer, bad_server, zipped
from ._catalog_window import WHITE_ITEM, CatalogWindow
from .local_rows_support import context as context

MASTER = (
    b'<KNX><Manufacturer KnxManufacturerId="8" Name="Gira"/>'
    b'<Manufacturer KnxManufacturerId="9" Name="Acme"/></KNX>'
)
LIST, INDEX, PRODUCT = (
    "/Download/Manufacturers",
    "/Download/Index/",
    "/Download/DownloadProduct",
)
NAMES, PRODUCTS = "online_catalog_manufacturers.json", "online_catalog_index.json"


def _index(mid: int, item: str) -> bytes:
    return json.dumps(
        {
            "ManufacturerId": mid,
            "Entries": [{"Id": item, "CatalogItemName": "White", "OrderNumber": "1"}],
            "Markets": [{"Id": "M-DE", "CatalogIds": [item]}],
        }
    ).encode()


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[BadServer]:
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setattr(master_data, "master_xml_bytes", lambda: MASTER)
    with bad_server() as server:
        monkeypatch.setattr(oc, "DEFAULT_BASE_URL", server.url)
        server.answers = {
            LIST: b"<ids><unsignedShort>8</unsignedShort><unsignedShort>9</unsignedShort></ids>",
            f"{INDEX}8": _index(8, WHITE_ITEM),
            f"{INDEX}9": _index(9, "CI-9"),
            PRODUCT: zipped({"products.knxprod": knxprod((WHITE, OLD))}),
        }
        yield server


def _client(server: BadServer, folder: Path) -> oc.OnlineCatalogClient:
    return oc.OnlineCatalogClient(folder, server.url, lambda: MASTER)


def _fail(
    server: BadServer,
    client: oc.OnlineCatalogClient,
    failure: str,
    monkeypatch: pytest.MonkeyPatch,
    where: str = "",
) -> None:
    if failure == "gone":
        # Port 1 of the own computer: nothing listens there.
        monkeypatch.setattr(client, "_base_url", "http://127.0.0.1:1")
    elif failure in ("too large", "endless"):
        monkeypatch.setattr(oc, "_RESPONSE_LIMIT", 2048)
    elif failure in ("silent", "stalled"):
        # The answer never comes. Longer where another one still has to arrive in time.
        monkeypatch.setattr(oc, "_TIMEOUT_SECONDS", 3 if where else 0.3)
    server.failure, server.where = failure, where


def _ids(client: oc.OnlineCatalogClient) -> dict[int, list[str]] | None:
    index = client.cached_index()
    return index and {mid: [i.id for i in items] for mid, items in index.items()}


BOTH = {8: [WHITE_ITEM], 9: ["CI-9"]}


@pytest.mark.parametrize("cached", [True, False])
@pytest.mark.parametrize("failure", FAILURES)
def test_a_failed_refresh_says_so_and_keeps_the_cache(
    server: BadServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
    cached: bool,
) -> None:
    client = _client(server, tmp_path)
    if cached:
        client.refresh_manufacturers()
        client.refresh_index()
    files = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    with monkeypatch.context() as broken:
        _fail(server, client, failure, broken)
        for refresh in (
            client.refresh_manufacturers,
            client.refresh_index,
            lambda: client.refresh_index(force=True),
            lambda: client.catalog_items(8),
        ):
            with pytest.raises(oc.OnlineCatalogError) as error:
                refresh()
            assert str(error.value)
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == files
    # The same client, and one started later without a network.
    for known in (client, oc.OnlineCatalogClient(tmp_path, "http://127.0.0.1:1")):
        names = known.cached_manufacturers()
        assert (names and [m.name for m in names]) == (
            ["Gira", "Acme"] if cached else None
        )
        assert _ids(known) == (BOTH if cached else None)

    server.failure = ""
    assert [m.name for m in client.refresh_manufacturers()] == ["Gira", "Acme"]
    assert client.refresh_index().products == 2


@pytest.mark.parametrize("failure", [f for f in FAILURES if f != "gone"])
def test_a_manufacturer_that_fails_keeps_what_is_known_of_it(
    server: BadServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    client = _client(server, tmp_path)
    client.refresh_index()
    server.answers[f"{INDEX}8"] = _index(8, "CI-NEW")
    with monkeypatch.context() as broken:
        _fail(server, client, failure, broken, f"{INDEX}9")
        assert client.refresh_index(force=True).failed == 1
    assert _ids(client) == {8: ["CI-NEW"], 9: ["CI-9"]}
    assert _ids(_client(server, tmp_path)) == {8: ["CI-NEW"], 9: ["CI-9"]}


@pytest.mark.parametrize("failure", [f for f in FAILURES if f != "web page"])
def test_a_part_of_an_answer_is_never_taken_for_it(
    server: BadServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    client = _client(server, tmp_path)
    _fail(server, client, failure, monkeypatch)
    # Not found out only because the part cannot be read.
    with pytest.raises(oc.OnlineCatalogError, match=re.escape(client._base_url)):
        client.download_index(8)


def test_a_manufacturer_that_failed_is_asked_again(
    server: BadServer, tmp_path: Path
) -> None:
    client = _client(server, tmp_path)
    server.failure, server.where = "500", f"{INDEX}9"
    assert client.refresh_index().failed == 1
    assert _ids(client) == {8: [WHITE_ITEM]}
    server.failure = ""
    server.asked.clear()
    assert client.refresh_index().failed == 0
    assert server.asked == [LIST, f"{INDEX}9"]
    assert _ids(client) == BOTH


def test_a_manufacturer_no_longer_listed_goes_when_all_are_fetched_again(
    server: BadServer, tmp_path: Path
) -> None:
    client = _client(server, tmp_path)
    client.refresh_index()
    server.answers[LIST] = b"<ids><unsignedShort>8</unsignedShort></ids>"
    client.refresh_index(None, lambda: True, force=True)
    assert _ids(client) == BOTH
    client.refresh_index(force=True)
    assert _ids(client) == _ids(_client(server, tmp_path)) == {8: [WHITE_ITEM]}


def test_an_index_nothing_was_added_to_keeps_its_date(
    server: BadServer, tmp_path: Path
) -> None:
    client = _client(server, tmp_path)
    client.refresh_index()
    path = tmp_path / PRODUCTS
    cache = json.loads(path.read_bytes())
    cache["fetched_at"] = "2020-01-01T00:00:00+00:00"
    path.write_text(json.dumps(cache), "utf-8")
    later = _client(server, tmp_path)
    server.failure, server.where = "500", INDEX
    assert later.refresh_index(force=True).fetched_at == cache["fetched_at"]
    assert later.index_status().fetched_at == cache["fetched_at"]


def test_canceling_keeps_what_was_fetched(
    server: BadServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Stops after the first manufacturer, with the second one not asked for yet.
    monkeypatch.setattr(oc, "_INDEX_PARALLEL", 1)
    client = _client(server, tmp_path)
    done: list[int] = []
    client.refresh_index(lambda n, _of: done.append(n), lambda: bool(done))
    assert _ids(_client(server, tmp_path)) == {8: [WHITE_ITEM]}
    client.refresh_index()
    assert server.asked.count(f"{INDEX}8") == 1
    assert _ids(client) == BOTH
    # Also while everything is fetched again.
    done.clear()
    client.refresh_index(lambda n, _of: done.append(n), lambda: bool(done), force=True)
    assert _ids(client) == BOTH


@pytest.mark.parametrize(
    "answer", [b'{"error": "maintenance"}', b"[]", b"null", b'"later"', b"7"]
)
def test_an_error_message_is_no_manufacturer_without_products(
    server: BadServer, tmp_path: Path, answer: bytes
) -> None:
    server.answers[f"{INDEX}9"] = answer
    client = _client(server, tmp_path)
    assert client.refresh_index().failed == 1
    assert _ids(client) == {8: [WHITE_ITEM]}
    with pytest.raises(oc.OnlineCatalogError):
        client.catalog_items(9)


def test_parts_of_an_index_of_another_kind_are_left_out(
    server: BadServer, tmp_path: Path
) -> None:
    raw = json.loads(_index(9, "CI-9"))
    raw["Sections"] = [{"Id": "S", "ChildSections": 1, "IndexFileEntrieIds": True}, 3]
    raw["Sections"][0]["Translations"] = 5
    server.answers[f"{INDEX}9"] = json.dumps(raw).encode()
    assert [i.id for i in _client(server, tmp_path).catalog_items(9)] == ["CI-9"]
    raw["Sections"], raw["Entries"] = 4, None
    server.answers[f"{INDEX}9"] = json.dumps(raw).encode()
    assert _client(server, tmp_path).catalog_items(9) == []


@pytest.mark.parametrize(
    "answer",
    [
        b"<ids><unsignedShort>eight</unsignedShort></ids>",
        b'<?xml version="1.0" encoding="klingon"?><ids/>',
        b"",
    ],
)
def test_a_damaged_manufacturer_list_is_refused(
    server: BadServer, tmp_path: Path, answer: bytes
) -> None:
    server.answers[LIST] = answer
    with pytest.raises(oc.OnlineCatalogError):
        _client(server, tmp_path).refresh_manufacturers()


def test_names_that_are_a_web_page_come_from_the_cache(
    server: BadServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _client(server, tmp_path).refresh_manufacturers()
    monkeypatch.setattr(oc, "MASTER_DATA_URL", f"{server.url}/master")
    server.failure, server.where = "web page", "/master"
    # The app's own master data is damaged too.
    later = oc.OnlineCatalogClient(tmp_path, server.url, lambda: b"<KNX><Manu")
    assert [m.name for m in later.refresh_manufacturers()] == ["Gira", "Acme"]
    assert "/master" in server.asked


# -- the cache ----------------------------------------------------------------


def _assert_replaced(server: BadServer, folder: Path) -> None:
    client = _client(server, folder)
    client.cached_manufacturers()
    client.cached_index()
    client.cached_markets()
    client.index_status()
    client.refresh_manufacturers()
    client.refresh_index(force=True)
    later = _client(server, folder)
    assert [m.name for m in later.cached_manufacturers() or []] == ["Gira", "Acme"]
    assert _ids(later) == BOTH


_JUNK = [
    *(b"", b"{", b"null", b"7", b"[1]", b"[[]]", b'["x"]', b'{"a": 1}', b"\xff\xfe"),
    *(b'[{"id": 1}]', b'[{"id": null, "name": "x"}]', b'[{"id": "x", "name": 1}]'),
]


@pytest.mark.parametrize("junk", _JUNK)
def test_a_damaged_cache_is_replaced(
    server: BadServer, tmp_path: Path, junk: bytes
) -> None:
    for name in (NAMES, PRODUCTS):
        (tmp_path / name).write_bytes(junk)
    client = _client(server, tmp_path)
    assert client.cached_manufacturers() is None
    assert client.cached_index() is None
    _assert_replaced(server, tmp_path)


@pytest.mark.parametrize(
    "part",
    [
        {"index": None},
        {"index": []},
        {"index": {"x": []}},
        {"index": {"8": 5}},
        {"index": {"8": ["x"]}},
        {"index": {"8": [{"id": "a", "mid": "x"}]}},
        {"index": {"8": [{"id": "a", "langs": 1}]}},
        {"index": {"8": [{"id": "a", "ntr": [1]}]}},
        {"markets": {"M": {"tr": [1]}}},
        {"format": 1},
    ],
)
def test_an_index_cache_with_a_wrong_part_is_replaced(
    server: BadServer, tmp_path: Path, part: dict[str, Any]
) -> None:
    path = tmp_path / PRODUCTS
    _client(server, tmp_path).refresh_index()
    path.write_text(json.dumps({**json.loads(path.read_bytes()), **part}), "utf-8")
    assert _client(server, tmp_path).cached_index() is None
    _assert_replaced(server, tmp_path)


def test_a_wrong_date_or_market_list_does_not_cost_the_index(
    server: BadServer, tmp_path: Path
) -> None:
    path = tmp_path / PRODUCTS
    _client(server, tmp_path).refresh_index()
    wrong = {**json.loads(path.read_bytes()), "fetched_at": 5, "markets": [1]}
    path.write_text(json.dumps(wrong), "utf-8")
    client = _client(server, tmp_path)
    assert _ids(client) == BOTH
    assert client.index_status().fetched_at is None
    assert client.cached_markets() is None


def test_a_half_written_cache_is_never_read(server: BadServer, tmp_path: Path) -> None:
    client = _client(server, tmp_path)
    client.refresh_manufacturers()
    client.refresh_index()
    whole = {name: (tmp_path / name).read_bytes() for name in (NAMES, PRODUCTS)}
    for tenth in range(10):
        for name, data in whole.items():
            (tmp_path / name).write_bytes(data[: len(data) * tenth // 10])
        later = _client(server, tmp_path)
        assert later.cached_manufacturers() is None
        assert later.cached_index() is None
    _assert_replaced(server, tmp_path)


def test_a_write_that_fails_midway_keeps_the_cache_before(
    server: BadServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(server, tmp_path)
    client.refresh_manufacturers()
    client.refresh_index()
    files = {path.name: path.read_bytes() for path in tmp_path.iterdir()}

    def disk_full(path: Path, data: bytes) -> int:
        with path.open("wb") as handle:
            handle.write(data[: len(data) // 2])
        raise OSError("disk full")

    server.answers[LIST] = b"<ids><unsignedShort>8</unsignedShort></ids>"
    server.answers[f"{INDEX}8"] = _index(8, "CI-NEW")
    monkeypatch.setattr(Path, "write_bytes", disk_full)
    # What was fetched is used all the same.
    assert [m.id for m in client.refresh_manufacturers()] == [8]
    client.refresh_index(force=True)
    assert (_ids(client) or {})[8] == ["CI-NEW"]
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == files


def test_a_name_that_is_no_text_can_be_cached(
    server: BadServer, tmp_path: Path
) -> None:
    server.answers[f"{INDEX}9"] = _index(9, "CI-\ud800")
    client = _client(server, tmp_path)
    assert client.refresh_index().products == 2
    assert _ids(_client(server, tmp_path)) == {8: [WHITE_ITEM], 9: ["CI-?"]}


# -- redirects ----------------------------------------------------------------


def test_a_redirect_carries_nothing_private(server: BadServer, tmp_path: Path) -> None:
    with bad_server() as other:
        other.answers = server.answers
        server.redirect = other.url
        assert _client(server, tmp_path).refresh_index().products == 2
        assert other.asked
        for headers in (*server.headers, *other.headers):
            assert set(headers) <= {
                *("host", "user-agent", "accept-encoding", "connection")
            }


# -- downloading a product ----------------------------------------------------


@pytest.fixture
def plugin(
    server: BadServer, tmp_path: Path
) -> Iterator[tuple[CatalogPlugin, CatalogService, LogService]]:
    log = LogService()
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    catalog.__dict__["_online_client"] = _client(server, tmp_path)
    project = ProjectService(catalog)
    project.set_logger(Logger(log, "project"))
    yield (
        CatalogPlugin(
            PluginAPI(API_VERSION, project, catalog, ConnectionService(), log)
        ),
        catalog,
        log,
    )
    project.close()


def _logged(log: LogService, *levels: str) -> list[str]:
    return [
        r.event
        for r in log.get_records()
        if r.level in levels and r.plugin == "catalog"
    ]


def _versions(catalog: CatalogService) -> list[tuple[str, str]]:
    return [
        (p.product_ref_id, p.hardware2program_ref_id) for p in catalog.get_products()
    ]


def _wrapped(data: bytes) -> bytes:
    return zipped({"products.knxprod": data})


def _damaged_inside() -> bytes:
    """The answer with the product file in it damaged, but not the archive around it."""
    data = bytearray(_wrapped(knxprod((WHITE, OLD))))
    data[len(data) // 2] ^= 0xFF
    return bytes(data)


_BAD_PRODUCTS: dict[str, Callable[[], bytes]] = {
    "empty": lambda: b"",
    "cut": lambda: _wrapped(knxprod((WHITE, OLD)))[: len(knxprod((WHITE, OLD))) // 2],
    "cut inside": lambda: _wrapped(knxprod((WHITE, OLD))[:-5000]),
    "damaged inside": _damaged_inside,
    "web page inside": lambda: _wrapped(b"<html></html>"),
}


@pytest.mark.parametrize("failure", [*FAILURES, *_BAD_PRODUCTS])
def test_a_download_that_fails_leaves_no_product(
    server: BadServer,
    plugin: tuple[CatalogPlugin, CatalogService, LogService],
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    window, catalog, log = plugin
    good = server.answers[PRODUCT]
    with monkeypatch.context() as broken:
        if failure in _BAD_PRODUCTS:
            server.answers[PRODUCT] = _BAD_PRODUCTS[failure]()
        else:
            _fail(server, catalog.__dict__["_online_client"], failure, broken)
        with pytest.raises(Exception) as error:
            window._download_online_item(WHITE_ITEM)
    assert str(error.value)
    if failure == "damaged inside":
        assert "the downloaded product file is damaged" in str(error.value)
    assert _logged(log, "error") == ["online product download failed"]
    assert _versions(catalog) == []

    server.failure, server.answers[PRODUCT] = "", good
    window._download_online_item(WHITE_ITEM)
    assert _versions(catalog) == [(WHITE, OLD)]


_KILLED = """
import os, sys
from pathlib import Path
from xknxeditor.catalog.core import upload
from xknxeditor.app.plugins.catalog.service import CatalogService

upload._ingest_catalog = lambda session, *_: (session.flush(), os._exit(7))
CatalogService(Path(sys.argv[1])).import_knxprod_data(Path(sys.argv[2]).read_bytes())
"""


def test_an_editor_that_ends_during_the_import_leaves_no_product(
    tmp_path: Path,
) -> None:
    file, path = tmp_path / "p.knxprod", tmp_path / "c.xknxcatalog"
    file.write_bytes(knxprod((WHITE, OLD)))
    ended = subprocess.run([sys.executable, "-c", _KILLED, str(path), str(file)])
    assert ended.returncode == 7
    catalog = CatalogService(path)
    assert _versions(catalog) == []
    catalog.import_knxprod_data(file.read_bytes())
    assert _versions(catalog) == [(WHITE, OLD)]


# -- what the plug-in logs and the window says --------------------------------


def test_what_was_fetched_and_what_failed_is_logged(
    server: BadServer, plugin: tuple[CatalogPlugin, CatalogService, LogService]
) -> None:
    window, _catalog, log = plugin

    def build() -> None:
        window._build_online_index(lambda _done, _of: None, lambda: False)

    server.failure = "500"
    for fetch in (
        window._refresh_online,
        lambda: window._fetch_online_items(8),
        build,
    ):
        with pytest.raises(oc.OnlineCatalogError):
            fetch()
    assert _logged(log, "error") == [
        "online catalog refresh failed",
        "online catalog index failed",
        "online product index build failed",
    ]
    server.where = f"{INDEX}9"
    build()
    assert _logged(log, "warning") == [
        "online product index incomplete: manufacturers not fetched"
    ]
    server.failure = ""
    window._refresh_online()
    assert [i.id for i in window._fetch_online_items(8)] == [WHITE_ITEM]
    build()
    assert len(_logged(log, "warning")) == 1 and len(_logged(log, "error")) == 3


def test_missing_applications_are_fetched_from_who_answers(
    server: BadServer,
    plugin: tuple[CatalogPlugin, CatalogService, LogService],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, catalog, log = plugin
    other = "M-0009_H-1_HP-1"
    project = window._api.project
    monkeypatch.setattr(project, "missing_program_refs", lambda: [other, "M-?", OLD])
    # Nobody answers: that is told, not taken for "there is none".
    server.failure = "cut off"
    with pytest.raises(oc.OnlineCatalogError):
        window._fetch_missing_apps()
    server.where = f"{INDEX}9"
    window._fetch_missing_apps()
    assert _versions(catalog) == [(WHITE, OLD)]
    server.failure = ""
    window._fetch_missing_apps()
    assert _logged(log, "warning") == ["no online product for application"]


def test_the_window_says_that_no_product_index_could_be_fetched(
    context: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = CatalogWindow(monkeypatch, tmp_path)
    good = window.online.get

    def without_index(url: str) -> bytes:
        if "/Index/" in url:
            raise oc.OnlineCatalogError("no route")
        return good(url)

    monkeypatch.setattr(oc, "_http_get", without_index)
    window.click(S.TAB_ONLINE)
    window.click(S.BTN_ONLINE_CATALOG)
    window.work()
    assert window.shows(S.ONLINE_FAILED)
    assert window.listed() == ["Acme  (M-0009)", "Gira  (M-0008)"]
    monkeypatch.setattr(oc, "_http_get", good)
    window.click(S.BTN_ONLINE_CATALOG)
    window.work()
    assert not window.shows(S.ONLINE_FAILED)
    window.project.close()
