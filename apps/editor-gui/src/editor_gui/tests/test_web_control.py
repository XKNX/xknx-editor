"""Tests of the browser UI: after a lost connection control goes back to the tab that had it."""

from __future__ import annotations

import contextlib
import json
import socket
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest
from starlette.testclient import TestClient

from editor_gui.tests.web_support import _chromium, _Network, _serve, _wait_until
from editor_gui.web import server
from editor_gui.web.server import WebHub


@pytest.fixture
def hub(tmp_path: Path) -> WebHub:
    return WebHub(tmp_path / "files")


@pytest.fixture
def client(hub: WebHub) -> Iterator[TestClient]:
    with TestClient(hub.app(), base_url="http://localhost") as client:
        yield client


@pytest.fixture
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "_RETURN_SECONDS", 0.2)


def _tab(
    client: TestClient, page: str, *, had: bool | None = None, browser: str = "mine"
) -> Any:
    """A tab that connects; ``had``: again, and whether it had control before."""
    query = {"page": page} | ({} if had is None else {"control": str(int(had))})
    return client.websocket_connect(
        f"/ws?{urlencode(query)}",
        headers={"host": "localhost", "cookie": f"xknx_web_session={browser}"},
    )


def _send(tab: Any, event: dict[str, Any]) -> None:
    tab.send_text(json.dumps([event]))


def _in_control(hub: WebHub, page: str | None, *, tabs: int) -> None:
    """Wait until so many tabs are connected and ``page`` has control (None: no one)."""

    def reached() -> bool:
        controller = hub._controller
        return len(hub._clients) == tabs and page == (controller and controller.page)

    _wait_until(reached, 3)


def _outage_with_two_tabs(client: TestClient, hub: WebHub) -> None:
    """The user worked in the tab "used" while "other" watched, then both were cut off."""
    with _tab(client, "other"):
        _in_control(hub, "other", tabs=1)
        with _tab(client, "used"):
            _in_control(hub, "used", tabs=2)
    _in_control(hub, None, tabs=0)


# --- the server went on running -----------------------------------------------------------------


def test_the_watching_tab_does_not_take_control_by_coming_first(
    client: TestClient, hub: WebHub
) -> None:
    _outage_with_two_tabs(client, hub)
    with _tab(client, "other", had=False):
        _in_control(hub, None, tabs=1)
        with _tab(client, "used", had=True):
            _in_control(hub, "used", tabs=2)


def test_the_watching_tab_does_not_take_control_by_coming_last(
    client: TestClient, hub: WebHub
) -> None:
    _outage_with_two_tabs(client, hub)
    with _tab(client, "used", had=True):
        _in_control(hub, "used", tabs=1)
        with _tab(client, "other", had=False):
            _in_control(hub, "used", tabs=2)


def test_a_tab_takes_over_from_its_own_dead_connection(
    client: TestClient, hub: WebHub
) -> None:
    with _tab(client, "used"):
        _in_control(hub, "used", tabs=1)
        dead = hub._controller
        with _tab(client, "used", had=True):
            _in_control(hub, "used", tabs=2)
            assert hub._controller is not dead


@pytest.mark.usefixtures("no_waiting")
def test_control_comes_back_from_a_tab_nobody_used_meanwhile(
    client: TestClient, hub: WebHub
) -> None:
    _outage_with_two_tabs(client, hub)
    with _tab(client, "other", had=False) as other:
        _in_control(hub, "other", tabs=1)  # the only one there
        hub.take_input()
        _send(other, {"t": "size", "w": 640, "h": 480})
        _send(other, {"t": "focus", "f": True})
        _wait_until(lambda: {"t": "focus", "f": True} in hub.take_input())
        with _tab(client, "used", had=True):
            _in_control(hub, "used", tabs=2)


@pytest.mark.usefixtures("no_waiting")
@pytest.mark.parametrize("restarted", [False, True])
def test_control_stays_with_a_tab_used_meanwhile(
    client: TestClient, hub: WebHub, restarted: bool
) -> None:
    if not restarted:
        _outage_with_two_tabs(client, hub)
    with _tab(client, "other", had=False) as other:
        _in_control(hub, "other", tabs=1)
        _send(other, {"t": "text", "s": "x"})
        _wait_until(lambda: any(e["t"] == "text" for e in hub.take_input()))
        with _tab(client, "used", had=True):
            _in_control(hub, "other", tabs=2)


def test_a_tab_that_lost_control_while_away_does_not_take_it_back(
    client: TestClient, hub: WebHub
) -> None:
    with _tab(client, "first"):
        _in_control(hub, "first", tabs=1)
    with _tab(client, "second", had=False) as second:
        _in_control(hub, None, tabs=1)
        _send(second, {"t": "take"})
        _in_control(hub, "second", tabs=1)
        # The first one was not there to be told.
        with _tab(client, "first", had=True):
            _in_control(hub, "second", tabs=2)


# --- the server was started again ---------------------------------------------------------------


