"""When "Test Programming" is refused after an edit: only for a device that may not hold it yet."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.tests.ip_settings_service_support import (
    _fixture,
    _ip_device,
)
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.code_page_support import add_text_device
from xknxeditor.app.plugins.project.unlisted_edits import (
    _IN_NO_DEVICE,  # pyright: ignore[reportPrivateUsage]
    _LISTED,  # pyright: ignore[reportPrivateUsage]
    _LISTED_BUT_REPEATERS,  # pyright: ignore[reportPrivateUsage]
    UnlistedEdit,
    loaded_devices,
    unlisted_edits,
)
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.proj.core.events import EVENT_TYPES


@pytest.fixture
def proj(tmp_path: Path) -> ProjectService:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    return service


def _downloaded(proj: ProjectService, *nodes: int) -> None:
    """The devices hold the project, which was not edited since."""
    for node in nodes:
        proj.record_download(node, "full")
    # As on opening the project; the applications of the tests are in no catalog.
    proj._opened_history = proj._read_history()  # pyright: ignore[reportPrivateUsage]
    assert [proj.test_programming_refusal(node) for node in nodes] == [None] * len(
        nodes
    )


@pytest.fixture
def pair(proj: ProjectService) -> tuple[ProjectService, int, int]:
    """Two downloaded devices."""
    app = parse_application_xml(_fixture().read_bytes(), "M-00FA")[0]
    nodes = [
        proj.add_device("P-1", "HP-1", name, app, address=number)
        for number, name in ((5, "Dimmer"), (6, "Button"))
    ]
    first, second = nodes
    assert first is not None and second is not None
    _downloaded(proj, first, second)
    return proj, first, second


def _parameter(proj: ProjectService, node: int, value: str) -> None:
    device = proj.find_device_by_node_id(node)
    assert device is not None and proj._pid is not None  # pyright: ignore[reportPrivateUsage]
    ref = device.app.program.id + "_P-1_R-1" if device.app is not None else ""
    proj._svc.set_parameter(proj._pid, node, ref, value)  # pyright: ignore[reportPrivateUsage]
    proj._bump(structural=False)  # pyright: ignore[reportPrivateUsage]


def test_an_edit_elsewhere_leaves_the_test_available(pair: Any) -> None:
    proj, first, second = pair
    proj.create_group_address("1/2/3", "Light")
    proj.set_device_name(first, "Dimmer", "Hall")
    assert proj.edited_since_open()
    assert proj.test_programming_refusal(first) is None
    _parameter(proj, second, "1")
    assert proj.test_programming_refusal(first) is None
    assert proj.test_programming_refusal(second) == S.PREFLIGHT_NOT_DOWNLOADED


def test_an_edit_blocks_until_it_is_downloaded(pair: Any) -> None:
    proj, first, _second = pair
    _parameter(proj, first, "1")
    assert proj.test_programming_refusal(first) == S.PREFLIGHT_NOT_DOWNLOADED
    # A partial download of what was changed is enough.
    proj.record_download(first, "par")
    assert proj.edited_since_open()
    assert proj.test_programming_refusal(first) is None
    _parameter(proj, first, "2")
    assert proj.test_programming_refusal(first) == S.PREFLIGHT_NOT_DOWNLOADED


def test_undo_and_redo(pair: Any) -> None:
    proj, first, _second = pair
    _parameter(proj, first, "1")
    assert proj.undo()
    assert proj.test_programming_refusal(first) is None
    assert proj.redo()
    assert proj.test_programming_refusal(first) == S.PREFLIGHT_NOT_DOWNLOADED


def test_undoing_an_edit_that_was_downloaded_blocks(pair: Any) -> None:
    proj, first, _second = pair
    proj.create_group_address("1/2/3", "Light")
    _parameter(proj, first, "1")
    proj.record_download(first, "full")
    assert proj.undo() and proj.undo()
    # The device holds the value the project no longer has.
    assert proj.edited_since_open()
    assert proj.test_programming_refusal(first) == S.PREFLIGHT_NOT_DOWNLOADED


def test_a_project_not_edited_can_be_tested_before_any_download(pair: Any) -> None:
    proj, first, _second = pair
    proj.record_download(first, "unload")
    assert first in proj.pending_downloads()
    assert proj.test_programming_refusal(first) is None
    proj.create_group_address("1/2/3", "Light")
    assert proj.test_programming_refusal(first) == S.PREFLIGHT_NOT_DOWNLOADED


def test_a_shared_group_address(tmp_path: Path) -> None:
    """Its new address is in the tables of both linked devices, and in those of no other."""
    from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
        _project_with_device,
    )

    _cat, proj, _product = _project_with_device(tmp_path)
    source = proj.devices[0].node_id
    for _ in range(2):
        proj.clone_device(source)
    nodes = [device.node_id for device in proj.devices]
    assert len(nodes) == 3
    ga = proj.create_group_address("1/2/3", "Light")
    assert ga is not None
    for node in nodes[:2]:
        device = proj.find_device_by_node_id(node)
        assert device is not None
        co = next(c for c in device.com_objects if c.db_id is not None)
        assert co.db_id is not None
        assert proj.link_com_object_to_ga(co.db_id, ga, is_sending=True) is not None
    _downloaded(proj, *nodes)

    proj.rename_group_address(ga, "Lamp")
    assert [proj.test_programming_refusal(n) for n in nodes] == [None] * 3
    assert proj.set_group_address_address(ga, "1/2/4")
    blocked = S.PREFLIGHT_NOT_DOWNLOADED
    assert [proj.test_programming_refusal(n) for n in nodes] == [blocked, blocked, None]
    proj.record_download(nodes[0], "grp")
    assert [proj.test_programming_refusal(n) for n in nodes] == [None, blocked, None]
    proj.close()


def test_the_name_of_an_ip_device(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is written with the IP settings, but does not mark the device."""
    app = parse_application_xml(_fixture().read_bytes(), "M-00FA")[0]
    node = _ip_device(proj, app, monkeypatch)
    _downloaded(proj, node)
    proj.set_device_name(node, "Router", "Attic")
    assert node not in proj.pending_downloads()
    assert proj.test_programming_refusal(node) == S.PREFLIGHT_EDIT_NOT_LISTED
    # The parameters alone do not bring the name into the device.
    proj.record_download(node, "par")
    assert proj.test_programming_refusal(node) == S.PREFLIGHT_EDIT_NOT_LISTED
    proj.record_download(node, "full")
    assert proj.test_programming_refusal(node) is None
    # An edit after that download counts again.
    proj.set_device_name(node, "Attic", "Cellar")
    assert proj.test_programming_refusal(node) == S.PREFLIGHT_EDIT_NOT_LISTED


