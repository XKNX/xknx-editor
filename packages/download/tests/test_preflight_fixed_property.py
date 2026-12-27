"""A property the load procedure writes with its own fixed value (inline data no parameter
covers) is marked as such in the preview: the device's application may keep the setting
itself, e.g. a coupler's routing settings among its parameters in memory (#431)."""

from __future__ import annotations

from xknxeditor.download.image import DownloadImage, PropertyValue
from xknxeditor.download.preflight import PreflightReport, PropertyDiff
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.namespaces.intermediate.ld_ctrl_connect_t import LdCtrlConnect
from xknxeditor.namespaces.intermediate.ld_ctrl_write_prop_t import LdCtrlWriteProp

from .conftest import FakeDevice
from .procedure_support import _application, _FakeManager


def _write(prop_id: int, data: bytes | None) -> LdCtrlWriteProp:
    return LdCtrlWriteProp(
        obj_idx=6, prop_id=prop_id, count=1, verify=True, inline_data=data
    )


def _device(**values: bytes) -> FakeDevice:
    device = FakeDevice(object_types={0: 0})
    for pid, value in values.items():
        device.properties[6, int(pid[1:])] = value
        device.property_element_sizes[6, int(pid[1:])] = 1
    return device


async def _preview(
    device: FakeDevice, *controls: object, image: DownloadImage | None = None
) -> dict[int, PropertyDiff]:
    runner = LoadProcedureRunner(
        _application(LdCtrlConnect(), *controls),
        image or DownloadImage((), ()),
        connection_manager=_FakeManager(device),
    )
    report = await runner.preflight()
    return {p.property_id: p for p in report.properties}


async def test_the_procedures_own_value_is_fixed() -> None:
    # A Zennio ZSYLCCL (MV-0912) keeps 15 in PID 54 and 55: its parameters in memory, written
    # after the properties, set them again.
    props = await _preview(
        _device(p54=b"\x15", p55=b"\x17"), _write(54, b"\x17"), _write(55, b"\x17")
    )
    assert (props[54].changed, props[54].fixed) == (True, True)
    assert (props[55].changed, props[55].fixed) == (False, True)
    assert (
        "property 54: 1/1 changed (fixed value)"
        in PreflightReport((), tuple(props.values())).summary()
    )


async def test_a_value_a_parameter_sets_is_not_fixed() -> None:
    image = DownloadImage((), (PropertyValue(6, 54, 0, b"\x13", 1),))
    props = await _preview(_device(p54=b"\x15"), _write(54, b"\x17"), image=image)
    assert (props[54].planned, props[54].fixed) == (b"\x13", False)


async def test_a_value_a_parameter_sets_in_part_is_not_fixed() -> None:
    # The parameter writes the low nibble; the inline data gives the rest.
    image = DownloadImage(
        (), (PropertyValue(6, 54, 0, b"\x03", 1, mask=b"\x0f", covered=b"\x0f"),)
    )
    props = await _preview(_device(p54=b"\x15"), _write(54, b"\x17"), image=image)
    assert (props[54].planned, props[54].fixed) == (b"\x13", False)


async def test_a_write_without_inline_data_is_not_fixed() -> None:
    image = DownloadImage((), (PropertyValue(6, 54, 0, b"\x17", 1),))
    props = await _preview(_device(p54=b"\x15"), _write(54, None), image=image)
    assert (props[54].changed, props[54].fixed) == (True, False)


async def test_a_step_of_the_procedure_stays_a_step() -> None:
    props = await _preview(
        _device(p51=b"\x00"), _write(51, b"\x01"), _write(51, b"\x02")
    )
    assert props[51].procedure_step
