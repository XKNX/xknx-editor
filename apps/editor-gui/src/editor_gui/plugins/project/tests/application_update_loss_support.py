"""A device whose application is updated to a made-up newer version, and the frames of the dialog
that tells what the update did."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from editor_mcp.context import McpContext
from editor_mcp.tests.server_support import _build_ctx
from imgui_bundle import imgui

from editor_gui.plugins.project.ui import update_loss
from editor_gui.plugins.project.ui.update_loss import (
    UpdateLossDialog,
    UpdateResultsDialog,
)
from xknxeditor.app.plugins.project.application_update import ApplicationUpdateLoss
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.application_update_defaults_support import (
    NEW,
    NEW_PROGRAM,
    OLD,
    OLD_PROGRAM,
    target,
)
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.proj.models import Device as DeviceRow

SAME = {1: "1 Bit", 2: "1 Bit", 3: "1 Bit"}
CHANGED = {1: "1 Bit", 2: "1 Byte"}
_OPTIONS = ("Off", "On", "Timed")


def made_application(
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


class UpdateSetup:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.ctx: McpContext = _build_ctx(tmp_path)
        self.project: ProjectService = self.ctx.api.project
        self.new: Any = None
        self.project.new(tmp_path / "p.xknx")
        old = made_application(OLD, 1, SAME, {1: 3, 2: 3, 3: 3, 4: 3})
        assert self.project.add_device("M-00FA_H-1-1_P-1", OLD_PROGRAM, "A", old)
        monkeypatch.setattr(self.project, "local_update_target", self._target)
        monkeypatch.setattr(
            self.project._catalog,
            "get_application",
            lambda app_id: self.new if app_id == NEW else old,
        )

    @staticmethod
    def _target(device: Any) -> Any:
        return target() if device.app is not None and device.app.id == OLD else None

    @property
    def row(self) -> DeviceRow:
        assert self.project._pid is not None
        (row,) = self.project._svc.devices(self.project._pid)
        return row

    def new_version(
        self, objects: dict[int, str], parameters: dict[int, int] | None = None
    ) -> None:
        self.new = made_application(
            NEW, 2, objects, parameters or {1: 3, 2: 3, 3: 3, 4: 3}
        )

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


class DialogFrames:
    """The frames of the dialog: the texts it shows."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.texts: list[str] = []
        self.answer: int | None = None
        self.buttons: tuple[str, ...] = ()
        wrapped, buttons = imgui.text_wrapped, update_loss.dialog_buttons

        def text_wrapped(text: str) -> None:
            self.texts.append(text)
            wrapped(text)

        def dialog_buttons(*labels: str, **options: Any) -> int | None:
            self.buttons = labels
            buttons(*labels, **options)
            return self.answer

        monkeypatch.setattr(update_loss.imgui, "text_wrapped", text_wrapped)
        monkeypatch.setattr(update_loss, "dialog_buttons", dialog_buttons)

    def frame(
        self, dialog: UpdateLossDialog | UpdateResultsDialog, answer: int | None = None
    ) -> list[str]:
        self.answer = answer
        self.texts.clear()
        imgui.new_frame()
        dialog.render()
        imgui.end_frame()
        return list(self.texts)
