"""A structural rebuild of the device list reuses devices whose stored data did not change."""

from __future__ import annotations

import gc
import weakref
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.service import ProjectService
from xknxeditor.prod.parser_v2.ui import UiNode, UiParameter, UiParameterBlock, UiTab

_APP_ID = "M-0008_A-7072-21-5CC3-O000A"


def _fixture() -> Path:
    for parent in Path(__file__).resolve().parents:
        cand = (
            parent / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
        )
        if cand.exists():
            return cand
    raise FileNotFoundError("gira_2gang_button_interface.knxprod not found")


def _project(tmp_path: Path) -> tuple[ProjectService, list[int]]:
    cat = CatalogService(tmp_path / "c.xknxcatalog")
    cat.import_knxprod(_fixture())
    product = next(p for p in cat.get_products() if p.application_id == _APP_ID)
    app = cat.get_application(_APP_ID)
    assert app is not None
    proj = ProjectService(cat)
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx")
    ids = []
    for name in ("A", "B"):
        node_id = proj.add_device(
            product.product_ref_id, product.hardware2program_ref_id, name, app
        )
        assert node_id is not None
        ids.append(node_id)
    return proj, ids


def test_address_change_reuses_devices(tmp_path: Path) -> None:
    proj, (a, b) = _project(tmp_path)
    before = {d.node_id: d for d in proj.devices}
    device_a = before[a]
    assert proj.set_device_individual_address(a, device_a.individual_address, "1.1.200")
    after = {d.node_id: d for d in proj.devices}
    assert after[a] is device_a
    assert after[b] is before[b]
    assert device_a.individual_address == "1.1.200"
    proj.close()


def test_changed_device_is_rebuilt(tmp_path: Path) -> None:
    proj, (a, b) = _project(tmp_path)
    before = {d.node_id: d for d in proj.devices}
    ref = next(
        node.ref_id
        for node in _walk(before[a].get_ui())
        if isinstance(node, UiParameter)
    )
    pid = proj._pid
    assert pid is not None
    # stored data of device a changes behind the device object, then a structural rebuild runs
    proj._svc.set_parameter(pid, a, ref, "1")
    assert proj.set_device_individual_address(
        b, before[b].individual_address, "1.1.201"
    )
    after = {d.node_id: d for d in proj.devices}
    assert after[b] is before[b]
    assert after[a] is not before[a]
    proj.close()


def test_undo_after_in_place_edit_rebuilds_device(tmp_path: Path) -> None:
    proj, (a, _b) = _project(tmp_path)
    device = next(d for d in proj.devices if d.node_id == a)
    co = next(c for c in device.com_objects if c.db_id is not None)
    original = co.flags.read
    proj.set_flag(device, co.id, "read", not original)
    assert proj.undo()
    rebuilt = next(d for d in proj.devices if d.node_id == a)
    assert rebuilt is not device
    restored = rebuilt.find_com_object(co.id)
    assert restored is not None
    assert restored.flags.read == original
    proj.close()


def test_parameter_edited_in_place_is_rebuilt(tmp_path: Path) -> None:
    proj, (a, b) = _project(tmp_path)
    before = {d.node_id: d for d in proj.devices}
    ref = next(
        node.ref_id
        for node in _walk(before[a].get_ui())
        if isinstance(node, UiParameter)
    )
    before[a].apply_param_values({ref: "1"})
    assert proj.set_device_individual_address(
        b, before[b].individual_address, "1.1.202"
    )
    after = {d.node_id: d for d in proj.devices}
    assert after[a] is not before[a]
    assert after[b] is before[b]
    proj.close()


def _walk(nodes: Sequence[UiNode]) -> Iterator[UiNode]:
    for node in nodes:
        yield node
        if isinstance(node, (UiTab, UiParameterBlock)):
            yield from _walk(node.children)


