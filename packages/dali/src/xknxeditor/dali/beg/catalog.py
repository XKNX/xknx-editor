"""Records of the vendor data: gateway models, device types, parameters and commands."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property


@dataclass(frozen=True, slots=True)
class GatewayModel:
    """A gateway model of the vendor's main device table."""

    program_id: int
    name_key: str
    main_type: int
    hw_version: str
    lines: int
    cg_lines: int
    cd_lines: int
    model_name: str


@dataclass(frozen=True, slots=True)
class DeviceTypeEntry:
    """A DALI device type row: name, part number and the rule for its parameter set."""

    device_type: int
    display_name: str
    product_name: str
    part_number: int
    instance_info: str
    parameter_type: str
    channels: int


@dataclass(frozen=True, slots=True)
class RadioValue:
    """One choice of a parameter: its value and the text key (or literal text)."""

    id: int
    text: str


@dataclass(frozen=True)
class ParameterDefinition:
    """A parameter of a DALI device, as the vendor's parameter table defines it."""

    id: int
    name: str
    minimum: int
    maximum: int
    default: int
    ui_type: str
    radio_values: str
    section: str
    category: int
    read_type: str
    write_type: str
    codes: tuple[int, ...]
    dca: bool
    multiple: str
    instance: int | None = None
    """The instance number a copy of an instance parameter belongs to; its name and
    section end with that number."""

    @property
    def key(self) -> str:
        """The key of the parameter in a device: section and name joined."""
        return self.section + self.name

    @property
    def base_name(self) -> str:
        """The name without the instance number."""
        return (
            self.name[: -len(str(self.instance))]
            if self.instance is not None
            else self.name
        )

    @property
    def base_section(self) -> str:
        """The section without the instance number."""
        if self.instance is None:
            return self.section
        return self.section[: -len(str(self.instance))]

    @cached_property
    def choices(self) -> tuple[RadioValue, ...] | None:
        """The choices of ``radio_values``, or None when it holds none (only a unit or nothing)."""
        if not self.radio_values or "=" not in self.radio_values:
            return None
        found: list[RadioValue] = []
        for part in self.radio_values.split(","):
            bits = part.split("=")
            if len(bits) > 1:
                found.append(RadioValue(int(bits[0].strip()), bits[1]))
        return tuple(found)

    @cached_property
    def unit(self) -> str:
        """The unit written after a value."""
        if self.radio_values and "=" not in self.radio_values:
            return self.radio_values
        if self.ui_type in ("PERCENTAGE", "SWITCH_PCT"):
            return "%"
        if self.ui_type == "LUX":
            return "lux"
        if self.ui_type == "TIME_HOURS":
            return "hours"
        return ""


@dataclass(frozen=True, slots=True)
class Command:
    """A DALI command a parameter is read or written with."""

    id: int
    name: str
    value: int
    category: str
    need_dtr0: bool
    need_dtr1: bool
    need_dtr2: bool
    need_answer: bool
    need_repeat: bool
    answer_type: str
