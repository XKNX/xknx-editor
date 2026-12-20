"""ABB i-bus Tool: diagnosis and commissioning of ABB and Busch-Jaeger devices beyond their
parameters (DALI gateways, actuators, controllers, sensors).

Each family of devices is a module of this package with a ``device(manufacturer, number,
version)`` function; :func:`device_for` finds the device of an application id.
"""

from __future__ import annotations

import functools
import importlib
import pkgutil
import re
from collections.abc import Callable, Iterable
from types import ModuleType
from typing import cast

from xknxeditor.vendor.ibus._epos import EposDevice, has_description
from xknxeditor.vendor.ibus._epos import clear_descriptions as clear_descriptions
from xknxeditor.vendor.ibus._epos import description_files as description_files
from xknxeditor.vendor.ibus._epos import read_descriptions as read_descriptions
from xknxeditor.vendor.ibus._epos import set_descriptions as set_descriptions
from xknxeditor.vendor.ibus.model import Action, Device, Label, Param, Values

ABB, BUSCH_JAEGER, VIMAR, CONTROL4 = 0x0002, 0x0007, 0x002C, 0x01D6

_APPLICATION = re.compile(r"M-([0-9A-F]{4})_A-([0-9A-F]{4})-([0-9A-F]{2})")
# Modules of the package that hold no devices.
_INFRASTRUCTURE = frozenset({"bus", "model"})


def parse_application(app_id: str | None) -> tuple[int, int, int] | None:
    """Manufacturer, application number and version (0x14 for 1.4) of an application id."""
    match = _APPLICATION.match(app_id or "")
    if match is None:
        return None
    manufacturer, number, version = (int(part, 16) for part in match.groups())
    return manufacturer, number, version


@functools.cache
def _families() -> tuple[ModuleType, ...]:
    return tuple(
        importlib.import_module(f"{__name__}.{info.name}")
        for info in pkgutil.iter_modules(__path__)
        if info.name not in _INFRASTRUCTURE and not info.name.startswith("_")
    )


def families() -> tuple[ModuleType, ...]:
    """The modules with devices."""
    return _families()


@functools.lru_cache(maxsize=256)
def device_for(app_id: str | None) -> Device | None:
    """The device of an application id, None for one the tool does not know. Devices hold
    no state, so one is shared by every caller."""
    parsed = parse_application(app_id)
    if parsed is None:
        return None
    for family in _families():
        find: Callable[[int, int, int], Device | None] = family.device
        found = find(*parsed)
        if found is not None:
            return found
    return None


def manufacturers(number: int, version: int) -> frozenset[int]:
    """The manufacturers whose application ``number`` in ``version`` the tool knows: what
    a device running it may report."""
    found: set[int] = set()
    for family in _families():
        find: Callable[[int, int, int], Device | None] = family.device
        found.update(
            manufacturer
            for manufacturer in (ABB, BUSCH_JAEGER, VIMAR, CONTROL4)
            if find(manufacturer, number, version) is not None
        )
    return frozenset(found)


def missing_descriptions(device: Device) -> Label | None:
    """What ``device`` needs before it shows its pages: device descriptions of ABB's
    i-bus Tool not loaded yet (see :func:`read_descriptions`); None when it has all."""
    if isinstance(device, EposDevice) and not has_description(
        device.family, device.definition
    ):
        return device.needed
    return None


def _found_labels(value: object, found: set[str]) -> None:
    if isinstance(value, Label):
        found.add(value.text)
    elif isinstance(value, tuple | list | frozenset | set):
        for item in cast("Iterable[object]", value):
            _found_labels(item, found)
    elif isinstance(value, dict):
        for item in cast("dict[object, object]", value).values():
            _found_labels(item, found)


def _param_labels(param: Param, found: set[str]) -> None:
    found.add(param.label)
    found.update(choice.label for choice in param.choices)


def _action_labels(action: Action, found: set[str]) -> None:
    found.add(action.label)
    if action.confirm:
        found.add(action.confirm)
    for param in action.params:
        _param_labels(param, found)


def labels() -> frozenset[str]:
    """Every text the pages of the devices show: their structure (of the devices each
    module's ``examples()`` gives) and the :class:`Label` constants of the modules."""
    found: set[str] = set()
    for family in _families():
        for name, value in vars(family).items():
            if not name.startswith("__"):
                _found_labels(value, found)
        for example in family.examples():
            for page in example.pages():
                found.add(page.title)
                if page.item is not None:
                    _param_labels(page.item, found)
                for action in page.actions:
                    _action_labels(action, found)
                for block in page.blocks:
                    found.add(block.title)
                    if isinstance(block, Values):
                        found.update(f.label for f in block.fields)
                        continue
                    for column in block.columns:
                        found.add(column.label)
                        if column.edit is not None:
                            _param_labels(column.edit, found)
                    for action in (
                        *block.actions,
                        *((block.apply,) if block.apply else ()),
                    ):
                        _action_labels(action, found)
    found.discard("")
    return frozenset(found)
