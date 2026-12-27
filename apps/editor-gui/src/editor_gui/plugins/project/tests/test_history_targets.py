"""History entries name what they changed (#309)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from editor_gui.plugins.project.ui.configure import ConfigurePanel
from editor_gui.strings import get_locale, set_locale
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.history_labels import _history_label
from xknxeditor.prod.parser_v2.ui import UiNode, UiParameter, UiParameterBlock, UiTab
from xknxeditor.proj.core.addressing import GroupAddressStyle

_OBJECT = "1.1.5 #1 Step"


@pytest.mark.parametrize(
    ("event_type", "data", "text"),
    [
        (
            "SetComObjectFlag",
            {"target": _OBJECT, "flag": "transmit_flag", "value": True},
            "Turn on flag T of 1.1.5 #1 Step",
        ),
        (
            "SetComObjectFlag",
            {"target": _OBJECT, "flag": "read_flag", "value": False},
            "Turn off flag R of 1.1.5 #1 Step",
        ),
        (
            "SetComObjectFlag",
            {"target": _OBJECT, "flag": "update_flag", "value": None},
            "Reset flag U of 1.1.5 #1 Step",
        ),
        (
            "SetComObjectDatapointType",
            {"target": _OBJECT, "datapoint_type": "DPST-3-7"},
            "Set datapoint type of 1.1.5 #1 Step to 3.007",
        ),
        (
            "SetComObjectDatapointType",
            {"target": _OBJECT, "datapoint_type": "DPT-5"},
            "Set datapoint type of 1.1.5 #1 Step to 5",
        ),
        (
            "SetComObjectDatapointType",
            {"target": _OBJECT, "datapoint_type": None},
            "Reset datapoint type of 1.1.5 #1 Step",
        ),
        (
            "SetComObjectPriority",
            {"target": _OBJECT, "priority": "High"},
            "Set priority of 1.1.5 #1 Step to High",
        ),
        (
            "SetComObjectPriority",
            {"target": _OBJECT, "priority": None},
            "Reset priority of 1.1.5 #1 Step",
        ),
        (
            "SetComObjectDescription",
            {"target": _OBJECT, "description": "x"},
            "Set description of 1.1.5 #1 Step",
        ),
        (
            "LinkComObject",
            {"target": _OBJECT, "detail": "1/2/3 Light"},
            "Link 1.1.5 #1 Step with 1/2/3 Light",
        ),
        (
            "SetComObjectSending",
            {"target": _OBJECT, "detail": "1/2/3 Light"},
            "Set sending group address of 1.1.5 #1 Step to 1/2/3 Light",
        ),
        ("SetComObjectSending", {"link_id": 1}, "Set sending group address"),
        (
            "UnlinkComObject",
            {"target": _OBJECT, "detail": "1/2/3 Light"},
            "Unlink 1.1.5 #1 Step from 1/2/3 Light",
        ),
        (
            "MoveDevice",
            {
                "segment_id": 1,
                "address": 7,
                "target": "1.1.5 Dimmer",
                "detail": "1.1.7",
            },
            "Move device 1.1.5 Dimmer to 1.1.7",
        ),
        (
            "MoveDevice",
            {"segment_id": 1, "address": None, "target": "1.1.5 Dimmer"},
            "Park device 1.1.5 Dimmer",
        ),
        (
            "MoveDevice",
            {"segment_id": None, "address": None, "target": "1.1.5 Dimmer"},
            "Unlink device 1.1.5 Dimmer",
        ),
        (
            "SetGroupAddressDatapointType",
            {"target": "1/2/3 Light", "datapoint_type": "DPST-1-1"},
            "Set datapoint type of 1/2/3 Light to 1.001",
        ),
        ("RemoveDevice", {"target": "1.1.5 Dimmer"}, "Remove device 1.1.5 Dimmer"),
        ("RemoveArea", {"target": "1 Ground"}, "Remove area 1 Ground"),
        ("RemoveLine", {"target": "1.1 Kitchen"}, "Remove line 1.1 Kitchen"),
        ("RemoveSegment", {"target": "1.1 B"}, "Remove segment 1.1 B"),
        ("RemoveGroupAddress", {"target": "1/2/3"}, "Remove group address 1/2/3"),
        ("RemoveFunction", {"target": "Ceiling"}, "Remove function Ceiling"),
        (
            "RemoveFunctionGroupAddress",
            {"target": "Ceiling", "detail": "1/2/3 Light"},
            "Remove group address 1/2/3 Light from function Ceiling",
        ),
        ("RemoveSpace", {"target": "Kitchen"}, "Remove building part Kitchen"),
        ("RemoveGroupRange", {"target": "1/ Light"}, "Remove group range 1/ Light"),
        ("RemoveTrade", {"target": "Lighting"}, "Remove trade Lighting"),
        (
            "RemoveTradeDevice",
            {"target": "Lighting", "detail": "1.1.5 Dimmer"},
            "Remove device 1.1.5 Dimmer from trade Lighting",
        ),
        (
            "SetParameter",
            {
                "ref_id": "P-1_R-1",
                "value": "1",
                "target": "1.1.5 Dimmer: Channel 1 > Function",
                "detail": "Switching",
            },
            "Set 1.1.5 Dimmer: Channel 1 > Function = 'Switching'",
        ),
    ],
)
def test_entries_name_their_target(event_type: str, data: dict, text: str) -> None:
    assert _history_label(event_type, data) == text


@pytest.mark.parametrize(
    ("event_type", "data", "text"),
    [
        ("SetComObjectFlag", {"flag": "read_flag", "value": True}, "Set flag"),
        ("SetComObjectDatapointType", {"datapoint_type": None}, "Set datapoint type"),
        ("LinkComObject", {"target": _OBJECT}, "Link group object"),
        ("RemoveDevice", {"target_id": 1, "rows": []}, "Remove device"),
        ("MoveDevice", {"segment_id": 1, "address": 2, "target": "x"}, "Move device"),
        ("SetParameter", {"ref_id": "P-1_R-1", "value": "9"}, "Set P-1_R-1 = '9'"),
    ],
)
def test_entries_stored_before_keep_their_text(
    event_type: str, data: dict, text: str
) -> None:
    assert _history_label(event_type, data) == text


def test_the_wording_follows_the_language() -> None:
    previous = get_locale()
    try:
        set_locale("de")
        assert (
            _history_label(
                "SetComObjectDatapointType",
                {"target": _OBJECT, "datapoint_type": "DPST-1-1"},
            )
            == "Datenpunkttyp von 1.1.5 #1 Step auf 1.001 festlegen"
        )
        assert (
            _history_label(
                "SetComObjectFlag",
                {"target": _OBJECT, "flag": "transmit_flag", "value": True},
            )
            == "Flag Ü von 1.1.5 #1 Step einschalten"
        )
    finally:
        set_locale(previous)


def test_edits_in_the_editor_name_the_group_object(tmp_path: Path) -> None:
    _, proj, _ = _project_with_device(tmp_path)
    (device,) = proj.devices
    co = next(c for c in device.get_visible_com_objects() if c.db_id is not None)
    target = (
        f"{device.individual_address or device.display_name} #{co.number} {co.name}"
    )

    proj.set_com_object_datapoint_type(device, co.id, "1.001")
    assert proj.history()[0].display_text == (
        f"Set datapoint type of {target} to 1.001"
    )
    proj.set_com_object_priority(device, co.id, "Alert")
    assert proj.history()[0].display_text == f"Set priority of {target} to Alert"
    proj.set_com_object_description(device, co.id, "Note")
    assert proj.history()[0].display_text == f"Set description of {target}"

    ga = proj.create_group_address("1/2/3", "Light")
    assert ga is not None
    link = proj.link_com_object_to_ga(co.db_id, ga)
    assert link is not None
    assert proj.history()[0].display_text == f"Link {target} with 1/2/3 Light"
    proj.unlink_com_object_from_ga(link)
    assert proj.history()[0].display_text == f"Unlink {target} from 1/2/3 Light"

    proj.remove_device(device.node_id)
    assert proj.history()[0].display_text.startswith("Remove device ")
    proj.close()


@pytest.mark.parametrize(
    ("event_type", "data", "text"),
    [
        (
            "SetDeviceName",
            {"name": "Kitchen", "target": "1.1.5 Dimmer"},
            "Rename device 1.1.5 Dimmer to 'Kitchen'",
        ),
        ("SetDeviceName", {"name": "Kitchen"}, "Rename device to 'Kitchen'"),
        (
            "RenameGroupAddress",
            {"name": "Light", "target": "1/2/3 Switch"},
            "Rename group address 1/2/3 Switch to 'Light'",
        ),
        (
            "SetTradeField",
            {"field": "name", "value": "Light", "target": "Lighting"},
            "Rename trade Lighting to 'Light'",
        ),
        (
            "RenameGroupRange",
            {"name": "Light", "target": "1/ Lights"},
            "Rename group range 1/ Lights to 'Light'",
        ),
    ],
)
def test_renames_name_the_element(event_type: str, data: dict, text: str) -> None:
    assert _history_label(event_type, data) == text


def test_a_step_labelled_as_an_event_is_worded_when_shown() -> None:
    data = {
        "events": [],
        "label": "1.1.5  Button: Turn on flag R of 1.1.5 #0 Switch",
        "label_as": {
            "type": "SetComObjectFlag",
            "data": {"target": "1.1.5 #0 Switch", "flag": "read_flag", "value": True},
        },
    }
    assert _history_label("Composite", data) == "Turn on flag R of 1.1.5 #0 Switch"
    previous = get_locale()
    try:
        set_locale("de")
        assert _history_label("Composite", data) == (
            "Flag L von 1.1.5 #0 Switch einschalten"
        )
    finally:
        set_locale(previous)


def test_a_plugin_device_entry_follows_the_language(tmp_path, monkeypatch) -> None:
    from xknxeditor.app.plugins.project.tests.powertool_support import (
        current,
        native_project,
    )

    proj, node = native_project(tmp_path, monkeypatch)
    proj.setup_plugin(current(proj, node))
    device = current(proj, node)
    co = device.com_objects[1]
    target = (
        f"{device.individual_address or device.display_name} #{co.number} {co.name}"
    )
    turn_on = not co.flags.read
    proj.set_flag(device, co.id, "read", turn_on)
    english = "Turn on flag R of" if turn_on else "Turn off flag R of"
    assert proj.history()[0].display_text == f"{english} {target}"
    previous = get_locale()
    try:
        set_locale("de")
        # No edit in between: the switch alone shows the history in German.
        german = "einschalten" if turn_on else "ausschalten"
        assert proj.history()[0].display_text == f"Flag L von {target} {german}"
    finally:
        set_locale(previous)
    proj.close()


@pytest.mark.parametrize(
    ("style", "address"),
    [
        (GroupAddressStyle.THREE_LEVEL, "1/0/1"),
        (GroupAddressStyle.TWO_LEVEL, "1/1"),
        (GroupAddressStyle.FREE, "2049"),
    ],
)
def test_a_new_group_address_is_shown_in_the_notation_of_the_project(
    tmp_path: Path, style: GroupAddressStyle, address: str
) -> None:
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx", group_address_style=style)
    assert proj.create_group_address(address) is not None
    assert proj.history()[0].display_text == f"Create group address {address}"
    proj.close()


def test_a_step_that_starts_with_a_new_group_address_keeps_the_notation() -> None:
    event = {"type": "CreateGroupAddress", "data": {"address": 2049}}
    two_level = GroupAddressStyle.TWO_LEVEL
    text = "Create group address 1/1"
    assert _history_label("Composite", {"events": [event]}, two_level) == text
    assert _history_label("Composite", {"label_as": event}, two_level) == text


def _parameters(nodes: list[UiNode] | tuple[UiNode, ...]) -> Iterator[UiParameter]:
    for node in nodes:
        if isinstance(node, UiParameter):
            yield node
        elif isinstance(node, UiTab | UiParameterBlock):
            yield from _parameters(node.children)


def _shown(device: Device, label: str) -> str:
    """The ref of the first field with this label."""
    return next(
        p.ref_id for p in _parameters(device.get_ui()) if p.label.strip() == label
    )


def test_a_parameter_edit_names_the_field_as_shown(tmp_path: Path) -> None:
    _, proj, _ = _project_with_device(tmp_path)
    (device,) = proj.devices
    proj.set_param(device, _shown(device, "Seconds"), "9")
    text = "Set 1.1.1 Button: General > Seconds = '9'"
    assert proj.history()[0].display_text == text
    key = proj.edits()
    assert proj.undo()
    assert proj.history()[0].display_text == text
    assert proj.redo()
    assert proj.history()[0].display_text == text
    assert proj.edits() == key
    proj.close()


_FUNCTION = "Set 1.1.1 Button: Channel 1 (...) > K 1 - General (...) > Function"


def test_an_option_that_changes_the_group_objects_is_named_as_before_the_edit(
    tmp_path: Path,
) -> None:
    # Right after the edit the channel is not shown until its new group objects are stored.
    _, proj, _ = _project_with_device(tmp_path)
    (device,) = proj.devices
    proj.set_param(device, _shown(device, "Function"), "1")
    assert (
        proj.history()[0].display_text
        == f"{_FUNCTION} = 'Dimming and colour temperature'"
    )
    proj.close()


def test_an_edit_in_all_channels_is_named_after_the_edited_one(tmp_path: Path) -> None:
    _, proj, _ = _project_with_device(tmp_path)
    (device,) = proj.devices
    before = len(proj.history())
    assert proj.set_param_in_channels(device, _shown(device, "Function"), "1")
    assert len(proj.history()) == before + 1
    assert (
        proj.history()[0].display_text
        == f"{_FUNCTION} = 'Dimming and colour temperature'"
    )
    proj.close()


@pytest.mark.parametrize("selected", [False, True], ids=["apply to all", "selected"])
@pytest.mark.parametrize("shown", [0, 1, 2])
def test_an_edit_of_several_devices_is_named_after_the_shown_one(
    tmp_path: Path, shown: int, selected: bool
) -> None:
    cat, proj, _ = _project_with_device(tmp_path)
    (product,) = cat.get_products()
    app = proj.devices[0].app
    assert app is not None
    for name in ("Hall", "Kitchen"):
        assert proj.add_device(
            product.product_ref_id, product.hardware2program_ref_id, name, app
        )
    ids = [d.node_id for d in proj.devices]
    device = proj.devices[shown]
    ref = _shown(device, "Seconds")
    before = len(proj.history())

    if selected:
        proj.set_multi_selection(device.node_id, ids)
        panel = ConfigurePanel.__new__(ConfigurePanel)
        panel._holding = False
        panel._get_devices = lambda: proj.devices
        panel._get_selected_node_ids = lambda: proj.selected_node_ids
        panel._on_param_change_selected = lambda *_: None
        joint = [d.node_id for d in panel._joint_devices(device)]
        assert proj.set_param_on_selected(joint, ref, "9") == 3
    else:
        assert proj.set_param_on_matching(device, ref, "9") == 3

    assert [d.get_param_value(ref) for d in proj.devices] == ["9"] * 3
    assert len(proj.history()) == before + 1
    name = ("1.1.1 Button", "1.1.2 Hall", "1.1.3 Kitchen")[shown]
    text = f"Set {name}: General > Seconds = '9'"
    assert proj.history()[0].display_text == text
    assert proj.undo()
    assert "9" not in [d.get_param_value(ref) for d in proj.devices]
    assert proj.redo()
    assert proj.history()[0].display_text == text
    proj.close()


def test_an_edit_the_shown_device_already_has_is_named_after_a_changed_one(
    tmp_path: Path,
) -> None:
    cat, proj, _ = _project_with_device(tmp_path)
    (product,) = cat.get_products()
    app = proj.devices[0].app
    assert app is not None
    assert proj.add_device(
        product.product_ref_id, product.hardware2program_ref_id, "Hall", app
    )
    ref = _shown(proj.devices[1], "Seconds")
    proj.set_param(proj.devices[1], ref, "9")
    before = len(proj.history())
    assert proj.set_param_on_matching(proj.devices[1], ref, "9") == 2
    assert len(proj.history()) == before + 1
    assert proj.history()[0].display_text == "Set 1.1.1 Button: General > Seconds = '9'"
    proj.close()


def test_a_parameter_that_is_not_shown_has_its_name_in_the_application(
    tmp_path: Path,
) -> None:
    _, proj, _ = _project_with_device(tmp_path)
    (device,) = proj.devices
    ref = next(
        r
        for r in device.dynamic_ui.indexer.parameter_refs  # type: ignore[union-attr]
        if r.endswith("_P-2_R-53")
    )
    assert ref not in {p.ref_id for p in _parameters(device.get_ui())}
    assert proj._apply_params(device.node_id, [(ref, "1")]) == 1
    assert (
        proj.history()[0].display_text
        == "Set 1.1.1 Button: _Allg_Hardware Type_4fach_Komfort = '1'"
    )
    proj.close()
