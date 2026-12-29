"""What an application update cannot carry over is named, in a dialog that stays open and in the
result of the MCP tool; the descriptions of the group objects it carries over stay."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _data
from fastmcp import Client
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.application_update_loss_support import (
    CHANGED,
    SAME,
    DialogFrames,
    UpdateSetup,
)
from editor_gui.plugins.project.ui.update_loss import UpdateLossDialog
from editor_gui.tests.mcp.server_support import _build_project_plugin
from xknxeditor.app.plugins.project.application_update import (
    ApplicationUpdateLoss,
    LostParameter,
)
from xknxeditor.app.plugins.project.service import RemovedLink
from xknxeditor.app.plugins.project.service_mixins.app_change import (
    ApplicationUpdates,
    DeviceUpdate,
    UpdateApplicationResult,
)
from xknxeditor.app.plugins.project.tests.application_update_defaults_support import (
    NEW_PROGRAM,
    OLD,
)
from xknxeditor.proj.models import ComObject as ComObjectRow


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[UpdateSetup]:
    made = UpdateSetup(tmp_path, monkeypatch)
    yield made
    made.project.close()


def test_the_same_objects_keep_everything(setup: UpdateSetup) -> None:
    setup.new_version(SAME)
    setup.link_and_describe()
    setup.set({1: "1"})
    before = setup.objects()
    assert not setup.update()
    assert setup.after == before
    assert [text for _, text, _ in before] == ["Hall 1", "Hall 2", "Hall 3"]


def test_objects_of_another_size_or_missing_are_named(setup: UpdateSetup) -> None:
    setup.new_version(CHANGED)
    setup.link_and_describe()
    address = setup.project.devices[0].individual_address
    names = [f"{address} #{n} Object {n}" for n in (2, 3)]
    assert setup.update() == ApplicationUpdateLoss(
        links=tuple(
            RemovedLink(name, f"0/0/{n} Light")
            for n, name in zip((2, 3), names, strict=True)
        ),
        group_objects=tuple(names),
    )
    assert [text for _, text, _ in setup.after] == ["Hall 1", None]


def test_an_object_without_anything_of_its_own_is_no_loss(setup: UpdateSetup) -> None:
    setup.new_version(CHANGED)
    assert not setup.update()


def test_hidden_objects_of_two_channels_are_told_apart(setup: UpdateSetup) -> None:
    """Channels of the same module, which the device does not show now, share the ref id."""
    setup.new_version(SAME)
    instances = [f"MD-1_M-{n}_MI-1_O-9_R-9" for n in (1, 2)]
    ref_id = f"{OLD}_MD-1_O-9_R-9"
    row = setup.row
    for instance in (*instances, ""):
        row.com_objects.append(
            ComObjectRow(
                ref_id=ref_id, instance_ref_id=instance, description_override="Hall"
            )
        )
    lost = setup.update()
    assert lost == ApplicationUpdateLoss(group_objects=(*instances, ref_id))


def test_changed_parameters_the_new_version_does_not_take_are_named(
    setup: UpdateSetup,
) -> None:
    # 2 is missing and 4 has fewer options in the new version; 3 is missing, but had its default.
    setup.new_version(SAME, {1: 3, 4: 2})
    setup.set({1: "2", 2: "1", 3: "0", 4: "2"})
    lost = setup.update()
    assert lost == ApplicationUpdateLoss(
        parameters=(
            LostParameter("General > Setting 2", "On"),
            LostParameter("General > Setting 4", "Timed"),
        )
    )


def test_names_and_plug_in_data_are_named(setup: UpdateSetup) -> None:
    setup.new_version(SAME)
    setup.set({1: "1"})
    project = setup.project
    assert project._pid is not None
    project._svc.upsert_device_binary_data(
        project._pid, setup.row.id, "BLOB_PARA", b"1"
    )
    project._svc.set_device_addin_data(
        project._pid, setup.row.id, "M0008-A0001", {"a": b"1", "b": b"2"}
    )
    # Both come in with an imported project.
    setup.row.parameters[0].customized_text = "Ceiling light"
    setup.row.extra_subtrees = {
        "ChannelInstances": '<ChannelInstances><ChannelInstance RefId="CH-1" Name="Hall" />'
        '<ChannelInstance RefId="CH-2" /></ChannelInstances>'
    }
    assert setup.update() == ApplicationUpdateLoss(
        parameters=(LostParameter("General > Setting 1", "Ceiling light"),),
        channels=("Hall",),
        plugin_data=("BLOB_PARA", "M0008-A0001"),
    )


async def test_the_mcp_result_names_the_same(setup: UpdateSetup) -> None:
    setup.new_version(CHANGED, {1: 3})
    setup.link_and_describe()
    setup.set({2: "1"})
    async with Client(build_server(setup.ctx)) as client:
        result = await _data(client, "project_update_application", node_id=setup.row.id)
    address = setup.project.devices[0].individual_address
    names = [f"{address} #{n} Object {n}" for n in (2, 3)]
    assert result["removed"] == {
        "parameters": [{"parameter": "General > Setting 2", "value": "On"}],
        "links": [
            {"group_object": names[0], "group_address": "0/0/2 Light"},
            {"group_object": names[1], "group_address": "0/0/3 Light"},
        ],
        "group_objects": names,
        "channels": [],
        "plugin_data": [],
    }


@pytest.fixture
def window(monkeypatch: pytest.MonkeyPatch) -> Iterator[DialogFrames]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield DialogFrames(monkeypatch)
    imgui.destroy_context(context)


def test_the_editor_names_the_loss_until_it_is_closed(
    setup: UpdateSetup, window: DialogFrames
) -> None:
    plugin = _build_project_plugin(setup.ctx.api)
    dialog = plugin._update_loss_dialog
    setup.new_version(SAME)
    setup.link_and_describe()
    (device,) = setup.project.devices
    plugin._update_applications([device.node_id])
    assert setup.row.hardware2program_ref_id == NEW_PROGRAM
    assert not any(window.frame(dialog) for _ in range(3))

    assert setup.project.undo()
    setup.new_version(CHANGED)
    (device,) = setup.project.devices
    plugin._update_applications([device.node_id])
    for _ in range(5):
        shown = window.frame(dialog)
    assert S.UPDATE_APP_LOST in shown
    link = f"{device.individual_address} #2 Object 2: 0/0/2 Light"
    assert link in shown
    window.frame(dialog, answer=1)
    assert not any(window.frame(dialog) for _ in range(3))


def _made(node_id: int, name: str, loss: ApplicationUpdateLoss) -> ApplicationUpdates:
    result = UpdateApplicationResult(new_version=2, kept=0, dropped=1, lost=loss)
    return ApplicationUpdates((DeviceUpdate(node_id, name, result),))


def test_each_update_is_told_and_another_project_ends_it(window: DialogFrames) -> None:
    dialog = UpdateLossDialog()
    dialog.open(_made(1, "1.1.1 A", ApplicationUpdateLoss(channels=("Hall",))))
    dialog.open(_made(2, "1.1.2 B", ApplicationUpdateLoss(plugin_data=("BLOB_PARA",))))
    done = S.UPDATE_APP_DONE(1).format(count=1)
    window.frame(dialog)
    channels = S.CHANGE_APP_LOSS_CHANNELS.format(count=1)
    assert window.frame(dialog) == [
        done,
        S.UPDATE_APP_LOST,
        "1.1.1 A",
        channels,
        "Hall",
    ]
    window.frame(dialog, answer=1)
    window.frame(dialog)
    assert window.frame(dialog) == [
        done,
        S.UPDATE_APP_LOST,
        "1.1.2 B",
        S.EDITOR_TAB_PLUGIN_PARAMS,
        "BLOB_PARA",
    ]
    dialog.cancel()
    window.frame(dialog)
    assert window.frame(dialog) == []
