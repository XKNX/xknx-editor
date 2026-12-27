from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any

from xknxeditor.app.integrations.home_assistant.service import CREATED_BY
from xknxeditor.app.plugins.project.service import GroupAddressInfo


@dataclass
class _Meta:
    id: str = "P-0001"
    guid: str = "guid-1"
    name: str = "House"
    last_modified: str = "2026-11-06T10:00:00Z"


@dataclass
class _Project:
    is_open: bool = True
    loading: bool = False
    model_catalog_stamp: tuple[int, str] = (1, "en-US")
    io_lock: threading.RLock = field(default_factory=threading.RLock)

    def store_model_export_cache(self, _rows: object) -> None:
        pass

    generation: int = 1
    revision: int = 10
    meta: _Meta | None = field(default_factory=_Meta)
    group_addresses: list[GroupAddressInfo] = field(
        default_factory=list[GroupAddressInfo]
    )

    def get_project_metadata(self) -> _Meta | None:
        return self.meta if self.is_open else None


@dataclass
class _Link:
    connected: bool = True
    generation: int = 1
    inbox: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    sent: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])

    def receive(self, generation: int) -> list[dict[str, Any]]:
        assert generation == self.generation
        messages, self.inbox = self.inbox, []
        return messages

    def send(self, message: dict[str, Any]) -> bool:
        if not self.connected:
            return False
        self.sent.append(message)
        return True


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def _ours(guid: str = "guid-1") -> dict[str, Any]:
    return {
        "name": "House",
        "guid": guid,
        "tool_version": f"{CREATED_BY} 1.0",
        "created_by": CREATED_BY,
        "last_modified": "2026-11-06T10:00:00Z",
    }
