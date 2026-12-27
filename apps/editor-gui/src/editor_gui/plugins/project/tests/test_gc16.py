"""The parameter copies of an Eelectron DALI gateway's gc16 backups stay in step with them.

The application below is made up for the test. It has the module names, the parameter names and
the read-only group parameter of the gateway's application, with two groups and two ECGs on the
first channel and one ECG on the second.
"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.tests.gc16_support import APP, BLOB, NAME, SECOND
from editor_gui.plugins.project.tests.gc16_support import gateway as gateway
from xknxeditor.app.plugin_blob_readers.dali_backup import (
    apply_edit,
    gc16,
    parse_device,
)
from xknxeditor.dali.model import EcgAssignment
from xknxeditor.dali.project_persistence import patch_assignments_in_blob


def _ref(device, module: int, number: int, parameter: str) -> str:
    instance = next(
        i
        for i, _ in device.get_module_instances()
        if i.startswith(f"{APP}_MD-{module}_M-{number}")
    )
    return device.dynamic_ui.find_parameter_ref("name", parameter, instance)


def _row(project, node, name: str, path: str):
    root = parse_device(
        project.device_binary_data(project.find_device_by_node_id(node), name)
    )
    assert root is not None and root.get("version") == "4.0.0.0"
    return root.find(path)


def test_blob_names_give_the_channel():
    assert gc16.channel_of(NAME) == 0
    assert gc16.channel_of(SECOND) == 1
    assert gc16.channel_of("Dalie64-Backup-Store") is None
    assert gc16.channel_of(NAME + ".x") is None


def test_description_edit_sets_the_parameter_of_its_channel_in_one_step(
    gateway, monkeypatch
):
    project, node = gateway
    device = project.find_device_by_node_id(node)
    group = _ref(device, 1, 2, "DCA1-Description")
    first = _ref(device, 2, 1, "DCE1-Description")
    second = _ref(device, 3, 1, "DCE1-Description")
    cursor = project.cursor

    changed = apply_edit(BLOB, f"dali_backup:{NAME}:groups:1:description", "Landing")
    parser = Mock(wraps=parse_device)
    monkeypatch.setattr(gc16, "parse_device", parser)
    project.persist_dali_backup(device, NAME, changed)
    # The other channel has no bindings to the edited parameter.
    assert [call.args[0] for call in parser.call_args_list] == [changed, BLOB]
    device = project.find_device_by_node_id(node)
    assert device.get_param_value(group) == "Landing"
    assert project.cursor == cursor + 1
    project.undo()
    device = project.find_device_by_node_id(node)
    assert project.device_binary_data(device, NAME) == BLOB
    assert device.get_param_value(group) == ""
    project.redo()

    # The same ECG number on the second channel is another module.
    device = project.find_device_by_node_id(node)
    project.persist_dali_backup(
        device,
        SECOND,
        apply_edit(BLOB, f"dali_backup:{SECOND}:ecgs:0:description", "Spot"),
    )
    device = project.find_device_by_node_id(node)
    assert device.get_param_value(second) == "Spot"
    assert device.get_param_value(first) == ""
    assert (
        _row(project, node, SECOND, "ecgs/ECG[@index='0']").get("description") == "Spot"
    )


def test_edit_of_current_blob_parses_once_and_guards_against_newer_edits(
    gateway, monkeypatch
):
    from xknxeditor.app.plugin_blob_readers import dali_backup

    project, node = gateway
    device = project.find_device_by_node_id(node)
    ref = f"dali_backup:{NAME}:groups:1:description"
    previous_step = project.cursor
    expected = apply_edit(BLOB, ref, "Landing")
    parser = Mock(wraps=parse_device)
    monkeypatch.setattr(dali_backup, "parse_device", parser)
    project.edit_dali_backup(device, NAME, BLOB, ref, "Landing")
    parser.assert_called_once_with(BLOB)
    current = project.find_device_by_node_id(node)
    assert project.device_binary_data(current, NAME) == expected
    assert project.device_binary_data(current, SECOND) == BLOB
    assert current.get_param_value(_ref(current, 1, 2, "DCA1-Description")) == "Landing"
    with pytest.raises(ValueError, match="changed"):
        project.edit_dali_backup(device, NAME, BLOB, ref, "Stale")
    assert project.cursor == previous_step + 1
    assert project.undo()
    current = project.find_device_by_node_id(node)
    assert project.device_binary_data(current, NAME) == BLOB
    assert current.get_param_value(_ref(current, 1, 2, "DCA1-Description")) == ""


def test_assignment_sets_the_read_only_group_parameter(gateway):
    project, node = gateway
    device = project.find_device_by_node_id(node)
    blob = patch_assignments_in_blob(
        BLOB, [EcgAssignment(slot=3, ets_index=1, group_index=2)]
    )
    project.persist_dali_backup(device, NAME, blob)
    device = project.find_device_by_node_id(node)
    assert device.get_param_value(_ref(device, 2, 2, "DCE1-GroupAssign")) == "2"
    assert device.get_param_value(_ref(device, 2, 1, "DCE1-GroupAssign")) == "32"
    assert device.get_param_value(_ref(device, 3, 1, "DCE1-GroupAssign")) == "32"


def test_a_value_the_parameter_does_not_take_changes_nothing(gateway):
    project, node = gateway
    device = project.find_device_by_node_id(node)
    cursor = project.cursor
    blob = apply_edit(BLOB, f"dali_backup:{NAME}:groups:1:description", "x" * 31)
    with pytest.raises(ValueError):
        project.persist_dali_backup(device, NAME, blob, strict=True)
    assert project.cursor == cursor
    device = project.find_device_by_node_id(node)
    assert project.device_binary_data(device, NAME) == BLOB
    assert device.get_param_value(_ref(device, 1, 2, "DCA1-Description")) == ""


def test_a_refused_panel_edit_is_raised_when_asked_and_told_otherwise(gateway):
    # The panel and the MCP tool ask for the error so they can give the reason; the default
    # tells it.
    project, node = gateway
    warnings = []
    told = []
    plugin = ProjectPlugin.__new__(ProjectPlugin)
    log = SimpleNamespace(
        info=lambda *_a, **_k: None, warning=lambda *a, **_k: warnings.append(a)
    )
    plugin._api = SimpleNamespace(project=project, log=log, tell_refused=told.append)  # pyright: ignore[reportAttributeAccessIssue]
    ref = f"dali_backup:{NAME}:groups:1:description"
    with pytest.raises(ValueError, match="30"):
        plugin.handle_param_change(
            project.find_device_by_node_id(node), ref, "x" * 31, raise_on_error=True
        )
    plugin.handle_param_change(project.find_device_by_node_id(node), ref, "x" * 31)
    assert warnings == [("dali backup edit rejected",)]
    assert len(told) == 1 and "30" in told[0]
    assert (
        project.device_binary_data(project.find_device_by_node_id(node), NAME) == BLOB
    )


def test_parameter_edits_reach_the_blob_of_their_channel(gateway):
    project, node = gateway
    device = project.find_device_by_node_id(node)
    cursor = project.cursor
    project.edit_params(
        device,
        [
            (_ref(device, 1, 1, "DCA1-Description"), "Kitchen"),
            (_ref(device, 2, 2, "DCE1-ECGType"), "8"),
            (
                device.dynamic_ui.find_parameter_ref("name", "1PROP-TEMPLATE_MODE.1"),
                "0",
            ),
        ],
    )
    assert project.cursor == cursor + 1
    assert (
        _row(project, node, NAME, "groups/Group[@index='0']").get("description")
        == "Kitchen"
    )
    assert _row(project, node, NAME, "ecgs/ECG[@index='1']").get("type") == "8"
    assert (
        _row(project, node, NAME, "templates/Tpl[@index='0']").get("mode") == "Disabled"
    )
    device = project.find_device_by_node_id(node)
    assert project.device_binary_data(device, SECOND) == BLOB

    # A group without a description has no attribute, as the DCA writes it.
    project.edit_params(device, [(_ref(device, 1, 1, "DCA1-Description"), "")])
    assert (
        "description"
        not in _row(project, node, NAME, "groups/Group[@index='0']").attrib
    )
    project.undo()
    project.undo()
    device = project.find_device_by_node_id(node)
    assert project.device_binary_data(device, NAME) == BLOB


def test_a_run_on_the_bus_is_recorded_even_where_a_parameter_refuses(gateway):
    project, node = gateway
    device = project.find_device_by_node_id(node)
    # Group 6 is not among the values the made-up application offers; ECG 1 goes to group 2.
    blob = patch_assignments_in_blob(
        BLOB,
        [
            EcgAssignment(slot=3, ets_index=1, group_index=5),
            EcgAssignment(slot=4, ets_index=0, group_index=1),
        ],
    )
    project.persist_dali_backup(device, NAME, blob)
    device = project.find_device_by_node_id(node)
    assert project.device_binary_data(device, NAME) == blob
    assert device.get_param_value(_ref(device, 2, 2, "DCE1-GroupAssign")) == "32"
    assert device.get_param_value(_ref(device, 2, 1, "DCE1-GroupAssign")) == "1"