def test_blob_change_and_undo_refresh_device_data(tmp_path: Path) -> None:
    proj, (a, b) = _project(tmp_path)
    try:
        before = {d.node_id: d for d in proj.devices}
        co_id = next(c.db_id for c in before[a].com_objects if c.db_id is not None)
        assert proj._objects_by_id()[co_id][0] is before[a]
        proj.persist_device_blob(before[a], "test-config", b"configuration")
        changed = proj.find_device_by_node_id(a)
        assert changed is not None
        assert proj._objects_by_id()[co_id][0] is changed
        assert [(r.name, r.data) for r in changed.binary_data] == [
            ("test-config", b"configuration")
        ]
        assert proj.find_device_by_node_id(b) is before[b]
        assert proj.undo()
        restored = proj.find_device_by_node_id(a)
        assert restored is not None
        assert not restored.binary_data
        assert proj.redo()
        redone = proj.find_device_by_node_id(a)
        assert redone is not None
        assert [(r.name, r.data) for r in redone.binary_data] == [
            ("test-config", b"configuration")
        ]
    finally:
        proj.close()


def test_linking_reuses_object_lookups_until_devices_change(tmp_path: Path) -> None:
    from editor_gui.device import ComObject

    scans = 0

    class CountedObjects(list[ComObject]):
        def __iter__(self) -> Iterator[ComObject]:
            nonlocal scans
            scans += 1
            return super().__iter__()

    proj, (a, b) = _project(tmp_path)
    try:
        first, last = proj.devices
        assert (first.node_id, last.node_id) == (a, b)
        first.com_objects = CountedObjects(first.com_objects)
        co = next(c for c in last.get_visible_com_objects() if c.db_id is not None)
        assert co.db_id is not None
        for name in ("One", "Two"):
            ga = proj.create_group_address(None, name)
            assert ga is not None
            assert proj.link_com_object_to_ga(co.db_id, ga) is not None
        assert scans == 1
        assert proj.link_com_object_to_ga(co.db_id, -1) is None
        assert proj._object_history_target_of(co.db_id)
        proj.remove_device(b)
        assert proj._object_history_target_of(co.db_id) == ""
        assert proj.undo()
        assert proj._object_history_target_of(co.db_id)
    finally:
        proj.close()


def _object_ids(proj: ProjectService, node_id: int) -> list[int]:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return [c.db_id for c in device.com_objects if c.db_id is not None]


def _group_address(proj: ProjectService, address: str) -> int:
    ga_id = next((g.id for g in proj.group_addresses if g.address == address), None)
    assert ga_id is not None
    return ga_id


def _view(proj: ProjectService) -> Any:
    """What the views show of each device and its links, and of the group addresses."""
    return _devices_view(proj), proj.group_addresses, proj.get_group_range_tree()


def _devices_view(proj: ProjectService) -> list[Any]:
    return [
        (
            d.node_id,
            d.name,
            d.description,
            d.individual_address,
            [
                (c.id, c.db_id, repr(c.flags), proj.get_links_for_com_object(c.db_id))
                for c in d.com_objects
                if c.db_id is not None
            ],
        )
        for d in proj.devices
    ]


def _link(proj: ProjectService, a: int, _b: int) -> None:
    ga = _group_address(proj, "1/1/1")
    assert proj.link_com_object_to_ga(_object_ids(proj, a)[1], ga, True)


def _link_with_data_point_type(proj: ProjectService, a: int, _b: int) -> None:
    # The group address has no data point type yet: the link gives it one, in one step.
    ga = _group_address(proj, "1/1/2")
    assert proj.link_com_object_to_ga(_object_ids(proj, a)[1], ga)
    assert proj._pid is not None
    peek = proj._svc.peek_undo(proj._pid)
    assert peek is not None and peek[0] == "Composite"


def _unlink(proj: ProjectService, a: int, _b: int) -> None:
    links = proj.get_links_for_com_object(_object_ids(proj, a)[0])
    proj.unlink_com_object_from_ga(next(x.id for x in links if not x.is_sending))