def test_an_undone_edit_of_before_opening(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = parse_application_xml(_fixture().read_bytes(), "M-00FA")[0]
    node = _ip_device(proj, app, monkeypatch)
    proj.record_download(node, "full")
    proj.set_device_name(node, "Router", "Attic")
    proj._opened_history = proj._read_history()  # pyright: ignore[reportPrivateUsage]
    assert proj.test_programming_refusal(node) is None
    assert proj.undo()
    assert proj.test_programming_refusal(node) == S.PREFLIGHT_EDIT_NOT_LISTED
    proj.record_download(node, "full")
    assert proj.edited_since_open()
    assert proj.test_programming_refusal(node) is None


def test_the_codepage_concerns_the_devices_that_use_it(proj: ProjectService) -> None:
    app = parse_application_xml(_fixture().read_bytes(), "M-00FA")[0]
    other = proj.add_device("P-2", "HP-2", "Dimmer", app, address=7)
    node = add_text_device(proj)
    assert other is not None
    _downloaded(proj, node, other)
    proj.set_project_code_page("iso-8859-7")
    assert node not in proj.pending_downloads()
    assert proj.test_programming_refusal(node) == S.PREFLIGHT_EDIT_NOT_LISTED
    assert proj.test_programming_refusal(other) is None


def test_the_data_of_a_plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from xknxeditor.app.plugins.project.tests.powertool_support import (
        current,
        native_project,
    )

    proj, node = native_project(tmp_path, monkeypatch)
    proj.setup_plugin(current(proj, node))
    _downloaded(proj, node)
    device = current(proj, node)
    co = next(c for c in device.com_objects if c.db_id is not None)
    proj.set_com_object_description(device, co.id, "Rocker")
    assert node not in proj.pending_downloads()
    assert proj.test_programming_refusal(node) == S.PREFLIGHT_EDIT_NOT_LISTED
    proj.record_download(node, "ap1")
    assert proj.test_programming_refusal(node) is None


def test_the_data_a_device_without_plugin_keeps_is_not_programmed(pair: Any) -> None:
    proj, first, _second = pair
    device = proj.find_device_by_node_id(first)
    proj.persist_device_blob(device, "Notes", b"1")
    assert proj.edited_since_open()
    assert proj.test_programming_refusal(first) is None


def test_a_new_device_concerns_only_powerline_devices(
    pair: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It can be a repeater, which the powerline devices of its domain are told of."""
    from xknxeditor.app.plugins.project.service_mixins import undo_paste

    proj, first, _second = pair
    app = proj.find_device_by_node_id(first).app
    assert proj.add_device("P-1", "HP-1", "New", app, address=9) is not None
    assert proj.test_programming_refusal(first) is None
    monkeypatch.setattr(undo_paste, "is_powerline", lambda _device: True)
    assert proj.test_programming_refusal(first) == S.PREFLIGHT_EDIT_NOT_LISTED


def test_every_step_is_sorted_in() -> None:
    """A new kind of step blocks every device, so add it to the group it belongs to: only to the
    listed ones when it marks every device whose download it changes."""
    asked = {
        "Composite",
        "RemoveDeviceBinaryData",
        "SetComObjectDatapointType",
        "SetComObjectDescription",
        "SetDeviceName",
        "SetFields",
        "SetProjectCodePage",
        "UpsertDeviceBinaryData",
    }
    groups = (_LISTED, _LISTED_BUT_REPEATERS, _IN_NO_DEVICE, asked)
    assert set().union(*groups) == set(EVENT_TYPES)
    assert sum(map(len, groups)) == len(EVENT_TYPES)
    assert unlisted_edits("SomethingNew", {}) == (UnlistedEdit("any"),)


@pytest.mark.parametrize(
    ("rows", "edits"),
    [
        ([["device", 1, {"description": "x"}]], ()),
        ([["device", 1, {"name": "x"}]], (UnlistedEdit("name", 1),)),
        ([["device", 1, {"ip_config": {}}]], (UnlistedEdit("any", 1),)),
        ([["group_address", 1, {"central": True}], ["space", 2, {"number": "1"}]], ()),
        ([["line", 1, {"comment": "x"}]], ()),
        ([["segment", 1, {"domain_address": 5}]], (UnlistedEdit("any"),)),
        ([["unknown", 1, {"x": 1}]], (UnlistedEdit("any"),)),
        ([["parameter", 1, {"customized_text": "x"}]], ()),
        ([["parameter", 1, {"value": "1"}]], (UnlistedEdit("any"),)),
        (
            [["com_object", 7, {"text_override": "x"}]],
            (UnlistedEdit("plugin", com_object_id=7),),
        ),
        (
            [["com_object", 7, {"acknowledges": "x"}]],
            (UnlistedEdit("any", com_object_id=7),),
        ),
        # Its device is marked in the same step.
        (
            [
                ["com_object", 7, {"acknowledges": "x"}],
                ["device", 1, {"communication_part_loaded": False}],
            ],
            (),
        ),
    ],
)
def test_stored_fields(rows: list[Any], edits: tuple[UnlistedEdit, ...]) -> None:
    assert unlisted_edits("SetFields", {"rows": rows}) == edits


def test_steps_of_several_edits() -> None:
    blob = {"type": "UpsertDeviceBinaryData", "data": {"device_id": 1}}
    rebound = {"type": "RebindDeviceComObjects", "data": {"device_id": 1}}
    record = {
        "type": "SetDeviceCommissioning",
        "data": {"device_id": 1, "download": True, "application_program_loaded": True},
    }
    assert unlisted_edits("Composite", {"events": [blob]}) == (
        UnlistedEdit("plugin", 1),
    )
    # The new objects mark the whole application, and with it the data.
    assert unlisted_edits("Composite", {"events": [blob, rebound]}) == ()
    # A download that also wrote data into the project is a download, no edit.
    written = {**blob, "data": {**blob["data"], "download": True}}
    step = {"events": [written, record]}
    assert unlisted_edits("Composite", step) == ()
    assert loaded_devices("Composite", step) == {1}
    by_hand = {**record["data"], "download": False}
    assert loaded_devices("SetDeviceCommissioning", by_hand) == frozenset()
