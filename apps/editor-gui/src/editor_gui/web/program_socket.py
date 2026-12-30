"""Websockets for programs that sign in to the editor."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from starlette.websockets import WebSocket


@dataclass(frozen=True)
class ProgramSocket:
    path: str
    enabled: Callable[[], bool]
    serve: Callable[[WebSocket], Awaitable[None]]


type SocketFactory = Callable[[Callable[[], None]], ProgramSocket]
