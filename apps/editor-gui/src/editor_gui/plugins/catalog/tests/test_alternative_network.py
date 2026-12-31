"""The alternative catalog without a network, with bad answers, with a damaged cache and with
every way a sign-in ends."""

from __future__ import annotations

import gzip
import json
import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from editor_gui.plugins.catalog.plugin import CatalogPlugin
from editor_gui.plugins.catalog.strings import S
from editor_gui.plugins.catalog.ui.alternative import AlternativeCatalogPanel
from xknxeditor.app.plugins.catalog import alternative as alt
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests._catalog_window import OLD, WHITE, knxprod
from xknxeditor.app.plugins.catalog.tests.alternative_support import client, index
from xknxeditor.app.plugins.catalog.tests.alternative_support import (
    isolated_settings as isolated_settings,
)
from xknxeditor.app.settings import load_settings

from ._bad_server import WEB_PAGE

Reply = Callable[[httpx.Request], httpx.Response]


class _Broken(httpx.SyncByteStream):
    """An answer that ends in the middle."""

    def __init__(self, data: bytes, error: type[httpx.TransportError]) -> None:
        self._data = data
        self._error = error

    def __iter__(self) -> Iterator[bytes]:
        yield self._data[: len(self._data) // 2]
        raise self._error("ended")


def _raises(error: type[httpx.TransportError]) -> Reply:
    def reply(_request: httpx.Request) -> httpx.Response:
        raise error("no answer")

    return reply


def _breaks(error: type[httpx.TransportError]) -> Reply:
    data = json.dumps(index()).encode()
    return lambda _request: httpx.Response(200, stream=_Broken(data, error))


FAILURES: dict[str, Reply] = {
    "no network": _raises(httpx.ConnectError),
    "no connection in time": _raises(httpx.ConnectTimeout),
    "no answer in time": _raises(httpx.ReadTimeout),
    "no http": _raises(httpx.RemoteProtocolError),
    "stalled": _breaks(httpx.ReadTimeout),
    "cut off": _breaks(httpx.RemoteProtocolError),
    "404": lambda _r: httpx.Response(404, content=WEB_PAGE),
    "403": lambda _r: httpx.Response(403),
    "500": lambda _r: httpx.Response(500, content=WEB_PAGE),
    "web page": lambda _r: httpx.Response(200, content=WEB_PAGE),
    "not packed": lambda _r: httpx.Response(
        200, content=WEB_PAGE, headers={"Content-Encoding": "gzip"}
    ),
    "another json": lambda _r: httpx.Response(200, json=[1]),
    "elsewhere": lambda _r: httpx.Response(
        302, headers={"Location": "https://other.example/"}
    ),
    "too large": lambda _r: httpx.Response(200, json=index()),
}


def _offline(tmp_path: Path) -> alt.AlternativeCatalogClient:
    return client(tmp_path, _raises(httpx.ConnectError))


@pytest.mark.parametrize("cached", [True, False])
@pytest.mark.parametrize("failure", FAILURES)
def test_a_failed_refresh_says_so_and_keeps_the_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str, cached: bool
) -> None:
    replies: list[Reply] = [lambda _r: httpx.Response(200, json=index())]
    c = client(tmp_path, lambda r: replies[-1](r))
    if cached:
        c.refresh()
    count = int(cached)
    replies.append(FAILURES[failure])
    with monkeypatch.context() as broken:
        if failure == "too large":
            broken.setattr(alt, "_INDEX_LIMIT", 100)
        with pytest.raises(alt.AlternativeCatalogError) as error:
            c.refresh()
    assert str(error.value) == c.status()["error"] != ""
    assert c.search()[1] == c.status()["count"] == count
    later = _offline(tmp_path)
    with pytest.raises(alt.AlternativeCatalogError):
        later.refresh()
    assert later.search()[1] == count

    replies.pop()
    assert c.refresh()["error"] == ""
    assert c.search()[1] == 1


# -- the cache ----------------------------------------------------------------


def _cache(tmp_path: Path) -> Path:
    c = client(tmp_path, lambda _r: httpx.Response(200, json=index()))
    c.refresh()
    c.close()
    (path,) = tmp_path.glob("*.json.gz")
    return path


