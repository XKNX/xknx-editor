"""The parameter copies of an Eelectron DALI gateway's gc16 backups stay in step with them.

The application below is made up for the test. It has the module names, the parameter names and
the read-only group parameter of the gateway's application, with two groups and two ECGs on the
first channel and one ECG on the second.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.tests.gc16_support import (
    BLOB,
    NAME,
    SECOND,
    _gateway,
)
from editor_gui.plugins.project.tests.gc16_support import gateway as gateway
from editor_gui.plugins.project.tests.gc16_support import new_gateway as new_gateway
from xknxeditor.app.plugin_blob_readers.dali_backup import (
    apply_edit,
    gc16,
    parse_device,
)
from xknxeditor.app.programming_dali import (
    GatewayTables,
    persist_dali_backup,
    prepare_dali_replacement,
)
from xknxeditor.dali.model import (
    DaliBusState,
    EcgAssignment,
    EcgState,
    Scene,
    Template,
    TemplateCommand,
)
from xknxeditor.dali.profiles import profile_for
from xknxeditor.dali.project_persistence import patch_assignments_in_blob


def _ref(device, module: int, number: int, parameter: str) -> str:
    prefix = device.app.id
    instance = next(
        i
        for i, _ in device.get_module_instances()
        if i.startswith(f"{prefix}_MD-{module}_M-{number}")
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


@pytest.mark.parametrize(
    "app_id",
    [
        "M-0048_A-DA22-21-9D41-O00EF",
        "M-0048_A-DA23-21-174E-O00EF",
        "M-0064_A-7312-40-C823-O00EF",
        "M-0064_A-7312-11-E511-O00EF",
        "M-0064_A-7312-10-5233-O00EF",
        "M-0064_A-7313-11-A4B6-O00EF",
        "M-00EF_A-DA22-11-9CCD",
        "M-00EF_A-DA23-11-6593",
        "M-00B6_A-DA22-11-489B-O00EF",
        "M-00B6_A-DA23-11-18C6-O00EF",
        "M-019C_A-C030-11-DF04-O00EF",
        "M-019C_A-C02F-40-462D-O00EF",
        "M-019C_A-C030-40-B402-O00EF",
        "M-006C_A-C02F-40-06FB-O00EF",
    ],
)
def test_read_only_gateway_keeps_saved_blob_untouched_by_parameter_and_backup_edits(
    tmp_path, monkeypatch, app_id
):
    with _gateway(tmp_path, monkeypatch, NAME, SECOND, app_id=app_id) as (
        project,
        node,
    ):
        device = project.find_device_by_node_id(node)
        cursor = project.cursor

        # Normal parameter edits update the parameters without rewriting the read-only blob.
        project.edit_params(
            device,
            [
                (_ref(device, 1, 1, "DCA1-Description"), "Kitchen"),
                (_ref(device, 2, 2, "DCE1-ECGType"), "8"),
                (
                    device.dynamic_ui.find_parameter_ref(
                        "name", "1PROP-TEMPLATE_MODE.1"
                    ),
                    "0",
                ),
            ],
        )
        device = project.find_device_by_node_id(node)
        assert (
            device.get_param_value(_ref(device, 1, 1, "DCA1-Description")) == "Kitchen"
        )
        assert project.device_binary_data(device, NAME) == BLOB
        assert project.device_binary_data(device, SECOND) == BLOB
        assert project.cursor == cursor + 1

        # Direct backup edits via service, strict persist, and panel handler are refused.
        ref = f"dali_backup:{NAME}:groups:1:description"
        changed = apply_edit(BLOB, ref, "Landing")
        with pytest.raises(ValueError, match="read-only"):
            project.edit_dali_backup(device, NAME, BLOB, ref, "Landing")
        with pytest.raises(ValueError, match="read-only"):
            project.persist_dali_backup(device, NAME, changed, strict=True)
        plugin = ProjectPlugin.__new__(ProjectPlugin)
        plugin._api = SimpleNamespace(
            project=project,
            log=SimpleNamespace(
                info=lambda *_a, **_k: None, warning=lambda *_a, **_k: None
            ),
            tell_refused=lambda *_a, **_k: None,
        )  # pyright: ignore[reportAttributeAccessIssue]
        with pytest.raises(ValueError, match="read-only"):
            plugin.handle_param_change(device, ref, "Landing", raise_on_error=True)
        assert (
            project.device_binary_data(project.find_device_by_node_id(node), NAME)
            == BLOB
        )
        assert project.cursor == cursor + 1

        # Bus commissioning persistence is refused, while recovery (strict=False) still stores a blob.
        scan = DaliBusState(channel=0, ecgs=[EcgState(slot=0, present=True)])
        assert not persist_dali_backup(
            project,
            device,
            scan,
            [],
            [],
            0,
            label="test",
        )
        project.persist_dali_backup(device, NAME, changed, strict=False)
        assert (
            project.device_binary_data(project.find_device_by_node_id(node), NAME)
            == changed
        )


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


def _plan_mode(project, node, mode: str):
    """Plan ``mode`` for the first template."""
    device = project.find_device_by_node_id(node)
    ref = device.dynamic_ui.find_parameter_ref("name", "1PROP-TEMPLATE_MODE.1")
    project.edit_params(device, [(ref, mode)])
    device = project.find_device_by_node_id(node)
    assert not device.binary_data
    return device, ref


def _templates(*commands: TemplateCommand) -> list[Template]:
    """As read from the gateway: a template without an action has no mode there."""
    rows = [Template(index, mode=1) for index in range(16)]
    rows[0].commands = list(commands)
    return rows


ACTION = TemplateCommand(1, 7, 0, bytes((255, 0, 0, 0)), 0, 127)


@pytest.mark.parametrize("commands", [(), (ACTION,)], ids=["no action", "action"])
@pytest.mark.parametrize(
    ("planned", "name"), [("0", "Disabled"), ("1", "Enabled"), ("2", "Controlled")]
)
def test_the_first_blob_leaves_the_planned_template_modes(
    new_gateway, planned, name, commands
):
    """Setting the mode parameter could hide a group object and remove its links."""
    project, node = new_gateway
    device, ref = _plan_mode(project, node, planned)
    assert persist_dali_backup(
        project,
        device,
        DaliBusState(0),
        [],
        [],
        0,
        label="Groups",
        gateway=GatewayTables(
            [Scene(i, knx_scene=i + 1) for i in range(16)], _templates(*commands)
        ),
    )
    device = project.find_device_by_node_id(node)
    assert device.get_param_value(ref) == planned
    row = _row(project, node, NAME, "templates/Tpl[@index='0']")
    # With an action it is the gateway's mode, else the planned one, as after Recover.
    assert row.get("mode") == ("Enabled" if commands else name)
    # The application has no parameter for the other templates.
    assert (
        _row(project, node, NAME, "templates/Tpl[@index='1']").get("mode") == "Disabled"
    )


async def test_a_replacement_without_a_blob_saves_what_can_be_programmed(
    tmp_path, monkeypatch
):
    from xknxeditor.dali.configuration import compile_configuration

    schneider = "M-0064_A-7313-40-94C6"
    with _gateway(tmp_path, monkeypatch, app_id=schneider) as (project, node):
        device, _ = _plan_mode(project, node, "2")
    read = _templates()
    read[1] = Template(1, 1, groups=(1,), ecgs=(3, 4), commands=[ACTION])
    lamps = [
        EcgState(3, True, 6, ets_ecg_index=3, group_index=2),
        EcgState(4, True, 6, ets_ecg_index=4, group_index=16),
    ]
    commissioner = SimpleNamespace(
        connection=SimpleNamespace(profile=profile_for(device.app.id), channel=0),
        replace_ecg=AsyncMock(return_value=DaliBusState(0, ecgs=lamps)),
        read_scenes=AsyncMock(return_value=[]),
        read_templates=AsyncMock(return_value=read),
    )
    _, data = await prepare_dali_replacement(device).execute(commissioner)
    saved = compile_configuration(data).templates
    assert [template.mode for template in saved[:3]] == [2, 1, 0]
    assert (saved[1].groups, saved[1].ecgs) == ((1,), (4,))


def test_a_planned_mode_reaches_its_parameter_in_one_step(gateway):
    from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro import Edit

    project, node = gateway

    def modes():
        device = project.find_device_by_node_id(node)
        return [
            device.get_param_value(
                device.dynamic_ui.find_parameter_ref("name", f"{n}PROP-TEMPLATE_MODE.1")
            )
            for n in (1, 2)
        ]

    cursor, before = project.cursor, modes()
    data = project.edit_e64pro(
        project.find_device_by_node_id(node),
        BLOB,
        Edit("templates", "0", "header", field="mode", value="Controlled"),
        1,
    )
    assert project.cursor == cursor + 1
    assert modes() == [before[0], "2"]
    device = project.find_device_by_node_id(node)
    assert project.device_binary_data(device, NAME) == BLOB
    assert project.device_binary_data(device, SECOND) == data
    project.undo()
    assert modes() == before


def _planning(project, node, channel: int = 0):
    entry = project.dali_channel_data(project.find_device_by_node_id(node), channel)
    assert entry is not None
    return entry


def test_planning_starts_with_what_the_parameters_hold(new_gateway):
    from xknxeditor.dali.configuration import compile_configuration

    project, node = new_gateway
    device, _ = _plan_mode(project, node, "2")
    project.edit_params(
        device,
        [
            (_ref(device, 1, 2, "DCA1-Description"), "Hall"),
            (_ref(device, 2, 1, "DCE1-Description"), "Lamp"),
            (_ref(device, 2, 1, "DCE1-GroupAssign"), "1"),
        ],
    )
    name, data, _, saved = _planning(project, node)
    assert (name, saved) == (NAME, False)
    root = parse_device(data)
    assert root is not None
    assert root.get("version") == "4.0.0.0"
    # What a new project of the DCA has where nothing is planned.
    assert [dict(e.attrib) for e in root.findall("groups/Group")[:2]] == [
        {"index": "0"},
        {"index": "1", "description": "Hall"},
    ]
    assert [e.get("groupindex") for e in root.findall("ecgs/ECG")[:3]] == [
        "1",
        "255",  # the parameter's 32: in no group
        "255",
    ]
    assert root.findall("ecgs/ECG")[0].get("description") == "Lamp"
    assert root.findall("templates/Tpl")[0].get("mode") == "Controlled"
    assert [e.get("knxScene") for e in root.findall("scenes/Scene")] == [
        str(n) for n in range(1, 17)
    ]
    plan = compile_configuration(data)
    assert not plan.assignments
    assert not any(s.values for s in plan.scenes)
    assert not any(t.commands or t.groups or t.ecgs for t in plan.templates)
    # Looking at it saves nothing.
    assert not project.find_device_by_node_id(node).binary_data


@pytest.mark.parametrize(
    ("value", "first"), [("0", "Disabled"), ("1", "Enabled"), ("2", "Controlled")]
)
def test_new_templates_run_unless_their_parameter_says_otherwise(
    new_gateway, value, first
):
    """As in the files of the app; a planned action would wait for a change of the mode else."""
    from xknxeditor.dali.configuration import compile_configuration

    project, node = new_gateway
    _plan_mode(project, node, value)
    data = _planning(project, node)[1]
    root = parse_device(data)
    assert root is not None
    # Only the first template has a parameter for its mode here.
    modes = [e.get("mode") for e in root.findall("templates/Tpl")]
    assert modes == [first] + ["Enabled"] * 15
    assert [t.mode for t in compile_configuration(data).templates[:2]] == [
        int(value),
        1,
    ]


def test_the_first_edit_saves_the_data_and_its_parameter_in_one_step(new_gateway):
    from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro import Edit

    project, node = new_gateway
    device, ref = _plan_mode(project, node, "2")
    others = {
        r: device.get_param_value(r) for r in gc16.bindings(device, 0).values()
    } | {ref: "0"}
    data, cursor = _planning(project, node)[1], project.cursor
    planned = project.edit_e64pro(
        device,
        data,
        [
            Edit("templates", "0", "header", field="mode", value="Disabled"),
            Edit("templates", "0", "member", target="groups", index="1", value="True"),
            Edit("templates", "0", "add"),
        ],
    )
    assert project.cursor == cursor + 1
    device = project.find_device_by_node_id(node)
    assert project.device_binary_data(device, NAME) == planned
    assert _planning(project, node)[1::2] == (planned, True)
    # Only the mode that was changed reaches its parameter.
    assert {r: device.get_param_value(r) for r in others} == others
    project.undo()
    device = project.find_device_by_node_id(node)
    assert not device.binary_data
    assert device.get_param_value(ref) == "2"
    assert _planning(project, node)[1::2] == (data, False)


def test_an_edit_that_changes_nothing_saves_nothing(new_gateway):
    from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro import Edit

    project, node = new_gateway
    cursor = project.cursor
    data = _planning(project, node)[1]
    same = Edit("scenes", "2", "header", field="knxScene", value="3")
    assert project.edit_e64pro(project.find_device_by_node_id(node), data, same) == data
    assert project.cursor == cursor
    assert not project.find_device_by_node_id(node).binary_data


def test_a_scan_keeps_what_was_planned_before_it(new_gateway):
    """The lamps found are added to data that planning started, as to any saved data."""
    from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro import Edit

    project, node = new_gateway
    project.edit_e64pro(
        project.find_device_by_node_id(node),
        _planning(project, node)[1],
        [
            Edit("scenes", "0", "add", target="groups", index="0"),
            Edit("templates", "3", "add"),
        ],
    )
    assert persist_dali_backup(
        project,
        project.find_device_by_node_id(node),
        DaliBusState(0, ecgs=[EcgState(3, True, 6, ets_ecg_index=1, group_index=0)]),
        [EcgAssignment(3, 1, 0)],
        [],
        0,
        label="Groups",
    )
    assert _row(project, node, NAME, "scenes/Scene[@index='0']/SceneItem") is not None
    assert (
        _row(project, node, NAME, "templates/Tpl[@index='3']/Commands/TplCmd")
        is not None
    )
    lamp = _row(project, node, NAME, "ecgs/ECG[@index='1']")
    assert (lamp.get("short-address"), lamp.get("groupindex")) == ("3", "0")
