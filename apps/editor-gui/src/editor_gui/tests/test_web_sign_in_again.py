"""Tests of the browser UI with a password after the server was started again: an open page finds its
way back to the sign-in page. With real connections, as Starlette's ``TestClient`` shows the close code
also of a connection that was never accepted, which no browser gets to see."""

from __future__ import annotations

import contextlib
import json
import socket as sockets
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import connect

from editor_gui.tests.web_support import (
    _chromium,
    _Outage,
    _serve,
    _told,
)
from editor_gui.web.server import WebHub
from xknxeditor.app.tests.waiting import wait_until

_PASSWORD = "secret password for the tests"


@pytest.fixture
def hub(tmp_path: Path) -> WebHub:
    return WebHub(tmp_path / "files", password=_PASSWORD, local_only=False)


def _address(hub: WebHub) -> str:
    return _serve(hub).replace("http://", "ws://") + "/ws"


def _refused(url: str, **options: Any) -> int:
    """The HTTP status of a connection that is refused before it is accepted."""
    with pytest.raises(InvalidStatus) as refused, connect(url, **options):
        pass
    return refused.value.response.status_code


@pytest.mark.parametrize("cookie", [None, "xknx_web_session=from-before-the-restart"])
def test_a_browser_is_told_that_its_sign_in_is_missing(
    hub: WebHub, cookie: str | None
) -> None:
    url = _address(hub)
    origin: Any = url.replace("ws://", "http://").removesuffix("/ws")
    headers = {"Cookie": cookie} if cookie else {}
    with connect(url, origin=origin, additional_headers=headers) as socket:
        with pytest.raises(ConnectionClosed) as closed:
            socket.recv(timeout=60)  # nothing comes before the end
        assert closed.value.rcvd is not None
        assert closed.value.rcvd.code == 4403


def test_a_connection_without_sign_in_is_no_browser(
    hub: WebHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    connected: list[object] = []
    received: list[str] = []
    monkeypatch.setattr(hub, "_on_connect", connected.append)
    monkeypatch.setattr(hub, "_receive", lambda _client, text: received.append(text))
    hub.wake.clear()
    with connect(_address(hub) + "?page=mine&control=1") as socket:
        with contextlib.suppress(ConnectionClosed):  # it may be over already
            socket.send(json.dumps([{"t": "take"}, {"t": "text", "s": "x"}]))
        with pytest.raises(ConnectionClosed):
            socket.recv(timeout=60)
    assert connected == [] and received == []
    assert hub._clients == [] and hub._controller is None
    assert hub.take_input() == []
    assert not hub.wake.is_set()


def test_another_site_is_refused_before_it_is_accepted(hub: WebHub) -> None:
    other: Any = "https://evil.example"
    assert _refused(_address(hub), origin=other) == 403


def test_another_host_is_refused_before_it_is_accepted(tmp_path: Path) -> None:
    hub = WebHub(tmp_path / "files", password=_PASSWORD)
    url = _address(hub)
    port = int(url.removesuffix("/ws").rpartition(":")[2])
    with sockets.create_connection(("127.0.0.1", port)) as sock:
        assert _refused(f"ws://attacker.example:{port}/ws", sock=sock) == 403


def test_another_peer_than_the_proxy_is_refused_before_it_is_accepted(
    tmp_path: Path,
) -> None:
    hub = WebHub(
        tmp_path / "files",
        password=_PASSWORD,
        local_only=False,
        proxy_ips=frozenset({"192.0.2.1"}),
    )
    assert _refused(_address(hub)) == 403


# --- real pages ---------------------------------------------------------------------------------


def _sign_in(page: Any) -> None:
    page.locator("#password").fill(_PASSWORD)
    page.locator("button").click()


def _restarted(tmp_path: Path, network: _Outage) -> WebHub:
    hub = WebHub(tmp_path / "files", password=_PASSWORD, local_only=False)
    network.restart(_serve(hub))
    return hub


def _shows_sign_in(page: Any) -> Callable[[], bool]:
    return lambda: page.locator("#password").count() == 1


@pytest.mark.playwright
def test_open_pages_ask_for_the_password_after_a_restart(
    tmp_path: Path, hub: WebHub
) -> None:
    network = _Outage(_serve(hub))
    with _chromium() as browser:
        tabs = browser.new_context()
        used, other = tabs.new_page(), tabs.new_page()
        used.goto(network.url)
        _sign_in(used)
        wait_until(lambda: _told(used, True))
        other.goto(network.url)
        wait_until(lambda: _told(other, True) and _told(used, False))
        used.locator("#banner button").click()
        wait_until(lambda: _told(used, True) and _told(other, False))

        hub = _restarted(tmp_path, network)
        wait_until(_shows_sign_in(used))
        wait_until(_shows_sign_in(other))
        assert hub._clients == []
        # The tab that only watched signs in first and still does not keep control.
        _sign_in(other)
        wait_until(lambda: len(hub._clients) == 1)
        _sign_in(used)
        wait_until(lambda: _told(used, True) and _told(other, False))


@pytest.mark.playwright
def test_a_page_denied_again_and_again_stops_loading_itself(
    hub: WebHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As with a browser that sends its sign-in with the page but not with the connection.
    authorized = hub._authorized
    monkeypatch.setattr(
        hub, "_authorized", lambda c: c.scope["type"] == "http" and authorized(c)
    )
    url = _serve(hub)
    loaded: list[str] = []
    with _chromium() as browser:
        page = browser.new_page()
        page.goto(url)
        page.on("domcontentloaded", lambda _: loaded.append(page.url))
        _sign_in(page)
        page.locator("#lost").wait_for(state="visible", timeout=20_000)
        assert "sign in again" in page.locator("#lost span").inner_text()
        assert len(loaded) == 4  # after signing in, and three times by itself
        page.wait_for_timeout(2500)
        assert len(loaded) == 4
        page.locator("#lost button").click()
        wait_until(lambda: page.evaluate("() => 1") and len(loaded) == 5)