def test_a_damaged_or_half_written_cache_is_replaced(tmp_path: Path) -> None:
    path = _cache(tmp_path)
    whole = path.read_bytes()
    damaged = [whole[:end] for end in range(0, len(whole), 7)]
    for at in range(len(whole)):
        changed = bytearray(whole)
        changed[at] ^= 0xFF
        damaged.append(bytes(changed))
    unread = 0
    for data in damaged:
        path.write_bytes(data)
        c = client(tmp_path, lambda _r: httpx.Response(200, json=index()))
        c.load_cache()
        # A changed byte in the header, such as the time, damages nothing.
        assert [e.name for e in c.search()[0]] in ([], ["Dimmer"])
        if not c.status()["cached"]:
            unread += 1
            assert c.refresh()["count"] == 1
            again = _offline(tmp_path)
            again.load_cache()
            assert again.search()[1] == 1
        c.close()
    assert unread > len(damaged) * 0.9


@pytest.mark.parametrize(
    "content",
    [
        None,
        [],
        "text",
        {},
        {"base_url": "https://catalog.example"},
        {"base_url": "https://catalog.example", "index": []},
        {"base_url": "https://catalog.example", "index": {"entries": 1}},
        {"base_url": "https://other.example", "index": index()},
    ],
)
def test_a_cache_of_another_kind_is_replaced(tmp_path: Path, content: Any) -> None:
    path = _cache(tmp_path)
    path.write_bytes(gzip.compress(json.dumps(content).encode()))
    asked: list[httpx.Request] = []

    def serve(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return httpx.Response(200, json=index())

    c = client(tmp_path, serve)
    c.load_cache()
    assert not c.status()["cached"]
    assert c.refresh()["count"] == 1
    # Not asked whether something changed since a cache that cannot be read.
    assert "if-none-match" not in asked[0].headers


def test_a_cache_that_is_too_large_is_not_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _cache(tmp_path)
    monkeypatch.setattr(alt, "_INDEX_LIMIT", 100)
    c = _offline(tmp_path)
    c.load_cache()
    assert not c.status()["cached"]


def test_a_cache_that_cannot_be_written_keeps_the_one_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _cache(tmp_path)
    before = path.read_bytes()

    def disk_full(_path: Path, _data: bytes) -> int:
        raise OSError("disk full")

    changed = index()
    changed["entries"][0]["name"] = "New"
    c = client(tmp_path, lambda _r: httpx.Response(200, json=changed))
    monkeypatch.setattr(Path, "write_bytes", disk_full)
    assert c.refresh()["error"] == ""
    assert c.search("New")[1] == 1
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir() if p.is_file()] == [path.name]


# -- the sign-in --------------------------------------------------------------


class Server:
    """Signs in ``user`` with ``password`` and gives out one file."""

    def __init__(self, password: str = "secret", lifetime: float = 43200) -> None:
        self.password = password
        self.lifetime = lifetime
        self.file = b"product"
        self.asked: list[str] = []
        self.hosts: set[str] = set()
        self.replies: dict[str, Reply] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.asked.append(path)
        self.hosts.add(request.url.host)
        if path in self.replies:
            return self.replies[path](request)
        if path == INDEX:
            return httpx.Response(200, json=index(self.file))
        if path == TOKEN:
            if json.loads(request.content)["password"] != self.password:
                return httpx.Response(
                    401,
                    json={
                        "code": "INVALID_CREDENTIALS",
                        "error": f"wrong: {json.loads(request.content)['password']}",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "token": f"t0ken-{self.asked.count(TOKEN)}",
                    "tokenType": "Bearer",
                    "expiresIn": self.lifetime,
                },
            )
        assert path == DOWNLOAD, path
        assert request.headers["authorization"].startswith("Bearer t0ken-")
        return httpx.Response(200, content=self.file)


INDEX, TOKEN, DOWNLOAD = (
    "/api/catalog/index.json",
    "/api/auth/token",
    "/api/download",
)


@pytest.fixture
def server() -> Server:
    return Server()


@pytest.fixture
def c(tmp_path: Path, server: Server) -> Iterator[alt.AlternativeCatalogClient]:
    c = client(tmp_path, server)
    c.refresh()
    server.asked.clear()
    yield c
    c.close()


