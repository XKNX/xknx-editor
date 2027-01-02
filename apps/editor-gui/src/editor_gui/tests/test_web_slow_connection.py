"""Tests of the browser UI over a slow connection: the page confirms the frames it has taken, and the
server holds the next one back while too many are on the way."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from editor_gui.tests.web_support import (
    _body,
    _chromium,
    _is_event,
    _receive_until,
    _serve,
    _ws,
)
from editor_gui.web import frames, server
from editor_gui.web.server import WebHub
from xknxeditor.app.tests.waiting import wait_until

_GOT = '[{"t":"got"}]'


@pytest.fixture
def hub(tmp_path: Path) -> WebHub:
    return WebHub(tmp_path / "files")


@pytest.fixture
def client(hub: WebHub) -> Iterator[TestClient]:
    with TestClient(hub.app(), base_url="http://localhost") as client:
        yield client


def _numbered(number: int) -> frames.Frame:
    """An empty frame that tells its number (as its width)."""
    header = frames._FRAME_HEADER.pack(1, 2, 0, 0, 0, number, 100, 0)
    return frames.Frame(header, ())


def _numbers(messages: list[bytes]) -> list[int]:
    return [
        int(frames._FRAME_HEADER.unpack(_body(m)[1])[5])
        for m in messages
        if m[0] == frames.KIND_FRAME
    ]


def _settle(page: Any) -> list[bytes]:
    """All the server sends to this page for what happened so far."""
    messages: list[bytes] = []
    # What goes along with the first answer comes before the second one.
    for _ in range(2):
        page.send_text('[{"t":"ping"}]')
        messages += _receive_until(page, _is_event("alive"), 1000)
    return messages


def _publish(hub: WebHub, page: Any, numbers: range) -> list[int]:
    """Publish these frames one after the other: the ones this page gets."""
    got: list[int] = []
    for number in numbers:
        hub.publish([], _numbered(number))
        got += _numbers(_settle(page))
    return got


def test_a_page_that_confirms_nothing_gets_only_a_few_frames(
    hub: WebHub, client: TestClient
) -> None:
    with _ws(client) as page:
        _settle(page)
        assert _publish(hub, page, range(1, 101)) == [1, 2, 3, 4]


def test_a_confirmation_brings_the_newest_frame_only(
    hub: WebHub, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A slow test must not count as a long way that takes more frames.
    monkeypatch.setattr(server, "_MAX_FRAMES_ON_THE_WAY", 4)
    with _ws(client) as page:
        _settle(page)
        _publish(hub, page, range(1, 101))
        # The app draws nothing new from here on.
        page.send_text(_GOT)
        assert _numbers(_settle(page)) == [100]
        for _ in range(4):
            page.send_text(_GOT)
        assert _numbers(_settle(page)) == []
        # Every place is free again, and none more: a confirmation too many counts for nothing.
        page.send_text(_GOT)
        assert _publish(hub, page, range(101, 111)) == [101, 102, 103, 104]


def test_everything_else_arrives_in_order_while_frames_are_held_back(
    hub: WebHub, client: TestClient
) -> None:
    textures = [
        frames.message(frames.KIND_TEXTURE, number.to_bytes(4, "little"))
        for number in range(100)
    ]
    with _ws(client) as page:
        _settle(page)
        got: list[bytes] = []
        for number, texture in enumerate(textures):
            hub.publish([texture], _numbered(number + 1))
            got += _settle(page)
        hub.publish_clipboard("copied")
        got += _settle(page)
        assert [m for m in got if m[0] == frames.KIND_TEXTURE] == textures
        assert [_body(m)[1] for m in got if m[0] == frames.KIND_CLIPBOARD] == [
            b"copied"
        ]
        assert _numbers(got) == [1, 2, 3, 4]


def test_slow_page_gets_latest_pixels_and_ordered_resize(
    hub: WebHub, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_TEXTURE_FLIGHT", 1)
    monkeypatch.setattr(server, "_TEXTURE_BYTES", 40)
    ack = '[{"t":"texture"}]'
    with _ws(client) as page:
        _settle(page)
        browser = hub._controller
        assert browser is not None
        texture, create = hub.textures.create(8, 1, bytes(32))
        hub.publish([create], _numbered(1))
        assert create in _settle(page)
        assert not hub.texture_displayed(texture)
        page.send_text(_GOT)
        _settle(page)
        assert hub.texture_displayed(texture)
        for i in range(200):
            update = hub.textures.update(texture, (i % 8, 0, 1, 1), bytes([i]) * 4)
            hub.publish([update], None)
        hub.publish([], _numbered(2))
        assert _numbers(
            _receive_until(page, lambda msg: msg[0] == frames.KIND_FRAME)
        ) == [2]
        assert browser.pending_bytes <= server._TEXTURE_BYTES
        assert browser.textures == {texture: None}
        assert len(browser.sending) == 1
        page.send_text(ack)
        latest = page.receive_bytes()
        assert latest == hub.textures.replacement(texture)
        assert _body(latest)[1][32:] == b"".join(
            bytes([n]) * 4 for n in range(192, 200)
        )
        for _ in range(50):
            transient, msg = hub.textures.create(4, 1, bytes(16))
            hub.publish([msg, hub.textures.destroy(transient)], None)
        destroy = hub.textures.destroy(texture)
        fresh, msg = hub.textures.create(16, 1, bytes(range(64)))
        hub.publish([destroy, msg], _numbered(3))
        page.send_text(ack)
        assert page.receive_bytes() == destroy
        assert not hub.texture_displayed(texture)
        page.send_text(ack)
        assert page.receive_bytes() == msg
        assert not hub.texture_displayed(fresh)
        assert _numbers([page.receive_bytes()]) == [3]
        page.send_text(ack)
        page.send_text(_GOT)
        _settle(page)
        assert not hub.texture_displayed(fresh)
        page.send_text(_GOT)
        _settle(page)
        assert hub.texture_displayed(fresh)


def test_a_confirmation_is_no_input(hub: WebHub, client: TestClient) -> None:
    with _ws(client) as controlling, _ws(client) as watching:
        for page in (controlling, watching):
            _settle(page)
        _publish(hub, controlling, range(1, 3))
        hub.take_input()
        hub.wake.clear()
        before = (
            hub.last_input,
            hub._controller,
            hub._controller_active,
            hub._controller_page,
        )
        for page in (controlling, watching):
            page.send_text(_GOT)
            _settle(page)
        assert (
            hub.last_input,
            hub._controller,
            hub._controller_active,
            hub._controller_page,
        ) == before
        assert not hub.wake.is_set()
        assert hub.take_input() == []


def test_a_new_connection_starts_anew(hub: WebHub, client: TestClient) -> None:
    with _ws(client) as old:
        _settle(old)
        _publish(hub, old, range(1, 11))
        with _ws(client) as new:
            # The current frame at once, though nothing new is drawn.
            assert _numbers(_settle(new)) == [10]
            for _ in range(4):
                old.send_text(_GOT)
            _settle(old)
            assert _publish(hub, new, range(11, 21)) == [11, 12, 13]


def test_a_slow_browser_does_not_hold_back_another(
    hub: WebHub, client: TestClient
) -> None:
    with _ws(client) as slow, _ws(client) as fast:
        for page in (slow, fast):
            _settle(page)
        got: list[int] = []
        for number in range(1, 21):
            hub.publish([], _numbered(number))
            got += _numbers(_settle(fast))
            fast.send_text(_GOT)
        assert got == list(range(1, 21))
        assert _numbers(_settle(slow)) == [1, 2, 3, 4]


def test_a_long_way_takes_more_frames_than_a_slow_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 100.0
    monkeypatch.setattr(server.time, "monotonic", lambda: now)
    client = server._Client(None)  # pyright: ignore[reportArgumentType]

    def sent_until_held() -> int:
        count = 0
        while client.takes_frame():
            client.on_the_way.append(now)
            count += 1
        return count

    # Nothing is known about the way yet.
    assert sent_until_held() == 4
    now += 0.1
    for _ in range(4):
        client.frame_confirmed()
    # It takes 0.1 s: as many as are sent in that time and a little more, but not without end.
    assert sent_until_held() == 30
    now += 0.15
    client.frame_confirmed()
    assert client.takes_frame()
    # The oldest should have come long ago: they pile up.
    now += 0.02
    assert not client.takes_frame()


def _confirmations(sent: list[str | bytes]) -> int:
    return sum(
        event["t"] == "got"
        for text in sent
        if isinstance(text, str)
        for event in json.loads(text)
    )


@pytest.mark.playwright
def test_the_page_confirms_every_frame_it_was_sent(hub: WebHub) -> None:
    url = _serve(hub)
    broken = [
        bytes((frames.KIND_FRAME,)) + b"not packed",
        frames.message(frames.KIND_FRAME, b"no frame"),
    ]
    with _chromium() as browser:
        page = browser.new_page()
        sent: list[str | bytes] = []
        page.on(
            "websocket",
            lambda socket: socket.on("framesent", lambda text: sent.append(text)),
        )
        # As in a tab in the background, which gets no animation frames.
        page.add_init_script("window.requestAnimationFrame = () => 0;")
        page.goto(url)
        wait_until(lambda: hub.size is not None)
        hub.publish([frames.message(frames.KIND_TEXTURE, b"no texture")], None)
        hub.publish([], _numbered(1))

        def confirmed(count: int) -> bool:
            page.wait_for_timeout(20)
            return _confirmations(sent) == count

        wait_until(lambda: confirmed(1))
        hub.publish(broken, None)
        wait_until(lambda: confirmed(3))
        # It goes on, and nothing but frames was confirmed.
        for number in range(2, 22):
            hub.publish([], _numbered(number))
            page.wait_for_timeout(20)
        wait_until(lambda: confirmed(23))


@pytest.mark.playwright
def test_a_late_confirmation_goes_to_the_connection_of_its_frame(hub: WebHub) -> None:
    url = _serve(hub)
    with _chromium() as browser:
        page = browser.new_page()
        sent: list[list[str | bytes]] = []

        def opened(socket: Any) -> None:
            texts: list[str | bytes] = []
            sent.append(texts)
            socket.on("framesent", lambda text: texts.append(text))

        page.on("websocket", opened)
        # Unpacking the frame of the first connection takes until the second one is open.
        page.add_init_script(
            """const Unpack = DecompressionStream;
            window.DecompressionStream = function (kind) {
              const stream = new Unpack(kind);
              if (!window.hold) return stream;
              window.hold = false;
              const wait = new Promise((go) => { window.go = go; });
              const slow = new TransformStream({ async transform(part, to) {
                await wait; to.enqueue(part); } });
              stream.readable.pipeTo(slow.writable);
              return { writable: stream.writable, readable: slow.readable };
            };"""
        )
        page.goto(url)
        wait_until(lambda: hub.size is not None)
        page.wait_for_timeout(200)
        page.evaluate("() => { window.hold = true; }")
        hub.publish([], _numbered(1))
        page.wait_for_function("() => window.go")
        [first] = hub._clients
        assert hub._loop is not None
        asyncio.run_coroutine_threadsafe(first.socket.close(), hub._loop).result(60)

        def connected_again() -> bool:
            page.wait_for_timeout(20)
            return len(sent) == 2 and bool(hub._clients) and hub._clients[0] != first

        wait_until(connected_again)
        [second] = hub._clients
        wait_until(lambda: len(second.on_the_way) == 1)
        page.wait_for_timeout(200)
        assert len(second.on_the_way) == 1
        page.evaluate("() => window.go()")

        def confirmed() -> bool:
            page.wait_for_timeout(20)
            return not second.on_the_way

        wait_until(confirmed)
        page.wait_for_timeout(200)
        # One frame came over each connection, and only the second one could still be told.
        assert [_confirmations(texts) for texts in sent] == [0, 1]
