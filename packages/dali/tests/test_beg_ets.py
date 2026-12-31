"""The KNX application parameters that follow the device-number binding."""

from __future__ import annotations

import io
import re
import zipfile

import pytest

from packages.dali.tests.beg_support import empty_project, fixture
from xknxeditor.dali.beg.blob import Gateway
from xknxeditor.dali.beg.editing import add_virtual_devices, bind_device_number
from xknxeditor.dali.beg.ets import (
    binding_mismatches,
    ets_parameter_values,
    knx_device_type,
)

_PRODUCTS = (
    ("DA64-230-KNX-93302_V0624.knxprod", "M-00C8_A-7401-10-D0BF"),
    ("DA64-230-KNX-DALI-2_93338_2025.knxprod", "M-00C8_A-7405-10-DD7F"),
    ("DA64-230-KNX-DALI-2_93338_2026.knxprod", "M-00C8_A-7405-12-10BC"),
)


def _bound_gateway() -> Gateway:
    project = empty_project()
    for device_type in (0, 1, 8, 101, 102):
        project = add_virtual_devices(project, device_type)
    for device_id, number in ((1, 1), (2, 2), (3, 10), (4, 64), (5, 33)):
        project = bind_device_number(project, device_id, number)
    return project.gateways[0]


@pytest.mark.parametrize(("product", "application"), _PRODUCTS)
def test_parameter_ids_and_names_exist_in_the_application(
    product: str, application: str
) -> None:
    archive = zipfile.ZipFile(io.BytesIO(fixture(product)))
    member = next(n for n in archive.namelist() if n.endswith(f"{application}.xml"))
    xml = archive.read(member).decode("utf-8")
    refs = dict(re.findall(r'<ParameterRef Id="([^"]+)" RefId="([^"]+)"', xml))
    names = dict(re.findall(r'<Parameter Id="([^"]+)" Name="([^"]+)"', xml))
    values = ets_parameter_values(application, _bound_gateway())
    assert len(values) == 64 + 5
    for value in values:
        assert refs.get(value.ref_id) == value.parameter_id, value
        assert names.get(value.parameter_id) == value.name, value


def test_device_types_of_the_application() -> None:
    assert [knx_device_type(t) for t in (0, 1, 6, 8, 10, 101, 110, 139, 102, 19)] == [
        0, 1, 0, 2, 0, 3, 3, 3, 0, 0,
    ]  # fmt: skip


def test_expected_values_follow_the_binding() -> None:
    values = ets_parameter_values("M-00C8_A-7405-12-10BC", _bound_gateway())
    by_name = {value.name: value.value for value in values}
    assert by_name["Device0"] == 1 and by_name["DeviceType0"] == 0
    assert by_name["DeviceType1"] == 1
    assert by_name["DeviceType9"] == 2
    assert by_name["DeviceType63"] == 3
    assert by_name["DeviceType32"] == 0
    assert by_name["Device5"] == 0 and "DeviceType5" not in by_name
    first = values[0]
    assert (first.parameter_id, first.ref_id) == (
        "M-00C8_A-7405-12-10BC_P-180",
        "M-00C8_A-7405-12-10BC_P-180_R-180",
    )
    old = ets_parameter_values("M-00C8_A-7401-10-DCDD", _bound_gateway())
    assert old[0].ref_id == "M-00C8_A-7401-10-DCDD_P-181_R-181"
    assert old[1].ref_id == "M-00C8_A-7401-10-DCDD_P-182_R-182"
    assert old[2].name == "Device  1 :Individual Control"
    assert ets_parameter_values("M-00C8_A-9999-10-0000", _bound_gateway()) == ()


def test_mismatches_between_parameters_and_binding() -> None:
    application = "M-00C8_A-7405-10-DD7F"
    gateway = _bound_gateway()
    values = {
        v.parameter_id: v.value for v in ets_parameter_values(application, gateway)
    }
    assert binding_mismatches(application, gateway, values) == ()
    key = f"{application}_P"
    changed = {
        **values,
        f"{key}-{180 + 24 * 0}": 0,  # bound slot switched off
        f"{key}-{181 + 24 * 1}": 3,  # wrong type
        f"{key}-{180 + 24 * 2}": 1,  # unbound slot switched on
    }
    assert binding_mismatches(application, gateway, changed) == (0, 1, 2)
    assert binding_mismatches(application, gateway, {}) == ()
    assert binding_mismatches("M-00C8_A-0000-00-0000", gateway, changed) == ()
