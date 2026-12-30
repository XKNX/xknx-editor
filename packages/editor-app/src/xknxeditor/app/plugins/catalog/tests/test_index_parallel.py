"""The product index is fetched for several manufacturers at the same time, with the same result
as one after the other."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from pathlib import Path

import pytest

from xknxeditor.app.plugins.catalog import online_catalog as oc

MANUFACTURERS = list(range(1, 21))


def _index(mid: int) -> bytes:
    item = {"Id": f"CI-{mid}", "CatalogItemName": f"P{mid}", "OrderNumber": str(mid)}
    return json.dumps({"ManufacturerId": mid, "Entries": [item]}).encode()


def _client(
    folder: Path, monkeypatch: pytest.MonkeyPatch, download: Callable[[int], bytes]
) -> oc.OnlineCatalogClient:
    ids = "".join(f"<unsignedShort>{m}</unsignedShort>" for m in MANUFACTURERS)
    monkeypatch.setattr(oc, "_http_get", lambda _url: f"<ids>{ids}</ids>".encode())
    client = oc.OnlineCatalogClient(folder)
    monkeypatch.setattr(client, "download_index", download)
    return client


class _Server:
    """Counts the requests it answers at the same time. The first ones wait for each other."""

    def __init__(self, together: int) -> None:
        self.asked: list[int] = []
        self.most = self._now = 0
        self._together = together
        self._changed = threading.Condition()

    def __call__(self, mid: int) -> bytes:
        with self._changed:
            self.asked.append(mid)
            self._now += 1
            self.most = max(self.most, self._now)
            self._changed.notify_all()
            self._changed.wait_for(lambda: self.most >= self._together, timeout=60)
            self._now -= 1
        return _index(mid)


def test_several_manufacturers_are_fetched_at_the_same_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = _Server(together=6)
    told: list[tuple[int, int]] = []
    client = _client(tmp_path, monkeypatch, server)
    status = client.refresh_index(lambda done, total: told.append((done, total)))
    assert server.most == 6
    assert sorted(server.asked) == MANUFACTURERS
    assert (status.products, status.failed, status.remaining) == (20, 0, 0)
    assert told == [(done, 20) for done in MANUFACTURERS]


def test_the_order_does_not_depend_on_who_answers_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    second = threading.Event()
    overtaken: list[bool] = []

    def download(mid: int) -> bytes:
        if mid == 1:
            overtaken.append(second.wait(60))
        elif mid == 2:
            second.set()
        return _index(mid)

    client = _client(tmp_path, monkeypatch, download)
    client.refresh_index()
    assert overtaken == [True]
    assert list(client.cached_index() or {}) == MANUFACTURERS


def test_a_cancel_keeps_what_was_asked_for_and_asks_for_no_more(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = _Server(together=6)
    done: list[int] = []
    client = _client(tmp_path, monkeypatch, server)
    status = client.refresh_index(lambda n, _of: done.append(n), lambda: bool(done))
    assert sorted(server.asked) == MANUFACTURERS[:6]
    assert list(client.cached_index() or {}) == MANUFACTURERS[:6]
    assert status.remaining == 14
    # The next one goes on there.
    client.refresh_index(renew=True)
    assert sorted(server.asked) == MANUFACTURERS


def test_one_that_fails_does_not_stop_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def download(mid: int) -> bytes:
        if mid == 3:
            raise oc.OnlineCatalogError("no answer")
        return _index(mid)

    client = _client(tmp_path, monkeypatch, download)
    status = client.refresh_index()
    assert (status.failed, status.remaining) == (1, 1)
    assert list(client.cached_index() or {}) == [m for m in MANUFACTURERS if m != 3]
