"""Fetch Online Catalog fetches a finished index anew, goes on with an unfinished one, loses
nothing on the way, and never makes the window wait. The answers come from a server on 127.0.0.1
or from the window's stand-in."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from editor_gui.plugins.catalog.strings import S
from editor_gui.plugins.catalog.ui import panel as panel_module
from xknxeditor.app import master_data
from xknxeditor.app.plugins.catalog import online_catalog as oc

from ._bad_server import BadServer, bad_server
from ._catalog_window import CatalogWindow
from .local_rows_support import context as context

LIST, INDEX = "/Download/Manufacturers", "/Download/Index/"
FILE = "online_catalog_index.json"
OLD_DATE = "2026-01-01T00:00:00+00:00"
MASTER = b'<KNX><Manufacturer KnxManufacturerId="7" Name="Acme"/></KNX>'


def _index(mid: int, *items: str) -> bytes:
    return json.dumps(
        {
            "ManufacturerId": mid,
            "Entries": [
                {"Id": i, "CatalogItemName": i, "OrderNumber": i} for i in items
            ],
            "Markets": [{"Id": "M-DE", "CatalogIds": list(items)}],
        }
    ).encode()


def _list(*mids: int) -> bytes:
    return b"<ids>%s</ids>" % b"".join(
        b"<unsignedShort>%d</unsignedShort>" % mid for mid in mids
    )


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[BadServer]:
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setattr(master_data, "master_xml_bytes", lambda: MASTER)
    # One after the other: these tests stop in between and look at what was asked for in which
    # order. test_index_parallel.py tests several at the same time.
    monkeypatch.setattr(oc, "_INDEX_PARALLEL", 1)
    with bad_server() as server:
        server.answers[LIST] = _list(7, 8, 9)
        for mid in (7, 8, 9):
            server.answers[f"{INDEX}{mid}"] = _index(mid, f"OLD-{mid}")
        yield server


def _client(server: BadServer, folder: Path) -> oc.OnlineCatalogClient:
    return oc.OnlineCatalogClient(folder, server.url, lambda: MASTER)


def _aged(server: BadServer, folder: Path, *, plain: bool) -> oc.OnlineCatalogClient:
    """A client with a finished index of 1 January; ``plain`` as 0.19.0 wrote it."""
    _client(server, folder).refresh_index()
    path = folder / FILE
    cache = json.loads(path.read_bytes())
    cache["fetched_at"] = OLD_DATE
    if plain:
        del cache["progress"]
    else:
        cache["progress"]["dates"] = dict.fromkeys(cache["progress"]["dates"], OLD_DATE)
    path.write_text(json.dumps(cache), "utf-8")
    server.asked.clear()
    return _client(server, folder)


def _ids(client: oc.OnlineCatalogClient) -> dict[int, list[str]]:
    return {
        m: [i.id for i in items] for m, items in (client.cached_index() or {}).items()
    }


def _asked(server: BadServer) -> list[int]:
    return [int(p.removeprefix(INDEX)) for p in server.asked if p.startswith(INDEX)]


def _stop_after(count: int) -> tuple[Callable[[int, int], None], Callable[[], bool]]:
    done: list[int] = []
    return lambda n, _of: done.append(n), lambda: len(done) >= count


@pytest.mark.parametrize("plain", [True, False])
def test_a_finished_index_is_fetched_anew(
    server: BadServer, tmp_path: Path, plain: bool
) -> None:
    client = _aged(server, tmp_path, plain=plain)
    server.answers[LIST] = _list(7, 8)  # 9 is gone
    server.answers[f"{INDEX}8"] = _index(8, "NEW-8")  # and so is OLD-8
    status = client.refresh_index(renew=True)
    assert _asked(server) == [7, 8]
    assert status.remaining == status.failed == 0
    for known in (client, _client(server, tmp_path)):
        assert _ids(known) == {7: ["OLD-7"], 8: ["NEW-8"]}
        assert oc.search_index(known.cached_index() or {}, "NEW-8")[1] == 1
        assert (known.index_status().fetched_at or "") > OLD_DATE
    client.refresh_index(renew=True)
    assert _asked(server) == [7, 8, 7, 8]


def test_a_new_manufacturer_does_not_keep_the_others_old(
    server: BadServer, tmp_path: Path
) -> None:
    client = _aged(server, tmp_path, plain=False)
    server.answers[LIST] = _list(7, 8, 9, 10)
    server.answers[f"{INDEX}10"] = _index(10, "NEW-10")
    client.refresh_index(renew=True)
    assert _asked(server) == [7, 8, 9, 10]


@pytest.mark.parametrize("market", [True, False])
def test_an_unfinished_index_is_continued(
    server: BadServer, tmp_path: Path, market: bool
) -> None:
    if not market:  # a manufacturer that lists no markets is not missing for that
        entry = json.loads(server.answers[f"{INDEX}7"])
        del entry["Markets"]
        server.answers[f"{INDEX}7"] = json.dumps(entry).encode()
    _client(server, tmp_path).refresh_index(*_stop_after(1), renew=True)
    later = _client(server, tmp_path)
    assert (list(_ids(later)), later.index_status().remaining) == ([7], 2)
    later.refresh_index(renew=True)
    assert _asked(server) == [7, 8, 9]
    assert later.index_status().remaining == 0


def test_a_canceled_fetch_keeps_all_and_goes_on_later(
    server: BadServer, tmp_path: Path
) -> None:
    client = _aged(server, tmp_path, plain=False)
    for mid in (7, 8, 9):
        server.answers[f"{INDEX}{mid}"] = _index(mid, f"NEW-{mid}")
    status = client.refresh_index(*_stop_after(1), renew=True)
    assert status.remaining == 2
    later = _client(server, tmp_path)
    for known in (client, later):
        assert _ids(known) == {7: ["NEW-7"], 8: ["OLD-8"], 9: ["OLD-9"]}
        assert known.index_status().fetched_at == OLD_DATE
    later.refresh_index(renew=True)
    assert _asked(server) == [7, 8, 9]
    assert _ids(later) == {mid: [f"NEW-{mid}"] for mid in (7, 8, 9)}
    assert (later.index_status().fetched_at or "") > OLD_DATE


def test_one_that_fails_keeps_the_date_and_does_not_block_the_others(
    server: BadServer, tmp_path: Path
) -> None:
    client = _aged(server, tmp_path, plain=False)
    server.failure, server.where = "500", f"{INDEX}9"
    status = client.refresh_index(renew=True)
    assert (status.failed, status.remaining, status.fetched_at) == (1, 1, OLD_DATE)
    assert client.refresh_index(renew=True).remaining == 0
    client.refresh_index(renew=True)
    assert _asked(server) == [7, 8, 9, 9, 7, 8, 9]
    assert _ids(client)[9] == ["OLD-9"]
    assert client.index_status().fetched_at == OLD_DATE


def test_the_date_stays_when_nothing_is_fetched(
    server: BadServer, tmp_path: Path
) -> None:
    client = _aged(server, tmp_path, plain=False)
    client.refresh_index()  # nothing is missing
    assert _asked(server) == []
    server.failure, server.where = "500", INDEX
    client.refresh_index(renew=True)
    assert client.refresh_index(None, lambda: True, renew=True).fetched_at == OLD_DATE
    server.answers[LIST] = _list(7, 8)
    assert client.refresh_index(renew=True).fetched_at == OLD_DATE
    assert _client(server, tmp_path).index_status().fetched_at == OLD_DATE


@pytest.mark.parametrize(
    "progress",
    [
        None,
        5,
        {"dates": [1], "pending": "x"},
        {"dates": {"x": "y", "7": 1}, "failed": [[]]},
    ],
)
def test_damaged_progress_does_not_cost_the_index(
    server: BadServer, tmp_path: Path, progress: object
) -> None:
    _aged(server, tmp_path, plain=True)
    path = tmp_path / FILE
    path.write_text(
        json.dumps({**json.loads(path.read_bytes()), "progress": progress}), "utf-8"
    )
    client = _client(server, tmp_path)
    assert len(_ids(client)) == 3
    client.refresh_index(renew=True)
    assert _asked(server) == [7, 8, 9]


# -- while the server has not answered yet -------------------------------------


class _Gate:
    """Holds back the answers of the addresses that contain ``where`` until opened."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, where: str) -> None:
        self.waiting, self._open = threading.Event(), threading.Event()
        real = oc._http_get

        def get(url: str) -> bytes:
            if where in url:
                self.waiting.set()
                assert self._open.wait(30)
            return real(url)

        monkeypatch.setattr(oc, "_http_get", get)

    def open(self) -> None:
        self._open.set()


