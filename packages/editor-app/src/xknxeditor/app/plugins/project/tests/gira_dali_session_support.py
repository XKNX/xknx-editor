"""A user interface without windows for the DALI (Gira) tab, on a real project."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from xknxeditor.app.plugins.project.gira_dali.session import (
    GiraDaliSession,
    GiraDaliSessions,
    Typing,
)
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
from xknxeditor.app.plugins.project.tests.gira_dali_window import Gateway as Bus
from xknxeditor.app.tests.gira_commissioning_support import Gateway


@dataclass
class Queued:
    """What a session gave to the queue."""

    device: Any
    op: Any
    text: str
    ended: Callable[[], None]
    writes: bool
    item: QueueItem


class Desk:
    """The sessions of one user interface. What they queue waits until a test ends it."""

    def __init__(self, gateway: Gateway) -> None:
        self.gateway = gateway
        self.bus = Bus()
        self.connected = True
        self.queued: list[Queued] = []
        self.sessions = GiraDaliSessions(
            self.queue, gateway.project, lambda: self.connected
        )

    def queue(
        self, device: Any, op: Any, text: str, ended: Callable[[], None], writes: bool
    ) -> QueueItem:
        item = QueueItem(device.node_id, device.individual_address, device.name, None)
        self.queued.append(Queued(device, op, text, ended, writes, item))
        return item

    @property
    def session(self) -> GiraDaliSession:
        """The session of the gateway as it is now in the project."""
        return self.sessions.of(self.gateway.device)

    def tick(self, *, shown: bool = True, typing: Typing = None) -> None:
        self.sessions.identify_shown(
            {self.session: typing} if shown else {}, connected=self.connected
        )

    def run(self) -> Queued:
        """Run the only operation that waits on the bus, and end it."""
        (queued,) = self.queued
        self.queued.clear()
        asyncio.run(queued.op(self.bus))
        queued.ended()
        queued.item.state = OperationState.FINISHED
        return queued

    def end(self, state: OperationState, message: str) -> None:
        """End the only operation that waits without running it."""
        (queued,) = self.queued
        self.queued.clear()
        queued.ended()
        queued.item.state, queued.item.message = state, message

    def scan(self) -> None:
        self.session.commission("scan")
        self.run()

    def sent(self) -> list[tuple[int, int, bool]]:
        """The function, lamp or sensor and whether it was started, of each identification
        since the last time."""
        sent = [
            (data[0], int.from_bytes(data[1:-1], "big").bit_length() - 1, data[-1])
            for _, data in self.bus.sent
        ]
        self.bus.sent.clear()
        return [(function, number, bool(on)) for function, number, on in sent]
