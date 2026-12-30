"""The host link: the websocket Home Assistant's integration talks to the editor over."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable, Iterator, MutableMapping
from http.cookies import SimpleCookie
from pathlib import Path
from socket import create_connection
from typing import Any, cast

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocket, WebSocketDisconnect
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import connect

from editor_gui import host
from editor_gui.host import HostOptions
from editor_gui.plugins.home_assistant.tests.integration import (
    COOKIE,
    PASSWORD,
    Integration,
    Server,
    wait_until,
)
from editor_gui.plugins.home_assistant.tests.integration import (
    HostHub as WebHub,
)
from editor_gui.web import server as server_module
from xknxeditor.app import __version__
from xknxeditor.home_assistant.host_link import PROTOCOL, HostLink

_PASSWORD = "integration-password"


@pytest.fixture(autouse=True)
def inside_home_assistant() -> Iterator[None]:
    host.set_current(HostOptions(home_assistant=True))
    yield
    host.set_current(HostOptions())


@pytest.fixture
def hub(tmp_path: Path) -> WebHub:
    return WebHub(tmp_path / "files", password=_PASSWORD)


def _sign_in(client: TestClient) -> dict[str, str]:
    """Sign in as the integration does: the headers of its websocket, with the session cookie
    (the test client names its own host for a websocket otherwise)."""
    response = client.post(
        "/login", data={"password": _PASSWORD}, follow_redirects=False
    )
    assert response.status_code == 303
    session = client.cookies["xknx_web_session"]
    return {"host": "127.0.0.1", "cookie": f"xknx_web_session={session}"}


def _wait_for(link: HostLink) -> list[dict[str, object]]:
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if received := link.receive():
            return received
        time.sleep(0.01)
    return []


def test_the_integration_signs_in_and_talks_both_ways(hub: WebHub) -> None:
    with TestClient(hub.app(), base_url="http://127.0.0.1") as client:
        headers = _sign_in(client)
        with client.websocket_connect("/host", headers=headers) as socket:
            assert socket.receive_json() == {
                "type": "hello",
                "protocol": PROTOCOL,
                "editor": __version__,
                # The formats of project data the editor writes.
                "xknxproject_versions": ["3.9", "3.10", "3.11", "3.12"],
            }
            assert hub.host_link.connected
            socket.send_json({"type": "knx", "loaded": True, "project": None})
            assert _wait_for(hub.host_link) == [
                {"type": "knx", "loaded": True, "project": None}
            ]
            assert hub.host_link.send({"type": "set_project", "id": 1, "project": {}})
            assert socket.receive_json() == {
                "type": "set_project",
                "id": 1,
                "project": {},
            }
            # Not an object with a type: dropped.
            socket.send_text("[1, 2]")
            socket.send_text("no json")
            socket.send_json({"type": "result", "id": 1, "error": None})
            assert _wait_for(hub.host_link) == [
                {"type": "result", "id": 1, "error": None}
            ]
    assert not hub.host_link.connected
    assert not hub.host_link.send({"type": "set_project"})


def test_a_new_connection_replaces_the_old_one(hub: WebHub) -> None:
    with TestClient(hub.app(), base_url="http://127.0.0.1") as client:
        headers = _sign_in(client)
        with client.websocket_connect("/host", headers=headers) as first:
            first.receive_json()
            generation = hub.host_link.generation
            with client.websocket_connect("/host", headers=headers) as second:
                second.receive_json()
                with pytest.raises(WebSocketDisconnect) as closed:
                    first.receive_json()
                assert closed.value.code == 4409
                assert hub.host_link.generation > generation
                assert hub.host_link.connected


@pytest.mark.parametrize(
    ("signed_in", "extra", "home_assistant"),
    [
        # Without signing in.
        (False, {}, True),
        # A browser page (it sends its origin).
        (True, {"origin": "http://127.0.0.1"}, True),
        # Outside Home Assistant there is no integration.
        (True, {}, False),
    ],
)
def test_others_are_not_let_in(
    hub: WebHub, signed_in: bool, extra: dict[str, str], home_assistant: bool
) -> None:
    with TestClient(hub.app(), base_url="http://127.0.0.1") as client:
        headers = _sign_in(client) if signed_in else {"host": "127.0.0.1"}
        host.set_current(HostOptions(home_assistant=home_assistant))
        with (
            pytest.raises(WebSocketDisconnect) as closed,
            client.websocket_connect("/host", headers={**headers, **extra}) as socket,
        ):
            socket.receive_json()
    assert closed.value.code == 4403
    assert not hub.host_link.connected


def test_the_gui_thread_is_woken_by_a_message(hub: WebHub) -> None:
    with TestClient(hub.app(), base_url="http://127.0.0.1") as client:
        headers = _sign_in(client)
        with client.websocket_connect("/host", headers=headers) as socket:
            socket.receive_json()
            hub.wake.clear()
            socket.send_json({"type": "hello", "protocol": PROTOCOL})
            assert hub.wake.wait(5.0)


# --- strange messages -------------------------------------------------------------------


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Server:
    return Server(tmp_path_factory.mktemp("web"))


_STRANGE: dict[str, str | bytes] = {
    "binary": b"\x00\xff",
    "binary JSON": b'{"type": "knx"}',
    "empty": "",
    "no JSON": "{",
    "incomplete": '{"type": "knx", "loaded": tr',
    "nested too deep": "[" * 100_000,
    "a number with too many digits": '{"type": "knx", "loaded": ' + "9" * 5_000 + "}",
    "a list": '[{"type": "knx"}]',
    "a text": '"knx"',
    "nothing": "null",
    "no type": '{"loaded": true}',
}


@pytest.mark.parametrize("strange", _STRANGE.values(), ids=_STRANGE.keys())
def test_a_strange_message_is_dropped_and_the_link_stays(
    server: Server, strange: str | bytes
) -> None:
    integration = Integration(server)
    integration.send_raw(strange)
    integration.send({"type": "knx", "loaded": True})
    assert _wait_for(server.link) == [{"type": "knx", "loaded": True}]
    assert server.link.connected
    assert integration.waiting() == []
    integration.close()


def test_half_a_character_does_not_reach_the_editor(server: Server) -> None:
    """JSON can name half of a character of two halves. No window can show such a text."""
    integration = Integration(server)
    integration.send_raw(
        r'{"type": "usage", "name": "Lamp \ud83d", "\udca1": "\ud83d\udca1"}'
    )
    (message,) = _wait_for(server.link)
    assert message == {
        "type": "usage",
        "name": "Lamp ?",
        "?": "\N{ELECTRIC LIGHT BULB}",
    }
    integration.close()


def test_a_message_that_is_too_large_ends_only_this_connection(server: Server) -> None:
    integration = Integration(server)
    # Closed while sending, or after it.
    with pytest.raises((ConnectionClosed, OSError)):
        integration.send({"type": "values", "telegrams": "x" * (17 * 1024 * 1024)})
        integration.take()
    wait_until(lambda: not server.link.connected, "the end of the connection")
    assert server.link.receive() == []
    again = Integration(server)
    again.send({"type": "knx"})
    assert _wait_for(server.link) == [{"type": "knx"}]
    again.close()


def test_messages_arrive_in_their_order_and_once(server: Server) -> None:
    integration = Integration(server)
    sent = [{"type": "telegram", "number": n} for n in range(200)]
    integration.send(*sent)
    received: list[dict[str, Any]] = []

    def all_here() -> bool:
        received.extend(server.link.receive())
        return len(received) >= len(sent)

    wait_until(all_here, "the messages")
    assert received == sent
    for message in sent:
        assert server.link.send(message)
    assert integration.waiting() == sent
    integration.close()


@pytest.mark.parametrize(
    "value", [object(), {(1, 2): 3}], ids=["not JSON", "a key that is not JSON"]
)
def test_a_request_that_cannot_be_written_is_answered_with_the_reason(
    server: Server, value: object
) -> None:
    integration = Integration(server)
    assert server.link.send({"type": "set_project", "id": 7, "project": value})
    (answer,) = _wait_for(server.link)
    assert (answer["type"], answer["id"]) == ("result", 7)
    assert answer["error"]
    # Without a request waiting for it, there is nobody to tell.
    assert server.link.send({"type": "group_send", "address": value})
    # The link goes on.
    assert integration.waiting() == []
    assert server.link.receive() == []
    integration.close()


# --- the connection ends ----------------------------------------------------------------


@pytest.mark.parametrize("end", [Integration.close, Integration.cut])
def test_a_connection_that_ends_is_noticed_and_can_come_back(
    server: Server, end: Callable[[Integration], None]
) -> None:
    integration = Integration(server)
    generation = server.link.generation
    server.hub.wake.clear()
    end(integration)
    wait_until(lambda: not server.link.connected, "the end of the connection")
    assert server.hub.wake.wait(20)
    assert server.link.generation == generation + 1
    assert not server.link.send({"type": "group_send"})
    again = Integration(server)
    assert server.link.connected
    # What could not be sent does not come later.
    assert again.waiting() == []
    again.close()


class _Peer:
    """A connection whose every step the test decides."""

    def __init__(self) -> None:
        self.arriving: asyncio.Queue[MutableMapping[str, Any]] = asyncio.Queue()
        self.arriving.put_nowait({"type": "websocket.connect"})
        self.sent: list[dict[str, Any]] = []
        self.closing = asyncio.Event()
        # The peer takes nothing any more: "fails" at once, or "hangs".
        self.gone = ""
        self.socket = WebSocket(
            {"type": "websocket", "headers": []}, self.arriving.get, self._send
        )

    async def _send(self, message: MutableMapping[str, Any]) -> None:
        if message["type"] == "websocket.accept":
            return
        if message["type"] == "websocket.close":
            self.closing.set()
        if self.gone == "fails":
            raise OSError("gone")
        if self.gone == "hangs":
            await asyncio.Event().wait()
        if message["type"] == "websocket.send":
            self.sent.append(json.loads(message["text"]))

    def says(self, message: dict[str, Any]) -> None:
        self.arriving.put_nowait(
            {"type": "websocket.receive", "text": json.dumps(message)}
        )

    async def connect(self, link: HostLink) -> asyncio.Task[None]:
        await self.socket.accept()
        return asyncio.create_task(link.serve(self.socket, {"type": "hello"}))


async def _until(done: Callable[[], object]) -> None:
    async with asyncio.timeout(20):
        while not done():
            await asyncio.sleep(0.001)


async def test_a_peer_that_takes_nothing_any_more_is_not_connected() -> None:
    """A failed send ends the connection, though nothing told that the peer is gone."""
    woken = threading.Event()
    link = HostLink(woken.set)
    peer = _Peer()
    served = await peer.connect(link)
    await _until(lambda: peer.sent)
    woken.clear()
    peer.gone = "fails"
    assert link.send({"type": "set_project", "id": 1})
    await _until(served.done)
    assert served.exception() is None
    assert not link.connected
    assert not link.send({"type": "set_project", "id": 2})
    assert woken.is_set()


async def test_a_dead_peer_does_not_hold_up_the_one_that_replaces_it() -> None:
    link = HostLink()
    old, new = _Peer(), _Peer()
    old_served = await old.connect(link)
    await _until(lambda: old.sent)
    old.gone = "hangs"
    new_served = await new.connect(link)
    await _until(lambda: new.sent)
    assert old.closing.is_set()
    new.says({"type": "knx"})
    await _until(lambda: link.receive() == [{"type": "knx"}])
    for served in (old_served, new_served):
        served.cancel()
    await asyncio.gather(old_served, new_served, return_exceptions=True)
    assert not link.connected


async def test_a_replaced_peer_is_not_listened_to() -> None:
    link = HostLink()
    old, new = _Peer(), _Peer()
    old_served = await old.connect(link)
    await _until(lambda: old.sent)
    old.says({"type": "knx", "project": "old, not read yet"})
    await _until(lambda: link._inbox)  # pyright: ignore[reportPrivateUsage]
    new_served = await new.connect(link)
    await _until(lambda: new.sent)
    # Still on its way when it was replaced.
    old.says({"type": "knx", "project": "old"})
    await _until(lambda: old.arriving.empty())
    new.says({"type": "knx", "project": "new"})
    received: list[dict[str, Any]] = []
    await _until(lambda: received.extend(link.receive()) or received)
    assert received == [{"type": "knx", "project": "new"}]

    # Its end is not the end of the new one, and it gets nothing of what is sent now.
    generation = link.generation
    old.arriving.put_nowait({"type": "websocket.disconnect", "code": 1005})
    await _until(old_served.done)
    assert link.connected and link.generation == generation
    assert link.send({"type": "group_send"})
    await _until(lambda: new.sent[1:])
    assert new.sent[1:] == [{"type": "group_send"}]
    assert old.sent == [{"type": "hello"}]
    new.arriving.put_nowait({"type": "websocket.disconnect", "code": 1005})
    await _until(new_served.done)
    assert not link.connected


async def test_the_messages_of_a_new_peer_wait_until_it_is_known() -> None:
    """A peer that connects between the look at the generation and the reading of its messages:
    they are not taken for those of the one before."""
    link = HostLink()
    peer = _Peer()
    known = link.generation
    served = await peer.connect(link)
    peer.says({"type": "knx"})
    await _until(lambda: link._inbox)  # pyright: ignore[reportPrivateUsage]
    assert link.receive(known) == []
    assert link.receive(link.generation) == [{"type": "knx"}]
    served.cancel()
    await asyncio.gather(served, return_exceptions=True)


def test_nothing_is_sent_once_the_server_has_ended() -> None:
    link = HostLink()
    loop = asyncio.new_event_loop()
    loop.close()
    # The server's loop ended before it could tell that the peer is gone.
    private = cast("Any", link)
    private._socket, private._loop, private._outbox = object(), loop, asyncio.Queue()
    assert not link.send({"type": "group_send"})


# --- signing in -------------------------------------------------------------------------


def _refused(server: Server, cookie: str | None, **headers: str) -> bytes:
    """The answer to a connection that is refused."""
    if cookie is not None:
        headers["Cookie"] = f"{COOKIE}={cookie}"
    with pytest.raises(InvalidStatus) as refused:
        connect(
            f"ws://127.0.0.1:{server.port}/host",
            additional_headers=headers,
            open_timeout=20,
            proxy=None,
        )
    response = refused.value.response
    assert response.status_code == 403
    return response.serialize() + bytes(response.body or b"")


def test_a_refused_connection_is_told_nothing_and_changes_nothing(
    server: Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server_module, "_LOGIN_DELAY", 0.0)
    integration = Integration(server)
    generation = server.link.generation
    # The editor started again: the sign-in at the one before does not count any more.
    earlier = Server(tmp_path / "earlier").sign_in()
    valid = server.sign_in()
    assert earlier is not None and valid is not None
    assert server.sign_in("wrong") is None
    answers = [
        _refused(server, None),
        _refused(server, ""),
        _refused(server, "made-up"),
        _refused(server, PASSWORD),
        _refused(server, earlier),
        _refused(server, valid[:-1]),
        _refused(server, valid, Origin=f"http://127.0.0.1:{server.port}"),
    ]
    for answer in answers:
        for told in (__version__, "xknxproject", "hello", valid):
            assert told.encode() not in answer
    # The integration does not notice them.
    assert server.link.generation == generation
    assert integration.waiting() == []
    integration.close()


@pytest.mark.parametrize(
    "extra",
    [
        {"origin": "null"},
        {"origin": ""},
        {"origin": "https://other.example"},
        {"host": "other.example"},
    ],
    ids=["null-origin", "empty-origin", "foreign-origin", "foreign-host"],
)
def test_a_refused_header_leaves_the_integration_connected(
    hub: WebHub, extra: dict[str, str]
) -> None:
    with TestClient(hub.app(), base_url="http://127.0.0.1") as client:
        headers = _sign_in(client)
        with client.websocket_connect("/host", headers=headers) as peer:
            peer.receive_json()
            generation = hub.host_link.generation
            with (
                pytest.raises(WebSocketDisconnect) as closed,
                client.websocket_connect("/host", headers=headers | extra),
            ):
                pass
            assert closed.value.code == 4403
            assert hub.host_link.generation == generation
            peer.send_json({"type": "knx"})
            assert _wait_for(hub.host_link) == [{"type": "knx"}]


def test_only_the_proxy_can_connect_even_with_a_forwarded_address(
    tmp_path: Path,
) -> None:
    proxy = "192.0.2.1"
    server = Server(tmp_path / "web", local_only=False, proxy_ips=frozenset({proxy}))
    with TestClient(server.hub.app(), client=(proxy, 40000)) as client:
        headers = _sign_in(client)
        with client.websocket_connect("/host", headers=headers) as peer:
            assert peer.receive_json()["type"] == "hello"
            generation = server.link.generation
            # Go through the real server, which sees 127.0.0.1 as the peer.
            _refused(server, client.cookies[COOKIE], **{"X-Forwarded-For": proxy})
            assert server.link.generation == generation
            peer.send_json({"type": "knx"})
            assert _wait_for(server.link) == [{"type": "knx"}]


def test_a_peer_that_does_not_answer_pings_is_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server_module, "_PING_SECONDS", 0.5)
    server = Server(tmp_path / "web")
    session = server.sign_in()
    assert session is not None
    with create_connection(("127.0.0.1", server.port), timeout=5) as sock:
        sock.sendall(
            b"GET /host HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\n"
            b"Connection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
            b"Sec-WebSocket-Key: AAAAAAAAAAAAAAAAAAAAAA==\r\n"
            + f"Cookie: {COOKIE}={session}\r\n\r\n".encode()
        )
        wait_until(lambda: server.link.connected, "the host connection")
        wait_until(lambda: not server.link.connected, "the ping timeout")


def test_the_https_session_cookie_is_secure_for_thirty_days(hub: WebHub) -> None:
    with TestClient(hub.app(), base_url="https://127.0.0.1") as client:
        response = client.post(
            "/login", data={"password": _PASSWORD}, follow_redirects=False
        )
        assert response.status_code == 303
        cookie = SimpleCookie(response.headers["set-cookie"])[COOKIE]
        assert cookie["secure"]
        assert cookie["max-age"] == str(30 * 24 * 3600)


def test_only_the_proxy_in_front_is_let_in(tmp_path: Path) -> None:
    server = Server(
        tmp_path / "web", local_only=False, proxy_ips=frozenset({"192.0.2.1"})
    )
    assert server.sign_in() is None
    server.hub._signed_in.add("session")  # pyright: ignore[reportPrivateUsage]
    _refused(server, "session")
    assert not server.link.connected


def test_without_a_password_nobody_can_sign_in(tmp_path: Path) -> None:
    """The integration always gives the editor one; without it, any program could connect."""
    server = Server(tmp_path / "web", password=None, local_only=False)
    _refused(server, None)
    _refused(server, "made-up")
    assert not server.link.connected


def test_two_hubs_keep_their_peers_and_wakeups_separate(
    hub: WebHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from editor_gui import web
    from editor_gui.plugins.home_assistant.plugin import active_host_link

    other = WebHub(tmp_path / "other", password=_PASSWORD)
    monkeypatch.setattr(web, "active_hub", None)
    assert active_host_link() is None
    with (
        TestClient(hub.app(), base_url="http://127.0.0.1") as a,
        TestClient(other.app(), base_url="http://127.0.0.1") as b,
        a.websocket_connect("/host", headers=_sign_in(a)) as first,
        b.websocket_connect("/host", headers=_sign_in(b)) as second,
    ):
        assert first.receive_json()["type"] == second.receive_json()["type"] == "hello"
        hub.wake.clear()
        other.wake.clear()
        first.send_json({"type": "knx", "id": 1})
        assert hub.wake.wait(5)
        assert not other.wake.is_set()
        assert other.host_link.receive() == []
        second.send_json({"type": "knx", "id": 2})
        assert other.wake.wait(5)
        for index, (current, peer) in enumerate(((hub, first), (other, second)), 1):
            web.active_hub = current
            link = active_host_link()
            assert link is current.host_link
            assert link.receive() == [{"type": "knx", "id": index}]
            assert link.send({"type": "set_project", "id": index})
            assert peer.receive_json() == {"type": "set_project", "id": index}
        web.active_hub = server_module.WebHub(tmp_path)
        assert active_host_link() is None
        web.active_hub = None
        assert active_host_link() is None


def test_the_link_exists_before_start_even_when_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from imgui_bundle import hello_imgui

    from editor_gui import web
    from editor_gui.app.integrations import program_sockets
    from editor_gui.plugins.home_assistant.plugin import active_host_link
    from editor_gui.widgets import dialog

    host.set_current(HostOptions())
    monkeypatch.setattr(web, "active_hub", None)
    monkeypatch.setattr(web, "page_url", "")
    monkeypatch.setattr(dialog, "nested_content", None)
    monkeypatch.setattr("signal.signal", lambda *_: None)
    monkeypatch.setenv("XKNX_WEB_PASSWORD", _PASSWORD)
    links: list[HostLink] = []

    def start(hub: server_module.WebHub, sock: Any, **kwargs: Any) -> None:
        sock.close()
        link = active_host_link()
        assert link is not None
        links.append(link)
        with TestClient(hub.app(), base_url="http://127.0.0.1") as client:
            headers = _sign_in(client)
            with (
                pytest.raises(WebSocketDisconnect) as refused,
                client.websocket_connect("/host", headers=headers),
            ):
                pytest.fail("accepted while disabled")
            assert refused.value.code == 4403
            host.set_current(HostOptions(home_assistant=True))
            with client.websocket_connect("/host", headers=headers) as peer:
                assert peer.receive_json()["type"] == "hello"
                assert link.connected

    monkeypatch.setattr(server_module.WebHub, "start", start)
    web.enable_web_mode(
        hello_imgui.RunnerParams(),
        web.WebOptions(files=str(tmp_path), port=0, open_browser=False, tray=False),
        program_sockets(),
    )
    assert links == [active_host_link()]
