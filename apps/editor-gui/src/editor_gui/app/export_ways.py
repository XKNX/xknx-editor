"""The ways to export a .knxproj, and which one the Export Project window starts with."""

from __future__ import annotations

from enum import StrEnum

from imgui_bundle import imgui

from editor_gui.theme import status_color
from xknxeditor.app.export_outcome import (
    ExportOutcome,
    ExportTarget,
    Opens,
    file_outcome,
    through_ets,
)


class ExportWay(StrEnum):
    # The installed ETS writes the file.
    ETS = "ets"
    # Into the project store of ETS 6, where the user copies it with the license of a dongle.
    DONGLE = "dongle"
    # The editor writes the file, with a certificate from MyKNX.
    MYKNX = "myknx"
    # The editor writes the file, without a certificate.
    NONE = "none"

    @property
    def needs_key(self) -> bool:
        """Whether the editor signs the file ETS gets."""
        return self in (ExportWay.MYKNX, ExportWay.NONE)


WAYS = {
    ExportTarget.ETS6: (
        ExportWay.ETS,
        ExportWay.DONGLE,
        ExportWay.MYKNX,
        ExportWay.NONE,
    ),
    ExportTarget.ETS5: (ExportWay.NONE, ExportWay.ETS, ExportWay.MYKNX),
}


def stored_way(value: object, target: ExportTarget) -> str:
    """The way remembered for ``target``; "" (chosen by what is there) for anything else."""
    return next((way.value for way in WAYS[target] if way.value == value), "")


def chosen_way(
    target: ExportTarget, preferred: str, *, has_ets: bool, has_key: bool
) -> ExportWay:
    """The way the window starts with: the one used last when it can be used, else one after which
    ETS opens the file, as far as that is known."""
    if preferred and (preferred != ExportWay.ETS or has_ets):
        return ExportWay(preferred)
    if target is ExportTarget.ETS5:
        return ExportWay.ETS if has_ets and not has_key else ExportWay.NONE
    if has_ets:
        return ExportWay.ETS
    return ExportWay.MYKNX if has_key else ExportWay.DONGLE


def way_outcome(
    target: ExportTarget, way: ExportWay, *, signing_key: bool
) -> ExportOutcome:
    """What is known before the export."""
    if target is not ExportTarget.EDITOR and not way.needs_key:
        return through_ets(target)
    return file_outcome(
        target, signing_key=signing_key, certificate=way is ExportWay.MYKNX
    )


def outcome_color(outcome: ExportOutcome) -> imgui.ImVec4:
    if outcome.opens is Opens.NOT_FOR_ETS:
        return imgui.get_style_color_vec4(imgui.Col_.text)
    return status_color(
        {Opens.YES: "success", Opens.NO: "error", Opens.UNKNOWN: "warning"}[
            outcome.opens
        ]
    )
