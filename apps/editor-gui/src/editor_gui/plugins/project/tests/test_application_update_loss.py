"""What an application update cannot carry over is named, in a dialog that stays open and in the
result of the MCP tool; the descriptions of the group objects it carries over stay."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import update_loss
from editor_gui.plugins.project.ui.update_loss import UpdateLossDialog
from editor_gui.tests.mcp.server_support import _build_project_plugin
from xknxeditor.app.plugins.project.application_update import (
    ApplicationUpdateLoss,
    LostParameter,
)
from xknxeditor.app.plugins.project.service import ProjectService, RemovedLink
from xknxeditor.app.plugins.project.tests.application_update_defaults_support import (
    NEW,
    NEW_PROGRAM,
    OLD,
    OLD_PROGRAM,
    target,
)
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.proj.models import ComObject as ComObjectRow
from xknxeditor.proj.models import Device as DeviceRow

_SAME = {1: "1 Bit", 2: "1 Bit", 3: "1 Bit"}
_CHANGED = {1: "1 Bit", 2: "1 Byte"}
_OPTIONS = ("Off", "On", "Timed")


def _application(
    app: str, version: int, objects: dict[int, str], parameters: dict[int, int]
) -> Any:
    """An application with the group objects ``objects`` (number: size) and the parameters
    ``parameters`` (number: how many of the options it has)."""

    def each(text: str, numbers: dict[int, Any]) -> str:
        return "".join(text.format(app=app, n=n, v=v) for n, v in numbers.items())

    types = "".join(
        f'<ParameterType Id="{app}_PT-{n}" Name="Mode{n}">'
        '<TypeRestriction Base="Value" SizeInBit="8">'
        + "".join(
            f'<Enumeration Text="{text}" Value="{value}" Id="{app}_PT-{n}_EN-{value}" />'
            for value, text in enumerate(_OPTIONS[:count])
        )
        + "</TypeRestriction></ParameterType>"
        for n, count in parameters.items()
    )
    xml = f"""<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
<ApplicationProgram Id="{app}" ApplicationNumber="14" ApplicationVersion="{version}"
    ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Update loss"
    LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
    DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
<Static>
<Code><AbsoluteSegment Id="{
        app
    }_AS-0000" Address="0" Size="7"><Data>AAAAAAAAAA==</Data></AbsoluteSegment></Code>
<ParameterTypes>{types}</ParameterTypes>
<Parameters>{
        each(
            '<Parameter Id="{app}_P-{n}" Name="Parameter{n}" ParameterType="{app}_PT-{n}"'
            ' Text="Setting {n}" Value="0" />',
            parameters,
        )
    }</Parameters>
<ParameterRefs>{
        each('<ParameterRef Id="{app}_P-{n}_R-{n}" RefId="{app}_P-{n}" />', parameters)
    }</ParameterRefs>
<ComObjectTable>{
        each(
            '<ComObject Id="{app}_O-{n}" Name="Object {n}" Text="Object {n}" Number="{n}"'
            ' FunctionText="Switch" ObjectSize="{v}" ReadFlag="Disabled" WriteFlag="Enabled"'
            ' CommunicationFlag="Enabled" TransmitFlag="Enabled" UpdateFlag="Disabled"'
            ' ReadOnInitFlag="Disabled" />',
            objects,
        )
    }</ComObjectTable>
<ComObjectRefs>{
        each('<ComObjectRef Id="{app}_O-{n}_R-{n}" RefId="{app}_O-{n}" />', objects)
    }</ComObjectRefs>
</Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{app}_PB-1" Text="General">{
        each('<ParameterRefRef RefId="{app}_P-{n}_R-{n}" />', parameters)
    }{each('<ComObjectRefRef RefId="{app}_O-{n}_R-{n}" />', objects)}</ParameterBlock>
</ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""
    return parse_application_xml(xml.encode(), "M-00FA")[0]


class _Setup:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.ctx: McpContext = _build_ctx(tmp_path)
        self.project: ProjectService = self.ctx.api.project
        self.new: Any = None
        self.project.new(tmp_path / "p.xknx")
        old = _application(OLD, 1, _SAME, {1: 3, 2: 3, 3: 3, 4: 3})
        assert self.project.add_device("M-00FA_H-1-1_P-1", OLD_PROGRAM, "A", old)
        monkeypatch.setattr(self.project, "local_update_target", lambda _: target())
        monkeypatch.setattr(
            self.project._catalog,
            "get_application",
            lambda app_id: self.new if app_id == NEW else old,
        )

    @property
    def row(self) -> DeviceRow:
        assert self.project._pid is not None
        (row,) = self.project._svc.devices(self.project._pid)
        return row

    def new_version(
        self, objects: dict[int, str], parameters: dict[int, int] | None = None
    ) -> None:
        self.new = _application(NEW, 2, objects, parameters or {1: 3, 2: 3, 3: 3, 4: 3})

    def link_and_describe(self) -> None:
        """A description, a flag and a link for every group object."""
        (device,) = self.project.devices
        for obj in device.get_visible_com_objects():
            group = self.project.create_group_address(f"0/0/{obj.number}", "Light")
            assert group is not None and obj.db_id is not None
            assert self.project.link_com_object_to_ga(obj.db_id, group)
            self.project.set_com_object_description(
                device, obj.id, f"Hall {obj.number}"
            )

    def set(self, values: dict[int, str]) -> None:
        (device,) = self.project.devices
        self.project.edit_params(
            device, [(f"{OLD}_P-{n}_R-{n}", v) for n, v in values.items()], mode="raw"
        )

    def objects(self) -> list[tuple[str, str | None, list[int]]]:
        return sorted(
            (
                obj.ref_id.partition("_O-")[2],
                obj.description_override,
                [link.group_address_id for link in obj.links],
            )
            for obj in self.row.com_objects
        )

    def update(self) -> ApplicationUpdateLoss:
        """The update; one undo brings everything back."""
        before = self.objects()
        parameters = {p.ref_id: p.value for p in self.row.parameters}
        (device,) = self.project.devices
        result = self.project.update_application(device)
        assert result is not None
        assert self.row.hardware2program_ref_id == NEW_PROGRAM
        self.after = self.objects()
        assert self.project.undo()
        assert self.objects() == before
        assert {p.ref_id: p.value for p in self.row.parameters} == parameters
        return result.lost


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Setup]:
    made = _Setup(tmp_path, monkeypatch)
    yield made
    made.project.close()


