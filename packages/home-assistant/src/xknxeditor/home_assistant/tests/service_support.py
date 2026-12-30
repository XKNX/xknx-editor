from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any

from xknxeditor.app.plugins.project.service import GroupAddressInfo
from xknxeditor.home_assistant.service import CREATED_BY


@dataclass
class _Meta:
    id: str = "P-0001"
    guid: str = "guid-1"
    name: str = "House"
    last_modified: str = "2026-11-06T10:00:00Z"


@dataclass
class _Project:
    is_open: bool = True
    is_untitled: bool = False
    loading: bool = False
    model_catalog_stamp: tuple[int, str] = (1, "en-US")
    io_lock: threading.RLock = field(default_factory=threading.RLock)

    def told_function_roles(self) -> dict[int, dict[int, frozenset[str]]]:
        return {}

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


class _Areas:
    """Home Assistant's floors and areas with the links to them, as its integration keeps them and
    changes them for ``apply_areas``."""

    def __init__(self) -> None:
        self.floors: dict[str, dict[str, Any]] = {}
        self.areas: dict[str, dict[str, Any]] = {}
        self.links: dict[str, str] = {}

    def report(self) -> dict[str, Any]:
        return {
            "floors": [dict(f) for f in self.floors.values()],
            "areas": [dict(a) for a in self.areas.values()],
            "links": dict(self.links),
        }

    def names(self) -> dict[str, str | None]:
        """The areas, each with the floor it is on."""
        return {
            a["name"]: self.floors[a["floor_id"]]["name"] if a["floor_id"] else None
            for a in self.areas.values()
        }

    def apply(self, message: dict[str, Any]) -> int:
        """Returns how many were created, linked or renamed."""
        changed = 0
        for floor in message["floors"]:
            new = {"level": floor["level"]}
            changed += self._take(floor, self.floors, "floor_id", new)
        for area in message["areas"]:
            floor_id = self.links.get(area["floor_key"] or "")
            new = {"floor_id": floor_id if floor_id in self.floors else None}
            changed += self._take(area, self.areas, "area_id", new)
        return changed

    def _take(
        self,
        sent: dict[str, Any],
        registry: dict[str, dict[str, Any]],
        id_key: str,
        new: dict[str, Any],
    ) -> int:
        key, name = sent["key"], sent["name"]
        if (chosen := sent.get(id_key)) in registry:
            self.links[key] = chosen
            return 1
        if (linked := registry.get(self.links.get(key, ""))) is not None:
            renamed = linked["name"] != name
            linked["name"] = name
            return int(renamed)
        for ha_id, item in registry.items():
            if item["name"].casefold() == name.casefold():
                self.links[key] = ha_id
                if new.get("floor_id") is not None and item["floor_id"] is None:
                    item.update(new)
                return 1
        # An id stays when its floor or area is renamed, so it can be in use.
        ha_id = f"{name.lower()}_{len(registry)}"
        registry[ha_id] = {id_key: ha_id, "name": name, **new}
        self.links[key] = ha_id
        return 1
