"""Compare the time control templates read from a gateway with those saved in the project."""

from __future__ import annotations

import struct
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, NamedTuple

from xknxeditor.dali.configuration import COLOR_FADE, COLOR_FUNCTIONS, FUNCTIONS
from xknxeditor.dali.configuration_readback import color_text
from xknxeditor.dali.model import Template, TemplateCommand

_FUNCTION_NAMES = {number: name for name, number in FUNCTIONS.items()}
_COLOR_SECONDS = {code: seconds for seconds, code in COLOR_FADE.items()}

Origin = Literal["both", "gateway", "project"]


class CommandText(NamedTuple):
    """A template command as the gateway's app shows it."""

    time: str  # "06:15"
    function: str  # the app's name, e.g. "ColourTemp"
    value: str  # percent, Kelvin, colour components or the number of a scene or effect
    fade: str  # "90 s", or "#5" for a colour fade code the app does not use
    weekdays: int  # bit 0 = Monday


def command_text(command: TemplateCommand) -> CommandText:
    """``command`` in the app's units. An unknown function stays a number."""
    kind = COLOR_FUNCTIONS.get(command.func)
    fade = f"{command.fade_time} s"
    if kind is not None:
        value = color_text(kind, command.value)
        if kind == 1:  # xy: the app saves four decimals, less than the gateway holds
            x, y = struct.unpack("<HH", command.value)
            value = f"{x / 65535:.4f};{y / 65535:.4f}"
        seconds = _COLOR_SECONDS.get(command.fade_time)
        fade = f"#{command.fade_time}" if seconds is None else f"{seconds} s"
    elif command.func in (17, 18):
        value = str(command.value[0])
        if command.func == 18:
            value += " start" if command.value[1] else " stop"
    else:
        value = str(round(command.value[0] * 100 / 255))
    return CommandText(
        f"{command.hour:02}:{command.minute:02}",
        _FUNCTION_NAMES.get(command.func, str(command.func)),
        value,
        fade,
        command.weekdays,
    )


@dataclass(frozen=True, slots=True)
class TemplateComparison:
    """One template of the gateway beside the saved one of the same index."""

    gateway: Template
    project: Template | None  # None: nothing saved to compare with
    # Every command of either side, in the order of the day.
    commands: tuple[tuple[CommandText, Origin], ...]

    @property
    def members_differ(self) -> bool:
        return self.project is not None and (
            set(self.gateway.groups) != set(self.project.groups)
            or set(self.gateway.ecgs) != set(self.project.ecgs)
        )

    @property
    def options_differ(self) -> bool:
        """Whether the mode or an option differs; the gateway keeps them with its commands, so a
        template without a command on one side has none to compare."""
        project = self.project
        if project is None or not self.gateway.commands or not project.commands:
            return False
        return (
            self.gateway.mode,
            self.gateway.overwritable,
            self.gateway.reset_on_midnight,
        ) != (project.mode, project.overwritable, project.reset_on_midnight)

    @property
    def same(self) -> bool:
        return (
            self.project is not None
            and not self.members_differ
            and not self.options_differ
            and all(origin == "both" for _, origin in self.commands)
        )


def compare_templates(
    gateway: Sequence[Template], project: Sequence[Template] | None
) -> list[TemplateComparison]:
    """The templates used on either side. Commands are compared as :func:`command_text` gives
    them: the app may round a percentage to another byte than the editor."""
    saved = {template.index: template for template in project or ()}
    result: list[TemplateComparison] = []
    for template in sorted(gateway, key=lambda t: t.index):
        other = saved.get(template.index) if project is not None else None
        if not any(
            t is not None and (t.commands or t.groups or t.ecgs)
            for t in (template, other)
        ):
            continue
        here = Counter(map(command_text, template.commands))
        there = Counter(map(command_text, other.commands if other else ()))
        rows: list[tuple[CommandText, Origin]] = [
            *((text, "both") for text in (here & there).elements()),
            *((text, "gateway") for text in (here - there).elements()),
            *((text, "project") for text in (there - here).elements()),
        ]
        result.append(TemplateComparison(template, other, tuple(sorted(rows))))
    return result
