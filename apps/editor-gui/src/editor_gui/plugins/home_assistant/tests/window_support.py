from __future__ import annotations

import threading
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui import host
from editor_gui.host import HostOptions
from editor_gui.plugins.home_assistant.plugin import HomeAssistantPlugin
from editor_gui.plugins.home_assistant.tests.screen import Screen
from xknxeditor.app import settings as app_settings
from xknxeditor.app.integrations.home_assistant.service import (
    CREATED_BY,
    HomeAssistantService,
)
from xknxeditor.app.integrations.home_assistant.tests.service_support import _Link  # pyright: ignore[reportPrivateUsage]
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.project_model import BuiltProjectModel
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.service import SpaceInfo

_OTHER = {"name": "Old House", "guid": "other", "tool_version": "Other Tool 6.3"}


class _Key(str):
    """The key of a space in Home Assistant, with its row number in the project."""

    __slots__ = ("space_id",)
    space_id: int


class _Env:
    """The editor inside Home Assistant with an open project."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
        monkeypatch.setattr(app_settings, "config_dir", lambda: folder)
        self.link = _Link()
        self.project = ProjectService(CatalogService(folder / "c.xknxcatalog"))
        self.project.set_logger(Logger(LogService(), "project"))
        self.project.new(folder / "p.xknx")
        self.told: list[str] = []
        self.connection = SimpleNamespace(xknx=None)
        api = SimpleNamespace(
            project=self.project,
            log=LogService(),
            notify=self.told.append,
            connection=self.connection,
        )
        # Built at once, and without the devices' programs.
        self.service = HomeAssistantService(
            self.project,
            lambda: cast("Any", self.link),
            start_worker=lambda run: run(),
            capture=lambda _project: self._build,
        )
        self.plugin = HomeAssistantPlugin(cast("Any", api), self.service)
        self.screen = Screen(monkeypatch, self.plugin)
        guid = self.service.project_guid()
        assert guid is not None
        self.guid = guid

    def _build(self, _cancel: threading.Event) -> BuiltProjectModel:
        return BuiltProjectModel({"info": {"guid": self.guid}, "devices": {}}, {})

    # --- the integration ---

    def report(self, kind: str, **fields: Any) -> None:
        self.link.inbox.append({"type": kind, **fields})
        self.screen.frames()

    def connect(
        self, *, loaded: bool = True, held: str | None = "ours", **fields: Any
    ) -> None:
        """The integration reports the KNX integration, which holds this project (``ours``),
        ``other``, or none. Automatic updates are off, so only what the user asks for is sent."""
        self.service.set_auto_update(False)
        ours = {"name": "House", "guid": self.guid, "created_by": CREATED_BY}
        project = {"ours": ours, "other": _OTHER, None: None}[held]
        self.report("knx", loaded=loaded, project=project, **fields)

    @property
    def sent(self) -> list[dict[str, Any]]:
        """What was sent to Home Assistant; asking whether it takes an entity changes nothing
        there."""
        return [m for m in self.link.sent if m["type"] != "check_entities"]

    def answer(self, **fields: Any) -> None:
        self.report("result", id=self.link.sent[-1]["id"], **fields)

    def lose_connection(self) -> None:
        self.link.connected = False
        self.link.generation += 1
        self.screen.frames(2)

    def reconnect(self) -> None:
        self.link.connected = True
        self.link.generation += 1
        self.connect()

    # --- the project ---

    @property
    def building(self) -> int:
        return self.project.get_space_tree()[0].id

    def space(self, space_type: str, name: str, parent: int | None = None) -> str:
        """A new space; returns its key in Home Assistant."""
        sid = self.project.create_space(parent or self.building, space_type, name)
        assert sid is not None
        space = self.project.find_space(sid)
        assert space is not None
        key = _Key(f"{self.guid}:p{space.puid}")
        key.space_id = sid
        return key

    def light(self, room: str, name: str, raw: int) -> str:
        """A new switchable light switched with ``raw``; returns its key in Home Assistant."""
        ga = self.project.create_group_address_value(raw, name)
        function = self.project.create_function(_id(room), "FT-1", name)
        assert ga is not None and function is not None
        self.project.add_function_group_address(function, ga, "SwitchOnOff")
        return f"{self.guid}:function:{function}"

    def spaces(self) -> list[tuple[str, str, str]]:
        """(parent, type, name) of every space."""
        found: list[tuple[str, str, str]] = []

        def walk(spaces: list[SpaceInfo], parent: str) -> None:
            for space in spaces:
                found.append((parent, space.space_type, space.name))
                walk(space.children, space.name)

        walk(self.project.get_space_tree(), "")
        return found

    def addresses(self) -> list[tuple[int, str, str | None]]:
        return [(g.raw, g.name, g.datapoint_type) for g in self.project.group_addresses]

    def shows(self, text: str) -> bool:
        self.screen.frames()
        return text in self.screen.texts


def _id(key: str) -> int:
    if isinstance(key, _Key):
        return key.space_id
    return int(key.rpartition(":")[2])


@contextmanager
def window_env(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[_Env]:
    """The editor inside Home Assistant with the menu and the windows drawn headless."""
    host.set_current(HostOptions(home_assistant=True))
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 1000)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    env = _Env(monkeypatch, folder)
    yield env
    env.project.close()
    imgui.destroy_context(ctx)
    host.set_current(HostOptions())


def _applied(message: dict[str, Any]) -> set[str]:
    assert message["type"] == "apply_areas"
    return {entry["key"] for entry in (*message["floors"], *message["areas"])}
