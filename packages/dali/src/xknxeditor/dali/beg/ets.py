"""The KNX application parameters "Device n" and "Device Type n" that have to match the
DALI/KNX binding of the gateway."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from xknxeditor.dali.beg.blob import Gateway
from xknxeditor.dali.beg.editing import DEVICE_NUMBERS

_SENSOR_TYPES = frozenset({101, 107, 108, 110, 112, 127, 128, 129, 139})


@dataclass(frozen=True, slots=True)
class _Layout:
    parameter_base: int
    parameter_step: int
    ref_base: int
    ref_step: int
    control_name: str
    type_name: str


_LAYOUT_7401 = _Layout(
    181, 33, 181, 77, "Device  {n} :Individual Control", "Device Type"
)
_LAYOUT_7405 = _Layout(180, 24, 180, 24, "Device{n}", "DeviceType{n}")

APPLICATIONS: dict[str, _Layout] = {
    "M-00C8_A-7401-10-DCDD": _LAYOUT_7401,
    "M-00C8_A-7401-10-D0BF": _LAYOUT_7401,
    "M-00C8_A-7405-10-DD7F": _LAYOUT_7405,
    "M-00C8_A-7405-12-10BC": _LAYOUT_7405,
}
"""Applications whose binding parameters are known, by application id."""


@dataclass(frozen=True, slots=True)
class EtsParameterValue:
    """The value a binding parameter of the application should have."""

    parameter_id: str
    ref_id: str
    name: str
    """The parameter's name in the application ("Device Type" of 7401 is not unique)."""
    value: int


def knx_device_type(device_type: int) -> int:
    """The application's device type for a DALI device type: 0 standard, 1 emergency,
    2 colour, 3 sensor."""
    if device_type == 1:
        return 1
    if device_type == 8:
        return 2
    if device_type <= 10:
        return 0
    return 3 if device_type in _SENSOR_TYPES else 0


def _application(application_id: str) -> tuple[str, _Layout] | None:
    return next(
        (
            (key, layout)
            for key, layout in APPLICATIONS.items()
            if key in application_id
        ),
        None,
    )


def _bound_types(gateway: Gateway) -> dict[int, int]:
    """Device number slot (0 to 63) -> DALI device type of the bound devices."""
    return {
        device.device_number - 1: device.device_type
        for device in gateway.devices
        if 1 <= device.device_number <= DEVICE_NUMBERS
    }


def _ids(key: str, layout: _Layout, slot: int, offset: int) -> tuple[str, str]:
    parameter = layout.parameter_base + layout.parameter_step * slot + offset
    ref = layout.ref_base + layout.ref_step * slot + offset
    return f"{key}_P-{parameter}", f"{key}_P-{parameter}_R-{ref}"


def binding_refs(application_id: str) -> frozenset[str]:
    """The refs of the "Device n" and "Device Type n" parameters; empty for an application
    whose layout is not known."""
    found = _application(application_id)
    if found is None:
        return frozenset()
    return frozenset(
        _ids(*found, slot, offset)[1]
        for slot in range(DEVICE_NUMBERS)
        for offset in (0, 1)
    )


def ets_parameter_values(
    application_id: str, gateway: Gateway
) -> tuple[EtsParameterValue, ...]:
    """The values "Device n" (1 when bound) and, for bound slots, "Device Type n"
    should have; empty for an application whose layout is not known."""
    found = _application(application_id)
    if found is None:
        return ()
    key, layout = found
    bound = _bound_types(gateway)
    values: list[EtsParameterValue] = []
    for slot in range(DEVICE_NUMBERS):
        parameter, ref = _ids(key, layout, slot, 0)
        name = layout.control_name.format(n=slot)
        values.append(EtsParameterValue(parameter, ref, name, int(slot in bound)))
        if slot in bound:
            parameter, ref = _ids(key, layout, slot, 1)
            name = layout.type_name.format(n=slot)
            value = knx_device_type(bound[slot])
            values.append(EtsParameterValue(parameter, ref, name, value))
    return tuple(values)


def binding_mismatches(
    application_id: str, gateway: Gateway, values: Mapping[str, int]
) -> tuple[int, ...]:
    """The device number slots (0 to 63) where the application's parameter values
    (by parameter id; a missing one is not checked) disagree with the binding."""
    found = _application(application_id)
    if found is None:
        return ()
    key, layout = found
    bound = _bound_types(gateway)
    slots: list[int] = []
    for slot in range(DEVICE_NUMBERS):
        control = values.get(_ids(key, layout, slot, 0)[0])
        if control is None:
            continue
        if control == 1:
            kind = values.get(_ids(key, layout, slot, 1)[0])
            if slot not in bound or (
                kind is not None and kind != knx_device_type(bound[slot])
            ):
                slots.append(slot)
        elif control == 0 and slot in bound:
            slots.append(slot)
    return tuple(slots)
