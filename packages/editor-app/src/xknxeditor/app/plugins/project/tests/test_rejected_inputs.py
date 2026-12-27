"""An accepted parameter edit builds the device again. An edit that still has the replaced device,
and an input that was rejected before (it stays in its red field and is submitted again after
every edit), have to go on with the new one, or the group objects just added are lost."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.prod.script import ParameterValidationError

APP = "M-00FA_A-0002-01-0000"
_NUMBER = f"{APP}_PT-N"


def _ref(n: int) -> str:
    return f"{APP}_P-{n}_R-{n}"


def _object(n: int) -> str:
    return f"{APP}_O-{n}_R-{n}"


# "Mode" and "Time" each add a group object when they are not 0. A time above 10 needs the mode,
# and "Other" hides the time when it is 9.
_MODE, _TIME, _OTHER = _ref(1), _ref(2), _ref(3)
_MODE_OBJECT, _TIME_OBJECT = _object(1), _object(2)


def _application() -> bytes:
    def parameter(n: int, name: str) -> str:
        return (
            f'<Parameter Id="{APP}_P-{n}" Name="{name}" ParameterType="{_NUMBER}"'
            f' Text="{name}" Value="0" />'
        )

    def com_object(n: int) -> str:
        return (
            f'<ComObject Id="{APP}_O-{n}" Name="O{n}" Text="O{n}" Number="{n}"'
            ' FunctionText="Switch" ObjectSize="1 Bit" ReadFlag="Disabled"'
            ' WriteFlag="Enabled" CommunicationFlag="Enabled" TransmitFlag="Enabled"'
            ' UpdateFlag="Disabled" ReadOnInitFlag="Disabled" />'
        )

    def shown_unless_zero(n: int) -> str:
        return (
            f'<choose ParamRefId="{_ref(n)}"><when test="!=0">'
            f'<ComObjectRefRef RefId="{_object(n)}" /></when></choose>'
        )

    refs = "".join(
        f'<ParameterRef Id="{_ref(n)}" RefId="{APP}_P-{n}" />' for n in (1, 2, 3)
    )
    shown = (
        f'<ParameterRefRef RefId="{_MODE}" /><ParameterRefRef RefId="{_OTHER}" />'
        f'<choose ParamRefId="{_OTHER}"><when test="!=9">'
        f'<ParameterRefRef RefId="{_TIME}" /></when></choose>'
    )
    object_refs = "".join(
        f'<ComObjectRef Id="{_object(n)}" RefId="{APP}_O-{n}" />' for n in (1, 2)
    )
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
<ApplicationProgram Id="{APP}" ApplicationNumber="2" ApplicationVersion="1"
  ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Timer"
  LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
  DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
<Static>
<ParameterTypes><ParameterType Id="{_NUMBER}" Name="N">
<TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="100" />
</ParameterType></ParameterTypes>
<Parameters>{parameter(1, "Mode")}{parameter(2, "Time")}{parameter(3, "Other")}</Parameters>
<ParameterRefs>{refs}</ParameterRefs>
<ComObjectTable>{com_object(1)}{com_object(2)}</ComObjectTable>
<ComObjectRefs>{object_refs}</ComObjectRefs>
<ParameterValidations>
<ParameterValidation Id="{APP}_PV-1" Name="TimeNeedsMode" ValidationFunc="timeNeedsMode">
<Parameters><ParameterRefRef RefId="{_MODE}" AliasName="mode" />
<ParameterRefRef RefId="{_TIME}" AliasName="time" /></Parameters>
</ParameterValidation></ParameterValidations>
<Script>
function timeNeedsMode(input, changed, value) {{
  return input.time &lt;= 10 || input.mode != 0 ? true : "needs the mode";
}}
</Script>
</Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{APP}_PB-1" Text="Main">
{shown}{shown_unless_zero(1)}{shown_unless_zero(2)}
</ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>""".encode()


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    yield service
    service.close()


def _add(proj: ProjectService) -> int:
    app = parse_application_xml(_application(), "M-00FA")[0]
    added = proj.add_device("P-1", "HP-1", "Timer", app)
    assert added is not None
    return added


@pytest.fixture
def node_id(proj: ProjectService) -> int:
    return _add(proj)


def _device(proj: ProjectService, node_id: int) -> Device:
    """The device as the panels see it: built again after an edit."""
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return device


def _reject_time(proj: ProjectService, node_id: int) -> None:
    with pytest.raises(ParameterValidationError):
        proj.set_param(_device(proj, node_id), _TIME, "20")


def _objects(proj: ProjectService, node_id: int) -> set[str]:
    return {co.id for co in _device(proj, node_id).com_objects}


def test_two_edits_of_one_frame_keep_the_objects_of_both(
    proj: ProjectService, node_id: int
) -> None:
    # Typing a time and then clicking the arrow of the mode ends both edits in one frame, which
    # draws the page with the device it began with.
    device = _device(proj, node_id)
    proj.set_param(device, _MODE, "1")
    proj.set_param(device, _TIME, "20")
    assert _objects(proj, node_id) == {_MODE_OBJECT, _TIME_OBJECT}


def test_an_input_accepted_later_keeps_the_objects_of_the_edit_before(
    proj: ProjectService, node_id: int
) -> None:
    _reject_time(proj, node_id)
    # The mode adds its group object and makes the time valid, which is submitted again.
    proj.set_param(_device(proj, node_id), _MODE, "1")
    device = _device(proj, node_id)
    assert (device.get_param_value(_MODE), device.get_param_value(_TIME)) == ("1", "20")
    assert _objects(proj, node_id) == {_MODE_OBJECT, _TIME_OBJECT}
    assert proj.param_error(node_id, _TIME) is None
    assert device.param_inputs == {}