def _start(work: Callable[[], object]) -> threading.Thread:
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread


def _in_time(work: Callable[[], object]) -> object:
    """The result of ``work``, which must not wait for the server."""
    results: list[object] = []
    thread = _start(lambda: results.append(work()))
    thread.join(10)
    assert results, "waited for the server"
    return results[0]


def test_the_old_list_is_there_while_the_new_one_is_fetched(
    server: BadServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(server, tmp_path)
    old = client.refresh_manufacturers()
    server.answers[LIST] = _list(7)
    gate = _Gate(monkeypatch, LIST)
    fetch = _start(client.refresh_manufacturers)
    assert gate.waiting.wait(10)
    assert _in_time(client.cached_manufacturers) == old
    gate.open()
    fetch.join(10)
    assert client.cached_manufacturers() == [oc.OnlineManufacturer(7, "Acme")]


def test_the_old_index_is_searched_until_the_new_one_is_complete(
    server: BadServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(oc, "_INDEX_SAVE_EVERY", 1)
    client = _aged(server, tmp_path, plain=False)
    server.answers[f"{INDEX}7"] = _index(7, "NEW-7")
    gate = _Gate(monkeypatch, f"{INDEX}8")
    fetch = _start(lambda: client.refresh_index(renew=True))
    assert gate.waiting.wait(10)
    assert _in_time(lambda: _ids(client)[7]) == ["OLD-7"]
    assert _in_time(client.index_status) == oc.OnlineIndexStatus(3, 3, OLD_DATE)
    assert client.index_build_progress() == (1, 3)
    gate.open()
    fetch.join(10)
    assert client.index_build_progress() is None
    assert _ids(client)[7] == ["NEW-7"]


def test_two_fetches_at_once_are_one(
    server: BadServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _aged(server, tmp_path, plain=False)
    gate = _Gate(monkeypatch, f"{INDEX}8")
    first = _start(lambda: client.refresh_index(renew=True))
    assert gate.waiting.wait(10)
    # One that is canceled while it waits leaves the other alone.
    assert client.refresh_index(None, lambda: True, renew=True).fetched_at == OLD_DATE
    told: list[tuple[int, int]] = []
    results: list[oc.OnlineIndexStatus] = []
    second = _start(
        lambda: results.append(
            client.refresh_index(lambda n, of: told.append((n, of)), renew=True)
        )
    )
    end = time.monotonic() + 10
    while not told and time.monotonic() < end:
        time.sleep(0.01)
    assert told[0] == (1, 3)
    gate.open()
    first.join(10)
    second.join(10)
    assert _asked(server) == [7, 8, 9]
    assert results == [client.index_status()]


# -- the window ----------------------------------------------------------------


def test_the_button_finds_a_new_product(
    context: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = CatalogWindow(monkeypatch, tmp_path)
    good = oc._http_get
    window.click(S.TAB_ONLINE)
    window.click(S.BTN_ONLINE_CATALOG)
    window.work()
    window.click("Acme  (M-0009)")
    window.work()
    assert not any("Dimmer" in row for row in window.listed())

    def with_dimmer(url: str) -> bytes:
        data = json.loads(good(url)) if url.endswith("/Index/9") else None
        if data is None:
            return good(url)
        new = {"Id": "M-0009_H-2_HP-2_CI-2-1", "CatalogItemName": "Dimmer"}
        data["Entries"].append({**new, "OrderNumber": "D2"})
        return json.dumps(data).encode()

    monkeypatch.setattr(oc, "_http_get", with_dimmer)
    window.click(S.BTN_ONLINE_CATALOG)
    window.work()
    window.work()
    # Also below the manufacturer opened before.
    assert any("Dimmer" in row for row in window.listed())
    window.search("##online_search", "dimmer")
    assert any("Dimmer" in row for row in window.listed())
    window.project.close()


def test_the_window_draws_and_tells_while_it_fetches(
    context: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One after the other, so that each step can be seen.
    monkeypatch.setattr(oc, "_INDEX_PARALLEL", 1)
    window = CatalogWindow(monkeypatch, tmp_path)
    window.click(S.TAB_ONLINE)
    window.click(S.BTN_ONLINE_CATALOG)
    window.work()
    fetched = window.catalog.online_index()
    spinning: list[str] = []
    loading = panel_module.loading

    def seen(str_id: str, text: str) -> None:
        spinning.append(text)
        loading(str_id, text)

    monkeypatch.setattr(panel_module, "loading", seen)
    names, first, second = (
        _Gate(monkeypatch, where) for where in (LIST, "/Index/8", "/Index/9")
    )
    window.click(S.BTN_ONLINE_CATALOG)
    worker = _start(window.work_now)

    def draws(gate: _Gate, text: str) -> None:
        assert gate.waiting.wait(10)
        spinning.clear()
        # The worker waits for the server: a frame that waited for it would never end.
        window.frame()
        assert spinning == [text]
        assert "Acme  (M-0009)" in window.rows
        assert window.catalog.online_index() is fetched
        gate.open()

    draws(names, S.ONLINE_LOADING)
    draws(first, S.ONLINE_INDEX_BUILDING.format(done=0, total="?"))
    draws(second, S.ONLINE_INDEX_BUILDING.format(done=1, total=2))
    worker.join(10)
    spinning.clear()
    window.frame()
    assert not spinning
    assert window.catalog.online_index() is not fetched
    window.project.close()