def test_the_same_objects_keep_everything(setup: _Setup) -> None:
    setup.new_version(_SAME)
    setup.link_and_describe()
    setup.set({1: "1"})
    before = setup.objects()
    assert not setup.update()
    assert setup.after == before
    assert [text for _, text, _ in before] == ["Hall 1", "Hall 2", "Hall 3"]


def test_objects_of_another_size_or_missing_are_named(setup: _Setup) -> None:
    setup.new_version(_CHANGED)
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


def test_an_object_without_anything_of_its_own_is_no_loss(setup: _Setup) -> None:
    setup.new_version(_CHANGED)
    assert not setup.update()


def test_hidden_objects_of_two_channels_are_told_apart(setup: _Setup) -> None:
    """Channels of the same module, which the device does not show now, share the ref id."""
    setup.new_version(_SAME)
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
    setup: _Setup,
) -> None:
    # 2 is missing and 4 has fewer options in the new version; 3 is missing, but had its default.
    setup.new_version(_SAME, {1: 3, 4: 2})
    setup.set({1: "2", 2: "1", 3: "0", 4: "2"})
    lost = setup.update()
    assert lost == ApplicationUpdateLoss(
        parameters=(
            LostParameter("General > Setting 2", "On"),
            LostParameter("General > Setting 4", "Timed"),
        )
    )


def test_names_and_plug_in_data_are_named(setup: _Setup) -> None:
    setup.new_version(_SAME)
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


async def test_the_mcp_result_names_the_same(setup: _Setup) -> None:
    setup.new_version(_CHANGED, {1: 3})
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


class _Window:
    """The frames of the dialog: the texts it shows."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.texts: list[str] = []
        self.answer: int | None = None
        wrapped, buttons = imgui.text_wrapped, update_loss.dialog_buttons

        def text_wrapped(text: str) -> None:
            self.texts.append(text)
            wrapped(text)

        def dialog_buttons(*labels: str) -> int | None:
            buttons(*labels)
            return self.answer

        monkeypatch.setattr(update_loss.imgui, "text_wrapped", text_wrapped)
        monkeypatch.setattr(update_loss, "dialog_buttons", dialog_buttons)

    def frame(self, dialog: UpdateLossDialog, answer: int | None = None) -> list[str]:
        self.answer = answer
        self.texts.clear()
        imgui.new_frame()
        dialog.render()
        imgui.end_frame()
        return list(self.texts)


@pytest.fixture
def window(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Window]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield _Window(monkeypatch)
    imgui.destroy_context(context)


def test_the_editor_names_the_loss_until_it_is_closed(
    setup: _Setup, window: _Window
) -> None:
    plugin = _build_project_plugin(setup.ctx.api)
    dialog = plugin._update_loss_dialog
    setup.new_version(_SAME)
    setup.link_and_describe()
    (device,) = setup.project.devices
    plugin._update_application(device)
    assert setup.row.hardware2program_ref_id == NEW_PROGRAM
    assert not any(window.frame(dialog) for _ in range(3))

    assert setup.project.undo()
    setup.new_version(_CHANGED)
    (device,) = setup.project.devices
    plugin._update_application(device)
    for _ in range(5):
        shown = window.frame(dialog)
    assert S.UPDATE_APP_LOST in shown
    link = f"{device.individual_address} #2 Object 2: 0/0/2 Light"
    assert link in shown
    window.frame(dialog, answer=0)
    assert not any(window.frame(dialog) for _ in range(3))


def test_each_update_is_told_and_another_project_ends_it(window: _Window) -> None:
    dialog = UpdateLossDialog()
    dialog.open("1.1.1 A", ApplicationUpdateLoss(channels=("Hall",)))
    dialog.open("1.1.2 B", ApplicationUpdateLoss(plugin_data=("BLOB_PARA",)))
    window.frame(dialog)
    assert window.frame(dialog) == ["1.1.1 A", S.UPDATE_APP_LOST, "Hall"]
    window.frame(dialog, answer=0)
    window.frame(dialog)
    assert window.frame(dialog) == ["1.1.2 B", S.UPDATE_APP_LOST, "BLOB_PARA"]
    dialog.cancel()
    window.frame(dialog)
    assert window.frame(dialog) == []
