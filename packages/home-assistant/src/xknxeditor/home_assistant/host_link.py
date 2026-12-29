"""The link to the program that started the editor: Home Assistant's integration.

The integration signs in like its proxy does (``/login``) and opens the websocket ``/host``. Both
sides send JSON objects with a ``type``; one peer at a time (a new one replaces the old). Messages:

- integration → editor
  - ``{"type": "hello", "protocol": 1, "integration": "<version>", "home_assistant": "<version>",
    "xknxproject": "<version>" | None}``; ``xknxproject``: the version Home Assistant has
    installed (e.g. "3.12.0"), whose format the project is sent in, stamped with it; None when
    Home Assistant cannot tell, missing from an older integration (both: the editor's own
    format and version). One the editor cannot write data for (not in its
    ``xknxproject_versions``): no ``set_project``.
  - ``{"type": "knx", "loaded": bool, "project": {name, guid, tool_version, created_by,
    last_modified} | None, "function_suggestions": bool, ...}``: the state of Home Assistant's
    KNX integration and the project it holds, at the start and whenever it changes;
    ``function_suggestions``: whether it suggests entities for building functions (missing
    from an older integration).
  - ``{"type": "result", "id": int, "error": str | None}``: the answer to a request of the editor;
    after a ``set_project`` the ``knx`` message with the new project comes first.
- editor → integration
  - ``{"type": "hello", "protocol": 1, "editor": "<version>", "xknxproject_versions":
    ["3.9", ...]}``; ``xknxproject_versions``: the major.minor versions of xknxproject the
    editor writes project data for (missing from an older editor).
  - ``{"type": "set_project", "id": int, "project": {...}}``: the project, in xknxproject's
    ``KNXProject`` format of Home Assistant's version, becomes the KNX integration's project.
  - ``{"type": "function_suggestions", "id": int}``: the KNX integration's entity suggestions
    for the building functions of the project it holds; the ``result`` has ``suggestions`` (as
    its ``knx/get_entity_suggestions`` gives those of the source ``fn``) and ``hints``.

Messages from the peer are collected for the GUI thread (:meth:`HostLink.receive`); the GUI thread
sends from its own thread (:meth:`HostLink.send`), serialized off the GUI thread.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading
from collections import deque
from collections.abc import Callable
from typing import Any, cast

from starlette.websockets import WebSocket

# Host diagnostics belong in the app log, outside the Logger panel.
logger = logging.getLogger("xknxeditor.app.home_assistant.host_link")

PROTOCOL = 1
# Closes the connection a new peer replaces.
_CLOSE_REPLACED = 4409


async def _close(socket: WebSocket, code: int) -> None:
    # Closed already, or gone.
    with contextlib.suppress(Exception):
        await socket.close(code=code)


class HostLink:
    """The integration's connection: messages both ways, one peer at a time."""

    def __init__(self, wake: Callable[[], None] | None = None) -> None:
        # Wakes an idle GUI thread when a message arrives.
        self._wake = wake
        self._lock = threading.Lock()
        self._inbox: deque[dict[str, Any]] = deque()
        self._socket: WebSocket | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._outbox: asyncio.Queue[dict[str, Any]] | None = None
        # The replaced peers whose connections are being closed.
        self._closing: set[asyncio.Task[None]] = set()
        # Increases with every new peer, so its state can be asked for again.
        self.generation = 0

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._socket is not None

    def receive(self, generation: int | None = None) -> list[dict[str, Any]]:
        """The messages that arrived since the last call (GUI thread). With ``generation``, none
        (they wait) while the peer is another one than that."""
        with self._lock:
            if generation is not None and generation != self.generation:
                return []
            messages = list(self._inbox)
            self._inbox.clear()
        return messages

    def send(self, message: dict[str, Any]) -> bool:
        """Send ``message`` (from any thread); False without a peer. The message is serialized on
        the server's thread, so it must not change after the call. One that cannot be serialized
        is answered with a ``result`` that says why."""
        with self._lock:
            loop, outbox = self._loop, self._outbox
            if self._socket is None or loop is None or outbox is None:
                return False
        try:
            loop.call_soon_threadsafe(outbox.put_nowait, message)
        except RuntimeError:  # the server has ended
            return False
        return True

    async def serve(self, socket: WebSocket, hello: dict[str, Any]) -> None:
        """Talk to ``socket`` (accepted) until it closes, a send fails or a new peer replaces
        it; ``hello`` is sent first."""
        outbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        with self._lock:
            previous = self._socket
            self._socket, self._loop, self._outbox = (
                socket,
                asyncio.get_running_loop(),
                outbox,
            )
            self.generation += 1
            self._inbox.clear()
        if previous is not None:
            # On its own: a dead peer may take long to close.
            closing = asyncio.create_task(_close(previous, _CLOSE_REPLACED))
            self._closing.add(closing)
            closing.add_done_callback(self._closing.discard)
            self._notify()
        logger.info("host link connected")
        outbox.put_nowait(hello)
        talking = (
            asyncio.create_task(self._send(socket, outbox)),
            asyncio.create_task(self._listen(socket)),
        )
        try:
            await asyncio.wait(talking, return_when=asyncio.FIRST_COMPLETED)
        finally:
            # First of all: nobody waits for this peer any more.
            with self._lock:
                if self._socket is socket:
                    self._socket = self._loop = self._outbox = None
                    self.generation += 1
            logger.info("host link closed")
            self._notify()
            for task in talking:
                task.cancel()
            await asyncio.wait(talking)
            for task in talking:
                if not task.cancelled() and (failed := task.exception()) is not None:
                    # The peer is gone, noticed by a send.
                    logger.debug("host link failed: %s", type(failed).__name__)

    async def _send(
        self, socket: WebSocket, outbox: asyncio.Queue[dict[str, Any]]
    ) -> None:
        while True:
            message = await outbox.get()
            try:
                # A project is megabytes of JSON: not on the server's loop.
                text = await asyncio.to_thread(
                    json.dumps, message, separators=(",", ":")
                )
            except (TypeError, ValueError, RuntimeError) as exc:
                logger.warning("a message to the host cannot be written: %s", exc)
                if "id" in message:
                    error = str(exc) or type(exc).__name__
                    self._take(
                        socket, {"type": "result", "id": message["id"], "error": error}
                    )
                continue
            await socket.send_text(text)

    async def _listen(self, socket: WebSocket) -> None:
        while (message := await socket.receive())["type"] != "websocket.disconnect":
            # A binary message is not one of the link's.
            if isinstance(text := message.get("text"), str):
                self._received(socket, text)

    def _received(self, socket: WebSocket, text: str) -> None:
        try:
            message: object = json.loads(text)
            if "\\ud" in text or "\\uD" in text:
                # JSON can name half of a surrogate pair, a text no window can show.
                whole = json.dumps(message, ensure_ascii=False).encode(
                    "utf-8", "replace"
                )
                message = json.loads(whole)
        except (ValueError, RecursionError):
            return
        if isinstance(message, dict) and "type" in message:
            self._take(socket, cast("dict[str, Any]", message))

    def _take(self, socket: WebSocket, message: dict[str, Any]) -> None:
        """Hand a message of ``socket`` on, unless another peer replaced it."""
        with self._lock:
            if self._socket is not socket:
                return
            self._inbox.append(message)
        self._notify()

    def _notify(self) -> None:
        if self._wake is not None:
            self._wake()