def _unlink_the_sending_one(proj: ProjectService, a: int, _b: int) -> None:
    # The object's other link sends then, in the same step.
    com_object = _object_ids(proj, a)[0]
    links = proj.get_links_for_com_object(com_object)
    proj.unlink_com_object_from_ga(next(x.id for x in links if x.is_sending))
    assert [x.is_sending for x in proj.get_links_for_com_object(com_object)] == [True]


def _link_several(proj: ProjectService, a: int, b: int) -> None:
    ga = _group_address(proj, "1/1/1")
    with proj.one_undo_step(structural=False):
        for node_id in (a, b):
            assert proj.link_com_object_to_ga(_object_ids(proj, node_id)[2], ga)


def _create_group_address(proj: ProjectService, _a: int, _b: int) -> None:
    assert proj.create_group_address("2/2/2", "New") is not None


def _rename_group_address(proj: ProjectService, _a: int, _b: int) -> None:
    proj.rename_group_address(_group_address(proj, "1/1/1"), "Renamed")


def _remove_linked_group_address(proj: ProjectService, _a: int, _b: int) -> None:
    proj.remove_group_address(_group_address(proj, "1/1/1"))


def _create_group_range(proj: ProjectService, _a: int, _b: int) -> None:
    assert proj.create_group_range(None, "New", 5) is not None


def _rename_group_range(proj: ProjectService, _a: int, _b: int) -> None:
    proj.rename_group_range(proj.get_group_range_tree()[0].id, "Renamed")


def _remove_group_range(proj: ProjectService, _a: int, _b: int) -> None:
    proj.remove_group_range(proj.get_group_range_tree()[0].id)


def _rename_device(proj: ProjectService, a: int, _b: int) -> None:
    proj.set_device_name(a, "A", "Renamed")


def _describe_device(proj: ProjectService, a: int, _b: int) -> None:
    proj.set_device_description(a, "", "Described")


def _rename_devices_in_one_step(proj: ProjectService, a: int, b: int) -> None:
    with proj.one_undo_step(structural=False):
        proj.set_device_name(a, "A", "First")
        proj.set_device_name(b, "B", "Second")
        proj.set_device_name(a, "First", "Third")
        proj.set_device_description(b, "", "Described")