def test_one_sign_in_serves_several_downloads(
    server: Server, c: alt.AlternativeCatalogClient
) -> None:
    assert c.download("one") == c.download("one") == b"product"
    assert server.asked == [TOKEN, DOWNLOAD, DOWNLOAD]


def test_an_expired_sign_in_is_renewed(
    server: Server, c: alt.AlternativeCatalogClient
) -> None:
    server.lifetime = 1  # shorter than the reserve: over at once
    c.download("one")
    c.download("one")
    assert server.asked == [TOKEN, DOWNLOAD] * 2


def test_a_wrong_password_is_told_and_corrected(
    server: Server, c: alt.AlternativeCatalogClient
) -> None:
    server.password = "right"
    for _ in range(2):
        with pytest.raises(alt.AlternativeCatalogError) as error:
            c.download("one")
        assert error.value.code == "INVALID_CREDENTIALS"
        assert "secret" not in str(error.value)
    assert DOWNLOAD not in server.asked
    c.configure(c.settings.base_url, "user", "right")
    assert c.download("one") == b"product"


@pytest.mark.parametrize(
    "answer",
    [
        *({}, [], {"token": "", "tokenType": "Bearer", "expiresIn": 9}),
        {"token": 5, "tokenType": "Bearer", "expiresIn": 9},
        {"token": "t", "tokenType": "Basic", "expiresIn": 9},
        {"token": "t", "tokenType": None, "expiresIn": 9},
        {"token": "t", "tokenType": "Bearer", "expiresIn": 0},
        {"token": "t", "tokenType": "Bearer", "expiresIn": "soon"},
        {"token": "t", "tokenType": "Bearer", "expiresIn": "inf"},
        None,
    ],
)
def test_a_sign_in_without_a_usable_token_downloads_nothing(
    server: Server, c: alt.AlternativeCatalogClient, answer: Any
) -> None:
    server.replies[TOKEN] = lambda _r: (
        httpx.Response(200, content=WEB_PAGE)
        if answer is None
        else httpx.Response(200, json=answer)
    )
    with pytest.raises(alt.AlternativeCatalogError, match="invalid catalog token"):
        c.download("one")
    assert server.asked == [TOKEN]


@pytest.mark.parametrize("path", [TOKEN, DOWNLOAD])
@pytest.mark.parametrize("failure", [f for f in FAILURES if f != "too large"])
def test_a_download_that_fails_gives_no_file(
    server: Server, c: alt.AlternativeCatalogClient, path: str, failure: str
) -> None:
    server.replies[path] = FAILURES[failure]
    with pytest.raises(alt.AlternativeCatalogError):
        c.download("one")
    assert c.search()[1] == 1
    server.replies.clear()
    assert c.download("one") == b"product"