def test_after_a_restart_the_tab_that_had_control_gets_it(
    client: TestClient, hub: WebHub
) -> None:
    with _tab(client, "other", had=False):
        _in_control(hub, None, tabs=1)
        with _tab(client, "used", had=True):
            _in_control(hub, "used", tabs=2)


@pytest.mark.usefixtures("no_waiting")
def test_after_a_restart_it_may_come_late(client: TestClient, hub: WebHub) -> None:
    with _tab(client, "other", had=False):
        _in_control(hub, "other", tabs=1)  # nobody else came
        with _tab(client, "used", had=True):
            _in_control(hub, "used", tabs=2)


# --- what stays as it was -----------------------------------------------------------------------


def test_a_newly_loaded_page_gets_control(client: TestClient, hub: WebHub) -> None:
    # A new tab, a duplicated one and a reload are each a page of their own.
    with _tab(client, "first"):
        _in_control(hub, "first", tabs=1)
        with _tab(client, "second"):
            _in_control(hub, "second", tabs=2)


@pytest.mark.parametrize("page", ["theirs", "mine"])
@pytest.mark.parametrize("restarted", [False, True])
def test_a_page_cannot_claim_control_from_another_browser(
    client: TestClient, hub: WebHub, page: str, restarted: bool
) -> None:
    with _tab(client, "mine", had=True if restarted else None):
        _in_control(hub, "mine", tabs=1)
        mine = hub._controller
        with _tab(client, page, had=True, browser="other"):
            _in_control(hub, "mine", tabs=2)
            assert hub._controller is mine


def test_another_browser_waits_for_the_one_that_just_left(
    client: TestClient, hub: WebHub
) -> None:
    with _tab(client, "mine"):
        _in_control(hub, "mine", tabs=1)
    with _tab(client, "theirs", had=True, browser="other"):
        _in_control(hub, None, tabs=1)
        with _tab(client, "mine", had=True):
            _in_control(hub, "mine", tabs=2)


# --- real tabs ----------------------------------------------------------------------------------


class _Outage(_Network):
    """A network whose connections can be cut, with another server behind it afterwards."""

    def restart(self, url: str) -> None:
        self._open.clear()
        self._target = ("127.0.0.1", int(url.rpartition(":")[2]))
        ends, self._ends = self._ends, []
        for end in ends:
            with contextlib.suppress(OSError):
                end.shutdown(socket.SHUT_RDWR)
        self._open.set()


def _told(page: Any, controls: bool) -> bool:
    """Whether the page is connected and shows whether it has control."""
    return (
        page.locator("#status").inner_text() == ""
        and page.evaluate("() => window.xknxWebStats?.events > 0")
        and page.locator("#banner").is_hidden() == controls
    )


def _typed(hub: WebHub) -> str:
    return "".join(e["s"] for e in hub.take_input() if e["t"] == "text")


@pytest.mark.playwright
@pytest.mark.parametrize("new_page_code", [False, True])
def test_two_tabs_and_a_restarted_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, new_page_code: bool
) -> None:
    hub = WebHub(tmp_path / "files")
    network = _Outage(_serve(hub))
    with _chromium() as browser:
        tabs = browser.new_context()
        used, other = tabs.new_page(), tabs.new_page()
        for page in (used, other):  # the last one gets control
            page.goto(network.url)
            _wait_until(lambda page=page: _told(page, True))
        _wait_until(lambda: _told(used, False))
        used.locator("#banner button").click()
        _wait_until(lambda: _told(used, True) and _told(other, False))

        for _ in range(3):
            if new_page_code:  # then each page loads itself again
                monkeypatch.setattr(server, "_PAGE_BUILD", f"build {time.monotonic()}")
            hub = WebHub(tmp_path / "files")
            url = _serve(hub)
            used.evaluate("() => { window.before = true; }")
            network.restart(url)
            _wait_until(lambda hub=hub: len(hub._clients) == 2 and hub._controller)
            used.wait_for_timeout(1500)
            assert used.evaluate("() => !window.before") == new_page_code
            _wait_until(lambda: _told(used, True) and _told(other, False))
            hub.take_input()
            used.keyboard.type("Living room")
            used.wait_for_timeout(200)
            assert _typed(hub) == "Living room"


@pytest.mark.playwright
def test_a_reload_and_a_duplicated_tab_get_control(hub: WebHub) -> None:
    url = _serve(hub)
    with _chromium() as browser:
        tabs = browser.new_context()
        first = tabs.new_page()
        first.goto(url)
        _wait_until(lambda: _told(first, True))
        # Opened by the page, a tab gets a copy of its sessionStorage, like a duplicated one.
        with tabs.expect_page() as opened:
            first.evaluate("() => { window.open(location.href); }")
        second = opened.value
        _wait_until(lambda: _told(second, True) and _told(first, False))
        assert len({client.page for client in hub._clients}) == 2
        first.reload()
        _wait_until(lambda: _told(first, True) and _told(second, False))
