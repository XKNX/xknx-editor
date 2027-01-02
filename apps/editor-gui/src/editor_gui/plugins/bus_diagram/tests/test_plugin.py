"""The plugin's reads for the Links view: the group objects of a device, with their channels once
its application is loaded, cached until the project changes."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.plugins.bus_diagram import plugin as plugin_module
from editor_gui.plugins.bus_diagram.plugin import BusDiagramPlugin
from editor_gui.widgets.project_session import never_busy
from xknxeditor.app.plugins.bus_diagram.flow import GroupObject


def test_group_objects_get_their_channels_once_the_application_is_loaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = SimpleNamespace(node_id=1)
    project = SimpleNamespace(
        loading=False,
        generation=1,
        revision=1,
        download_generation=1,
        devices=[device],
        find_device_by_node_id=lambda nid: device if nid == 1 else None,
        ready=False,
        application_ready=lambda _d: project.ready,
        get_space_tree=list,
        reading=never_busy,
        is_open=True,
        take_bus_diagram_request=lambda: None,
    )
    reads: list[bool] = []

    def group_objects(
        _device: Any, with_channels: bool = True
    ) -> dict[int, GroupObject]:
        reads.append(with_channels)
        return {11: GroupObject(1, "Switch", "CH-1" if with_channels else "")}

    monkeypatch.setattr(plugin_module, "device_group_objects", group_objects)
    plugin = BusDiagramPlugin(SimpleNamespace(project=project))  # pyright: ignore[reportArgumentType]
    read = plugin._group_objects  # pyright: ignore[reportPrivateUsage]

    # Still loading: without channels, read once.
    assert read(1)[11].channel == ""
    assert read(1)[11].channel == ""
    assert reads == [False]
    # Loaded: read again with the channels, then from the cache.
    project.ready = True
    assert read(1)[11].channel == "CH-1"
    assert read(1)[11].channel == "CH-1"
    assert reads == [False, True]
    # An edit reads them again; an unknown device has none.
    project.revision = 2
    read(1)
    assert reads == [False, True, True]
    assert read(9) == {}
    # While a project loads there is nothing to read.
    project.loading = True
    assert read(1) == {}


def test_physical_view_shows_a_changed_name_and_description(tmp_path: Path) -> None:
    from editor_gui.plugins.project.tests.device_reuse_support import _project

    project, (a, _b) = _project(tmp_path)
    try:
        plugin = BusDiagramPlugin(SimpleNamespace(project=project))  # pyright: ignore[reportArgumentType]
        layout = plugin._panel._tree_layout  # pyright: ignore[reportPrivateUsage]

        def shown() -> tuple[str, bool]:
            """The device's box, and whether its tooltip has the description."""
            box = next(box for box in layout().devices if box.node_id == a)
            return box.label, "Kitchen" in box.tooltip

        assert shown() == ("1.1.1  A", False)
        project.set_device_name(a, "A", "Renamed")
        assert shown() == ("1.1.1  Renamed", False)
        project.set_device_description(a, "", "Kitchen")
        assert shown() == ("1.1.1  Renamed", True)
        assert project.undo()
        assert shown() == ("1.1.1  Renamed", False)
        assert project.undo()
        assert shown() == ("1.1.1  A", False)
        assert project.redo()
        assert shown() == ("1.1.1  Renamed", False)
        # Drawn again without a change, the boxes are not laid out again.
        assert layout() is layout()
    finally:
        project.close()