def test_a_file_that_is_too_large_is_not_downloaded(
    server: Server, c: alt.AlternativeCatalogClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    server.replies[DOWNLOAD] = lambda _r: httpx.Response(200, content=b" " * (1 << 21))
    with pytest.raises(alt.AlternativeCatalogError, match="size limit"):
        c.download("one")
    server.asked.clear()
    monkeypatch.setattr(alt, "_DOWNLOAD_LIMIT", 3)
    with pytest.raises(alt.AlternativeCatalogError, match="size limit"):
        c.download("one")
    assert server.asked == []


@pytest.mark.parametrize("path", [TOKEN, DOWNLOAD])
def test_closing_the_editor_ends_the_sign_in_and_the_download(
    server: Server, c: alt.AlternativeCatalogClient, path: str
) -> None:
    good = Server()

    def close_meanwhile(request: httpx.Request) -> httpx.Response:
        c._closed.set()  # as close() does while another thread downloads
        return good(request)

    server.replies[path] = close_meanwhile
    with pytest.raises(alt.AlternativeCatalogError, match="closed"):
        c.download("one")
    assert server.asked == ([TOKEN] if path == TOKEN else [TOKEN, DOWNLOAD])
    # Nor is anything asked afterwards.
    with pytest.raises(alt.AlternativeCatalogError, match="closed"):
        c.refresh()
    assert INDEX not in server.asked


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("path", [INDEX, TOKEN, DOWNLOAD, "/api/me"])
def test_a_redirect_to_another_server_gets_no_sign_in(
    server: Server, c: alt.AlternativeCatalogClient, path: str, status: int
) -> None:
    server.replies[path] = lambda _r: httpx.Response(
        status, headers={"Location": f"https://other.example{path}"}
    )
    ask = {INDEX: c.refresh, "/api/me": c.resume_registration}.get(
        path, lambda: c.download("one")
    )
    with pytest.raises(alt.AlternativeCatalogError, match=str(status)):
        ask()
    assert server.asked[-1] == path
    assert server.hosts == {"catalog.example"}


@pytest.mark.parametrize("path", ["/api/me", "/api/auth/login"])
@pytest.mark.parametrize("answer", [WEB_PAGE, b"[1]", b"null", b""])
def test_a_registration_answered_with_something_else_is_told(
    server: Server, c: alt.AlternativeCatalogClient, path: str, answer: bytes
) -> None:
    server.replies["/api/me"] = lambda _r: httpx.Response(200, json={"csrfToken": "x"})
    server.replies[path] = lambda _r: httpx.Response(200, content=answer)
    with pytest.raises(alt.AlternativeCatalogError, match=r"invalid .*registration"):
        c.resume_registration()


def test_passwords_and_tokens_are_not_logged_and_only_the_password_is_stored(
    tmp_path: Path, server: Server, caplog: pytest.LogCaptureFixture
) -> None:
    c = client(tmp_path, server)
    c.configure("https://catalog.example", "user", "secret")
    with caplog.at_level(logging.DEBUG):
        c.refresh()
        c.download("one")
        server.password, server.lifetime = "right", 1
        c._token = ""
        with pytest.raises(alt.AlternativeCatalogError):
            c.download("one")
    assert caplog.records  # the requests are
    for private in ("secret", "t0ken"):
        assert private not in caplog.text
        assert private not in repr(c.settings) + json.dumps(c.status())
    # A password the server refused stays until another one is given.
    assert load_settings("alternative_catalog") == {
        "base_url": "https://catalog.example",
        "user": "user",
        "password": "secret",
    }
    kept = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert len(kept) == 2  # the settings and the index
    assert all(b"t0ken" not in p.read_bytes() for p in kept)
    (packed,) = tmp_path.glob("*.json.gz")
    assert b"secret" not in gzip.decompress(packed.read_bytes())

    c.configure("https://catalog.example", "user", "")
    assert load_settings("alternative_catalog")["password"] == ""
    server.asked.clear()
    with pytest.raises(alt.AlternativeCatalogError) as error:
        c.download("one")
    assert error.value.code == "NO_ACCOUNT" and server.asked == []


# -- into the local catalog ---------------------------------------------------


def _wait(panel: AlternativeCatalogPanel) -> None:
    assert panel._future is not None
    panel._future.exception(timeout=60)


def test_only_a_complete_download_reaches_the_local_catalog(tmp_path: Path) -> None:
    server = Server()
    server.file = knxprod((WHITE, OLD))
    c = client(tmp_path, server)
    c.refresh()
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    resolved: list[bool] = []
    differing: list[list[Any]] = []
    plugin: Any = SimpleNamespace(
        _api=SimpleNamespace(
            catalog=catalog,
            project=SimpleNamespace(
                refresh_catalog_resolution=lambda: resolved.append(True)
            ),
        ),
        _tell_kept=differing.append,
    )
    panel = AlternativeCatalogPanel(
        c, lambda data: CatalogPlugin._import_alternative(plugin, data)
    )
    (entry,), _ = c.search()

    def download() -> str:
        panel._submit("download", lambda: panel._download(entry))
        _wait(panel)
        panel.poll()
        return panel._message

    server.replies[DOWNLOAD] = lambda _r: httpx.Response(
        200, content=server.file[: len(server.file) // 2]
    )
    assert "SHA-256" in download()
    assert catalog.get_products() == [] and resolved == []

    server.replies.clear()
    assert download() == S.ALTERNATIVE_IMPORTED(1).format(count=1)
    assert [p.hardware2program_ref_id for p in catalog.get_products()] == [OLD]
    assert resolved == [True]
    assert differing == [[]]

    # Downloaded, but the editor is closed before it is imported.
    catalog.delete_product(WHITE)
    panel._submit("download", lambda: panel._download(entry))
    _wait(panel)
    panel.stop()
    panel.poll()
    assert catalog.get_products() == []
