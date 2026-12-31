"""The Griesser tab of the device editor: draws the project service's ``griesser_view`` and
changes the channels through its ``griesser_set`` and ``griesser_copy``."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING

import structlog
from imgui_bundle import imgui

from editor_gui.theme import status_color
from editor_gui.widgets.combo import begin_combo, combo_entry, end_combo
from editor_gui.widgets.tables import (
    begin_data_table,
    columns_width,
    data_table_headers,
)

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.griesser.view import (
        GriesserLabels,
        GriesserView,
        MotorView,
        ProductOption,
        ProductView,
    )
    from xknxeditor.app.plugins.project.service import ProjectService

_log = structlog.get_logger(__name__)

# The weights of the stretched columns: description, product and motor.
_WEIGHTS = (1.0, 2.0, 1.5)
_TABLE_FLAGS = (
    imgui.TableFlags_.borders_inner_h
    | imgui.TableFlags_.row_bg
    | imgui.TableFlags_.resizable
)


def _shown(choice: ProductView | MotorView, labels: GriesserLabels) -> str:
    return f"{choice.text} {labels.changed}" if choice.changed else choice.text


def _needed_width(view: GriesserView) -> float:
    """What the table needs for every channel's texts uncut, its stretched columns sharing
    their width by their weights: on a narrow screen it scrolls sideways instead."""
    style = imgui.get_style()
    # A drop-down's frame and its arrow.
    field = 2 * style.frame_padding.x + imgui.get_frame_height()

    def widest(texts: list[str]) -> float:
        return max((imgui.calc_text_size(text).x for text in texts), default=0.0)

    channels, labels = view.channels, view.labels
    stretched = (
        widest([labels.description, *(c.description for c in channels)]),
        widest([_shown(c.product, labels) for c in channels]) + field,
        widest([_shown(c.motor, labels) for c in channels]) + field,
    )
    total = sum(_WEIGHTS)
    share = max(
        need * total / weight for need, weight in zip(stretched, _WEIGHTS, strict=True)
    )
    return columns_width(
        [
            widest([labels.channel, *(str(c.number) for c in channels)]),
            *(share * weight / total for weight in _WEIGHTS),
            imgui.calc_text_size(labels.copy_to_all).x + 2 * style.frame_padding.x,
        ]
    )


class GriesserPanel:
    def __init__(self) -> None:
        # The last refusal or failure, by device.
        self._errors: dict[int, str] = {}
        self._generation: int | None = None

    def render(self, device: Device, project: ProjectService) -> None:
        if self._generation != project.generation:
            self._errors.clear()
            self._generation = project.generation
        node_id = device.node_id
        try:
            view = project.griesser_view(node_id)
        except ValueError as exc:
            imgui.text_wrapped(str(exc))
            return
        imgui.push_id(f"griesser_{project.generation}_{node_id}")
        try:
            imgui.text_wrapped(view.hint)
            if error := self._errors.get(node_id):
                imgui.push_style_color(imgui.Col_.text, status_color("error"))
                imgui.text_wrapped(error)
                imgui.pop_style_color()
            self._table(project, node_id, view)
        finally:
            imgui.pop_id()

    def _run(self, node_id: int, change: Callable[[], None]) -> None:
        try:
            change()
        except ValueError as exc:
            self._errors[node_id] = str(exc)
            return
        except Exception as exc:
            _log.exception("griesser_change_failed")
            self._errors[node_id] = str(exc) or type(exc).__name__
            return
        self._errors.pop(node_id, None)

    def _table(
        self,
        project: ProjectService,
        node_id: int,
        view: GriesserView,
    ) -> None:
        labels = view.labels
        if not begin_data_table(
            "griesser_channels",
            5,
            _TABLE_FLAGS,
            scroll_when_narrow=True,
            needed_width=_needed_width(view),
        ):
            return
        imgui.table_setup_column(labels.channel, imgui.TableColumnFlags_.width_fixed)
        for label, weight in zip(
            (labels.description, labels.product, labels.motor), _WEIGHTS, strict=True
        ):
            imgui.table_setup_column(
                label, imgui.TableColumnFlags_.width_stretch, weight
            )
        imgui.table_setup_column("##copy", imgui.TableColumnFlags_.width_fixed)
        data_table_headers()
        for channel in view.channels:
            imgui.push_id(channel.number)
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.align_text_to_frame_padding()
            imgui.text(str(channel.number))
            imgui.table_next_column()
            imgui.align_text_to_frame_padding()
            imgui.text(channel.description)
            imgui.table_next_column()
            if (picked := self._product_combo(channel.product, labels)) is not None:
                self._run(
                    node_id,
                    partial(
                        project.griesser_set,
                        node_id,
                        [channel.number],
                        library=picked.library,
                        product=picked.product,
                    ),
                )
            imgui.table_next_column()
            if (motor := self._motor_combo(channel.motor, labels)) is not None:
                self._run(
                    node_id,
                    partial(
                        project.griesser_set, node_id, [channel.number], motor=motor
                    ),
                )
            imgui.table_next_column()
            imgui.begin_disabled(not channel.copy_to)
            if imgui.button(labels.copy_to_all):
                self._run(
                    node_id,
                    partial(
                        project.griesser_copy, node_id, channel.number, channel.copy_to
                    ),
                )
            imgui.set_item_tooltip(labels.copy_to_all_note)
            imgui.end_disabled()
            imgui.pop_id()
        imgui.end_table()

    @staticmethod
    def _product_combo(
        product: ProductView, labels: GriesserLabels
    ) -> ProductOption | None:
        """The product chosen in the channel's drop-down, also the current one again."""
        picked: ProductOption | None = None
        imgui.set_next_item_width(-1)
        if begin_combo("##product", _shown(product, labels)):
            for group in product.groups:
                imgui.separator_text(group.label)
                for option in group.options:
                    label = f"{option.label}##{option.library}{option.product}"
                    if combo_entry(label, option.current):
                        picked = option
            end_combo()
        elif product.note:
            imgui.set_item_tooltip(product.note)
        return picked

    @staticmethod
    def _motor_combo(motor: MotorView, labels: GriesserLabels) -> int | None:
        """The id of the motor chosen in the channel's drop-down, also the current one again."""
        picked: int | None = None
        imgui.set_next_item_width(-1)
        if begin_combo("##motor", _shown(motor, labels)):
            for option in motor.options:
                if combo_entry(f"{option.label}##{option.motor}", option.current):
                    picked = option.motor
            end_combo()
        elif motor.note:
            imgui.set_item_tooltip(motor.note)
        return picked