def test_a_rejected_input_stays_in_its_field_after_another_edit(
    proj: ProjectService, node_id: int
) -> None:
    _reject_time(proj, node_id)
    proj.set_param(_device(proj, node_id), _OTHER, "5")
    assert proj.param_error(node_id, _TIME) == "needs the mode"
    assert _device(proj, node_id).param_inputs == {_TIME: "20"}
    # It is still submitted again after a later one.
    proj.set_param(_device(proj, node_id), _MODE, "1")
    assert _device(proj, node_id).get_param_value(_TIME) == "20"


def test_a_rejected_input_stays_in_its_field_when_all_devices_are_built_again(
    proj: ProjectService, node_id: int
) -> None:
    _reject_time(proj, node_id)
    _add(proj)
    assert proj.param_error(node_id, _TIME) == "needs the mode"
    assert _device(proj, node_id).param_inputs == {_TIME: "20"}


def test_the_device_of_several_that_rejects_a_value_shows_it(
    proj: ProjectService, node_id: int
) -> None:
    other = _add(proj)
    proj.set_param(_device(proj, other), _MODE, "1")
    assert proj.set_param_on_selected([node_id, other], _TIME, "20") == 1
    assert _device(proj, other).get_param_value(_TIME) == "20"
    assert proj.param_error(node_id, _TIME) == "needs the mode"
    assert _device(proj, node_id).param_inputs == {_TIME: "20"}


def test_a_rejected_input_is_forgotten_once_its_parameter_is_hidden(
    proj: ProjectService, node_id: int
) -> None:
    _reject_time(proj, node_id)
    proj.set_param(_device(proj, node_id), _OTHER, "9")
    proj.set_param(_device(proj, node_id), _MODE, "1")
    # Shown again, it has the stored value, not one the user no longer saw.
    proj.set_param(_device(proj, node_id), _OTHER, "0")
    assert _device(proj, node_id).get_param_value(_TIME) == "0"
    assert proj.param_error(node_id, _TIME) is None


def test_a_value_for_a_hidden_parameter_is_not_kept(
    proj: ProjectService, node_id: int
) -> None:
    other = _add(proj)
    proj.set_param(_device(proj, node_id), _OTHER, "9")
    # Set on both devices; the first one does not show the time.
    assert proj.set_param_on_selected([node_id, other], _TIME, "7") == 1
    proj.set_param(_device(proj, node_id), _OTHER, "0")
    assert _device(proj, node_id).get_param_value(_TIME) == "0"
    assert _objects(proj, node_id) == set()


def test_a_value_set_meanwhile_is_not_replaced_by_the_rejected_input(
    proj: ProjectService, node_id: int
) -> None:
    _reject_time(proj, node_id)
    # As an MCP client sets it, which does not submit rejected inputs again.
    proj.edit_params(_device(proj, node_id), [(_TIME, "7")], mode="edit")
    assert proj.param_error(node_id, _TIME) is None
    proj.set_param(_device(proj, node_id), _MODE, "1")
    assert _device(proj, node_id).get_param_value(_TIME) == "7"


def test_a_value_set_by_a_script_is_not_replaced_by_the_rejected_input(
    proj: ProjectService, node_id: int
) -> None:
    _reject_time(proj, node_id)
    proj.persist_script_changes(node_id, {_TIME: ("0", "7")}, "Button")
    assert proj.param_error(node_id, _TIME) is None
    assert _device(proj, node_id).param_inputs == {}


@pytest.mark.parametrize("edited", [_OTHER, _MODE])
def test_undo_forgets_a_rejected_input(
    proj: ProjectService, node_id: int, edited: str
) -> None:
    # The mode's step also changes the group objects, the other parameter's only its value.
    proj.set_param(_device(proj, node_id), edited, "5")
    device = _device(proj, node_id)
    with pytest.raises(ValueError):
        proj.set_param(device, _TIME, "300")
    assert proj.undo()
    assert proj.param_error(node_id, _TIME) is None
    assert _device(proj, node_id).param_inputs == {}


def test_a_jump_in_the_history_forgets_a_rejected_input(
    proj: ProjectService, node_id: int
) -> None:
    before = proj.cursor
    proj.set_param(_device(proj, node_id), _OTHER, "5")
    _reject_time(proj, node_id)
    proj.jump_to(before)
    assert _device(proj, node_id).get_param_value(_OTHER) == "0"
    proj.set_param(_device(proj, node_id), _MODE, "1")
    assert _device(proj, node_id).get_param_value(_TIME) == "0"


def test_a_rejected_input_does_not_make_every_edit_evaluate_the_device_again(
    proj: ProjectService, node_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is checked again after each edit, and evaluated only once that accepts it."""
    evaluated: list[None] = []
    evaluate = DynamicUI._eval_settled  # pyright: ignore[reportPrivateUsage]

    def counted(self: DynamicUI, *args: Any, **kwargs: Any) -> Any:
        evaluated.append(None)
        return evaluate(self, *args, **kwargs)

    monkeypatch.setattr(DynamicUI, "_eval_settled", counted)

    def evaluations(value: str) -> int:
        evaluated.clear()
        proj.set_param(_device(proj, node_id), _OTHER, value)
        _device(proj, node_id).get_ui()  # as the panel does next
        return len(evaluated)

    evaluations("1")
    without = evaluations("2")
    _reject_time(proj, node_id)
    assert evaluations("3") == without
    assert _device(proj, node_id).param_inputs == {_TIME: "20"}
