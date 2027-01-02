"""Cross-panel requests belong to the project in which they were made."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.module_instance_objects_support import _XML
from xknxeditor.prod.application import parse_application_xml

_KNXPROJ = (
    Path(__file__).resolve().parents[8]
    / "packages/proj/tests/fixtures/xknx_test_project_no_password.knxproj"
)


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "a.xknx")
    yield proj
    proj.close()


def _populate(project: ProjectService, address: str) -> tuple[int, int, int]:
    ga = project.create_group_address(address)
    building = project.create_space(None, "Building", "House")
    room = project.create_space(building, "Room", "Kitchen")
    assert ga is not None and room is not None
    return ga, project.segment_choices()[0][0], room


def _request(project: ProjectService, ga: int, segment: int, room: int) -> None:
    project.request_group_address(ga)
    project.focus_editor()
    project.focus_group_addresses()
    project.request_building_element("space", room)
    project.focus_buildings()
    project.show_in_bus_diagram(1, "channel")
    project.add_devices_into(room)
    project.device_target_segment = segment
    assert project.device_target_segment == segment
    assert project.device_target_space == room


def _assert_no_requests(project: ProjectService) -> None:
    assert project.take_requested_group_address() is None
    assert not project.take_focus_editor()
    assert not project.take_focus_group_addresses()
    assert project.take_requested_building_element() is None
    assert not project.take_focus_buildings()
    assert not project.take_focus_bus_diagram()
    assert project.take_bus_diagram_request() is None
    assert not project.take_focus_catalog()


@pytest.mark.parametrize("action", ["new", "open", "replace", "import", "close"])
def test_project_change(project: ProjectService, tmp_path: Path, action: str) -> None:
    ids = _populate(project, "1/1/1")
    if action in ("open", "replace"):
        project.new(tmp_path / "b.xknx")
        assert _populate(project, "2/2/2") == ids
    _request(project, *ids)
    if action == "new":
        project.new(tmp_path / "b.xknx")
        assert _populate(project, "2/2/2") == ids
    elif action == "open":
        project.open(tmp_path / "a.xknx")
    elif action == "replace":
        project.replace_with(tmp_path / "a.xknx", None)
    elif action == "import":
        project.import_knxproj(_KNXPROJ, tmp_path / "a.xknx")
    else:
        project.close()
    _assert_no_requests(project)
    if action in ("close", "import"):
        # The public getters also hide targets missing from the current project.
        navigation = project._navigation  # pyright: ignore[reportPrivateUsage]
        assert navigation.device_target_segment is None
        assert navigation.device_target_space is None
        return
    assert project.device_target_segment is None
    assert project.device_target_space is None


@pytest.mark.parametrize("action", ["stay", "same_path", "save_as", "failed_copy"])
def test_requests_consumed_once(
    project: ProjectService, tmp_path: Path, action: str
) -> None:
    ga, segment, room = _populate(project, "1/1/1")
    _request(project, ga, segment, room)
    if action == "same_path":
        assert project.save_as(tmp_path / "a.xknx") == tmp_path / "a.xknx"
    elif action == "save_as":
        assert project.save_as(tmp_path / "copy") == tmp_path / "copy.xknx"
    elif action == "failed_copy":
        (tmp_path / "copy.xknx").mkdir()
        with pytest.raises(OSError):
            project.save_as(tmp_path / "copy.xknx")

    assert project.take_requested_group_address() == ga
    assert project.take_focus_editor()
    assert project.take_focus_group_addresses()
    assert project.take_requested_building_element() == ("space", room)
    assert project.take_focus_buildings()
    assert project.take_focus_bus_diagram()
    assert project.take_bus_diagram_request() == (1, "channel")
    assert project.take_focus_catalog()
    _assert_no_requests(project)
    assert project.device_target_segment == segment
    assert project.device_target_space == room


def test_catalog_target_changes(project: ProjectService) -> None:
    _, segment, room = _populate(project, "1/1/1")
    project.device_target_space = room
    assert project.device_target_space == room
    project.add_devices_to(segment)
    assert project.take_focus_catalog()
    assert project.device_target_space is None
    assert project.device_target_segment == segment
    project.add_devices_into(room)
    assert project.take_focus_catalog()
    assert project.device_target_segment is None
    assert project.device_target_space == room


@pytest.fixture
def devices(project: ProjectService) -> list[int]:
    app = parse_application_xml(_XML.encode(), "M-00FA")[0]
    nodes = [project.add_device("P-1", "HP-1", name, app) for name in ("A", "B", "C")]
    return [node for node in nodes if node is not None]


def _open(project: ProjectService, node_id: int) -> None:
    project.selected_device = project.find_device_by_node_id(node_id)


def _open_object(project: ProjectService, node_id: int) -> None:
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    com_object_id = device.com_objects[0].db_id
    assert com_object_id is not None
    assert project.request_group_object(com_object_id)


def _open_unlinked(project: ProjectService, node_id: int) -> None:
    assert project.request_objects_without_link(node_id)


@pytest.mark.parametrize("opens", [_open, _open_object, _open_unlinked])
@pytest.mark.parametrize("target", [0, 1, 2])
def test_opening_a_device_leaves_only_it_selected(
    project: ProjectService,
    devices: list[int],
    opens: Callable[[ProjectService, int], None],
    target: int,
) -> None:
    """Also the one already shown (the first one here)."""
    shown, second, _ = devices
    project.set_multi_selection(shown, [shown, second])
    opens(project, devices[target])
    assert project.selected_node_ids == {devices[target]}
    assert project.selected_device is not None
    assert project.selected_device.node_id == devices[target]


def test_several_devices_stay_selected_with_the_one_shown_kept(
    project: ProjectService, devices: list[int]
) -> None:
    shown, second, third = devices
    project.set_multi_selection(shown, [shown, second])
    project.set_multi_selection(shown, devices)
    assert project.selected_node_ids == {shown, second, third}
    project.set_multi_selection(None, [])
    assert project.selected_node_ids == set()
    assert project.selected_device is None
