"""Editing group addresses loads no application program of a device that keeps none of them in
its plug-in data, and still reaches those that do."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.app import plugin_params
from xknxeditor.app.device import Device
from xknxeditor.app.plugin_params import PluginMapping
from xknxeditor.app.plugin_providers import busch_jaeger_rcp, gira_lkext
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.device_snapshots_support import (
    _project,
    _service,
)
from xknxeditor.vendor.powertool.model import BLOB_NAME as _NATIVE

# The name of the plug-in data a provider keeps group addresses in.
_EMBEDDED = gira_lkext.BLOB_NAME
type _Blobs = tuple[tuple[str, ...], tuple[str, ...]]


@dataclass
class _Opened:
    """A reopened project of two devices, whose application programs are not loaded."""

    project: ProjectService
    nodes: list[int]
    address: int  # 1/1/1
    loads: list[str] = field(default_factory=list[str])

    def device(self, node_id: int) -> Device:
        device = self.project.find_device_by_node_id(node_id)
        assert device is not None
        return device

    def stored(self, node_id: int) -> bytes | None:
        return self.project.device_binary_data(self.device(node_id), _EMBEDDED)

    def main_group(self, address: str) -> int:
        return next(
            r.id for r in self.project.get_group_range_tree() if r.address == address
        )

    def middle_group(self, main: str) -> int:
        tree = self.project.get_group_range_tree()
        return next(r for r in tree if r.address == main).children[0].id


@pytest.fixture
def opened(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_Opened]:
    """``request.param``: the names of the plug-in data each of the two devices holds."""
    blobs: _Blobs = getattr(request, "param", ((), ()))
    catalog, path, nodes = _project(tmp_path)
    project = _service(catalog)
    project.open(path)
    address = project.create_group_address("1/1/1", "Light")
    assert address is not None
    assert project.create_group_address("2/2/2", "Blind") is not None
    for node_id, names in zip(nodes, blobs, strict=True):
        for name in names:
            device = project.find_device_by_node_id(node_id)
            assert device is not None
            project.persist_device_blob(device, name, b"stored")
    _ = project.devices  # evaluated, and the snapshots stored
    project.close()

    result = _Opened(_service(catalog), nodes, address)
    result.project.open(path)
    assert not any(d.app is None or d.app.loaded for d in result.project.devices)

    load = catalog._service.load_application

    def counted(application_id: str, language: Any) -> Any:
        result.loads.append(application_id)
        return load(application_id, language)

    monkeypatch.setattr(catalog._service, "load_application", counted)
    yield result
    result.project.close()


def _renumber_main(o: _Opened) -> None:
    main = o.main_group("1")
    assert o.project.set_element_address("group_range", main, "5") is None


_EDITS: dict[str, Callable[[_Opened], object]] = {
    "rename": lambda o: o.project.rename_group_address(o.address, "Lamp"),
    "renumber": lambda o: o.project.set_group_address_address(o.address, "1/1/9"),
    "create": lambda o: o.project.create_group_address("1/1/2", "New"),
    "remove": lambda o: o.project.remove_group_address(o.address),
    "move": lambda o: o.project.move_group_address(o.address, o.middle_group("2")),
    "rename folder": lambda o: o.project.rename_group_range(o.main_group("1"), "Floor"),
    "renumber folder": _renumber_main,
    "move folder": lambda o: o.project.move_group_range(
        o.middle_group("1"), o.main_group("2")
    ),
    "remove folder": lambda o: o.project.remove_group_range(o.main_group("1")),
}


@pytest.mark.parametrize("edit", _EDITS.values(), ids=_EDITS)
@pytest.mark.parametrize(
    "opened",
    [((), ()), (("BLOB_PARA",), ("BLOB_STRING", "FunctionTexts"))],
    ids=["no data", "other data"],
    indirect=True,
)
def test_no_program_is_loaded_without_embedded_addresses(
    opened: _Opened, edit: Callable[[_Opened], object]
) -> None:
    before = [(g.id, g.address, g.name) for g in opened.project.group_addresses]
    steps = len(opened.project.history())
    edit(opened)
    assert opened.loads == []
    assert len(opened.project.history()) == steps + 1
    assert opened.project.undo()
    after = [(g.id, g.address, g.name) for g in opened.project.group_addresses]
    assert after == before


@pytest.mark.parametrize(
    "opened",
    [
        ((_EMBEDDED, "BLOB_PARA"), ()),
        ((), ("BLOB_PARA", _EMBEDDED)),
        ((_EMBEDDED,), (_EMBEDDED,)),
        ((busch_jaeger_rcp.STORED_BLOB_NAME,), (_EMBEDDED,)),
    ],
    ids=["first", "second", "both", "other provider's data"],
    indirect=True,
)
def test_embedded_addresses_follow_in_the_same_step(
    opened: _Opened, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every device whose plug-in keeps addresses is asked, in the order of the devices."""
    mapping = PluginMapping(("M-0008",), "Panel", (), provider=gira_lkext.PROVIDER.id)
    monkeypatch.setattr(plugin_params, "mapping_for", lambda _id: mapping)
    asked: list[int] = []

    def update(
        device: Device, changes: Mapping[int, tuple[int, str] | None]
    ) -> bytes | None:
        assert changes == {2305: (2313, "Light")}
        asked.append(device.node_id)
        return b"moved"

    monkeypatch.setattr(gira_lkext.PROVIDER, "update_groups", update)
    held = [d.node_id for d in opened.project.devices if opened.stored(d.node_id)]
    steps = len(opened.project.history())
    assert opened.project.set_group_address_address(opened.address, "1/1/9")
    assert asked == held != []
    assert all(opened.stored(node_id) == b"moved" for node_id in held)
    assert len(opened.project.history()) == steps + 1
    assert opened.project.undo()
    assert all(opened.stored(node_id) == b"stored" for node_id in held)
    group = opened.project.get_group_address(opened.address)
    assert group is not None and group.raw == 2305


@pytest.mark.parametrize("opened", [((), (_NATIVE,))], ids=["native"], indirect=True)
def test_native_data_without_its_product_refuses_the_edit(opened: _Opened) -> None:
    steps = len(opened.project.history())
    with pytest.raises(ValueError, match="no matching product provider"):
        opened.project.rename_group_address(opened.address, "Lamp")
    assert not opened.project.set_group_address_address(opened.address, "1/1/9")
    group = opened.project.get_group_address(opened.address)
    assert group is not None and (group.raw, group.name) == (2305, "Light")
    assert len(opened.project.history()) == steps