@pytest.mark.parametrize(
    "edit",
    [
        _link,
        _link_with_data_point_type,
        _unlink,
        _unlink_the_sending_one,
        _link_several,
        _create_group_address,
        _rename_group_address,
        _remove_linked_group_address,
        _create_group_range,
        _rename_group_range,
        _remove_group_range,
        _rename_device,
        _describe_device,
        _rename_devices_in_one_step,
    ],
)
def test_history_step_that_leaves_devices_alone_does_not_check_them(
    tmp_path: Path,
    edit: Callable[[ProjectService, int, int], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proj, (a, b) = _project(tmp_path)
    try:
        ga = proj.create_group_address("1/1/1", "One", "1.001")
        other = proj.create_group_address("1/1/3", "Three", "1.001")
        assert ga is not None and other is not None
        assert proj.create_group_address("1/1/2", "Two") is not None
        assert proj.link_com_object_to_ga(_object_ids(proj, a)[0], ga, True)
        assert proj.link_com_object_to_ga(_object_ids(proj, a)[0], other)
        before = _view(proj)
        edit(proj, a, b)
        edited = _view(proj)

        devices = proj.devices
        checked: list[int] = []
        reuse = proj._reuse_device

        def count(row: Any, previous: Any) -> Any:
            checked.append(row.id)
            return reuse(row, previous)

        monkeypatch.setattr(proj, "_reuse_device", count)
        for step, expected in (
            (proj.undo, before),
            (proj.redo, edited),
            (proj.undo, before),
        ):
            assert step()
            assert _view(proj) == expected
            assert proj.devices is devices
            assert checked == []
        # The same as when every device is checked.
        proj._bump()
        assert _view(proj) == before
        assert checked == [a, b]
    finally:
        proj.close()


def test_device_name_reaches_the_group_addresses_panel(tmp_path: Path) -> None:
    from editor_gui.plugins.mcp.tests.test_server import _build_ctx
    from editor_gui.plugins.project.operations_service import OperationsService
    from editor_gui.plugins.project.plugin import ProjectPlugin

    proj, (a, _b) = _project(tmp_path)
    try:
        com_object = _object_ids(proj, a)[0]
        ga = proj.create_group_address("1/1/1", "One")
        assert ga is not None
        assert proj.link_com_object_to_ga(com_object, ga)
        api = replace(_build_ctx(tmp_path).api, project=proj)
        api.operations = OperationsService(api)
        panel = ProjectPlugin(api)._group_addresses_panel

        def shown() -> tuple[str, str]:
            """The device in the list of assigned objects and in the tooltip of the address."""
            (line,) = panel._hover_object_lines(ga)
            return panel._com_object_names()[com_object][0], line.removeprefix(
                "» "
            ).split("  —  ")[0]

        assert shown() == ("1.1.1  A", "1.1.1  A")
        proj.set_device_name(a, "A", "Renamed")
        assert shown() == ("1.1.1  Renamed", "1.1.1  Renamed")
        assert proj.undo()
        assert shown() == ("1.1.1  A", "1.1.1  A")
        assert proj.redo()
        assert shown() == ("1.1.1  Renamed", "1.1.1  Renamed")
        # Drawn again without a change, the names are not put together again.
        names = panel._com_object_names()
        assert panel._com_object_names() is names
    finally:
        proj.close()


def test_undo_of_a_step_that_also_moves_a_device_checks_the_devices(
    tmp_path: Path,
) -> None:
    proj, (a, b) = _project(tmp_path)
    try:
        before = _view(proj)
        with proj.one_undo_step():
            proj.set_device_name(b, "B", "Renamed")
            address = next(d for d in proj.devices if d.node_id == a).individual_address
            assert proj.set_device_individual_address(a, address, "1.1.200")
        edited = _view(proj)
        assert proj.undo()
        assert _view(proj) == before
        assert proj.redo()
        assert _view(proj) == edited
    finally:
        proj.close()


def test_history_of_a_name_reaches_a_device_without_its_application(
    tmp_path: Path,
) -> None:
    from editor_gui.plugins.catalog.tests.test_delete_product import (
        _project_with_device,
    )

    cat, proj, ref = _project_with_device(tmp_path)
    try:
        node_id = proj.devices[0].node_id
        proj.set_device_name(node_id, "Button", "Renamed")
        deletion = cat.delete_product(ref)
        assert deletion is not None
        proj.forget_deleted_product(deletion, rebuild=True)
        assert [d.name for d in proj.unloaded_devices] == ["Renamed"]
        assert proj.undo()
        assert [d.name for d in proj.unloaded_devices] == ["Button"]
        assert proj.redo()
        assert [d.name for d in proj.unloaded_devices] == ["Renamed"]
    finally:
        proj.close()


def test_the_plugin_keeps_nothing_of_a_closed_project(tmp_path: Path) -> None:
    """Its devices are freed with the applications they hold, and the help and pictures of its
    products, which grow with every product looked at."""
    from editor_gui.plugins.mcp.tests.test_server import _build_ctx
    from editor_gui.plugins.project.operations_service import OperationsService
    from editor_gui.plugins.project.plugin import ProjectPlugin
    from xknxeditor.prod.baggage import Baggages

    proj, (a, _b) = _project(tmp_path)
    api = replace(_build_ctx(tmp_path).api, project=proj)
    api.operations = OperationsService(api)
    plugin = ProjectPlugin(api)
    device = proj.find_device_by_node_id(a)
    assert device is not None
    api.generic_views.view(device)
    plugin._memory_preview.open(device)
    help_files = Baggages({"help": b"page"})
    api.generic_views._baggages["product.knxprod", "M-00FA"] = help_files
    left = [weakref.ref(device), weakref.ref(help_files)]
    del device, help_files
    assert all(ref() is not None for ref in left)

    proj.close()
    gc.collect()

    assert [ref() for ref in left] == [None, None]
