"""The Griesser tab of the device editor: the facade product and the motor of each channel
of a Griesser actuator, changed through the project service's ``griesser_set``."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING

import structlog
from imgui_bundle import imgui

from editor_gui.theme import status_color
from editor_gui.widgets.combo import begin_combo, end_combo
from editor_gui.widgets.tables import (
    begin_data_table,
    columns_width,
    data_table_headers,
)
from xknxeditor.app.plugins.project.griesser.strings import S
from xknxeditor.vendor import griesser

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.app.plugins.project.service_mixins.griesser import GriesserChannel

_log = structlog.get_logger(__name__)

# The weights of the stretched columns: description, product and motor.
_WEIGHTS = (1.0, 2.0, 1.5)
_TABLE_FLAGS = (
    imgui.TableFlags_.borders_inner_h
    | imgui.TableFlags_.row_bg
    | imgui.TableFlags_.resizable
)


def product_name(product: griesser.Product) -> str:
    """A product's name; a hidden one with its id, as a product of the same name can be
    offered beside it."""
    name = S.product_name(product.name)
    return f"{name} ({product.id})" if product.hidden else name


def product_text(choice: griesser.Choice) -> str:
    """The product of a channel as the tab shows it."""
    if choice.product is None:
        return S.unknown_product(choice.text)
    return S.choice(S.library_name(choice.library), product_name(choice.product))


def motor_text(choice: griesser.Choice) -> str:
    if choice.motor is None:
        return S.unknown_product(str(choice.motor_id))
    return S.motor_name(choice.motor.name)


def _changed(text: str, changed: bool) -> str:
    return f"{text} {S.CHANGED}" if changed else text


def _needed_width(channels: tuple[GriesserChannel, ...]) -> float:
    """What the table needs for every channel's texts uncut, its stretched columns sharing
    their width by their weights: on a narrow screen it scrolls sideways instead."""
    style = imgui.get_style()
    # A drop-down's frame and its arrow.
    field = 2 * style.frame_padding.x + imgui.get_frame_height()

    def widest(texts: list[str]) -> float:
        return max((imgui.calc_text_size(text).x for text in texts), default=0.0)

    choices = [c.choice for c in channels]
    stretched = (
        widest([S.DESCRIPTION, *(c.description for c in channels)]),
        widest([_changed(product_text(c), c.product_changed) for c in choices]) + field,
        widest([_changed(motor_text(c), c.motor_changed) for c in choices]) + field,
    )
    total = sum(_WEIGHTS)
    share = max(
        need * total / weight for need, weight in zip(stretched, _WEIGHTS, strict=True)
    )
    return columns_width(
        [
            widest([S.CHANNEL, *(str(c.number) for c in channels)]),
            *(share * weight / total for weight in _WEIGHTS),
            imgui.calc_text_size(S.COPY_TO_ALL).x + 2 * style.frame_padding.x,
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
            channels = project.griesser(node_id)
        except ValueError as exc:
            imgui.text_wrapped(str(exc))
            return
        imgui.push_id(f"griesser_{project.generation}_{node_id}")
        try:
            imgui.text_wrapped(S.HINT)
            if error := self._errors.get(node_id):
                imgui.push_style_color(imgui.Col_.text, status_color("error"))
                imgui.text_wrapped(error)
                imgui.pop_style_color()
            self._table(project, node_id, channels)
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
        channels: tuple[GriesserChannel, ...],
    ) -> None:
        if not begin_data_table(
            "griesser_channels",
            5,
            _TABLE_FLAGS,
            scroll_when_narrow=True,
            needed_width=_needed_width(channels),
        ):
            return
        imgui.table_setup_column(S.CHANNEL, imgui.TableColumnFlags_.width_fixed)
        for label, weight in zip(
            (S.DESCRIPTION, S.PRODUCT, S.MOTOR), _WEIGHTS, strict=True
        ):
            imgui.table_setup_column(
                label, imgui.TableColumnFlags_.width_stretch, weight
            )
        imgui.table_setup_column("##copy", imgui.TableColumnFlags_.width_fixed)
        data_table_headers()
        numbers = [c.number for c in channels]
        for channel in channels:
            imgui.push_id(channel.number)
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.align_text_to_frame_padding()
            imgui.text(str(channel.number))
            imgui.table_next_column()
            imgui.align_text_to_frame_padding()
            imgui.text(channel.description)
            imgui.table_next_column()
            if (picked := self._product_combo(channel)) is not None:
                library, product = picked
                self._run(
                    node_id,
                    partial(
                        project.griesser_set,
                        node_id,
                        [channel.number],
                        library=library,
                        product=product.id,
                    ),
                )
            imgui.table_next_column()
            if (motor := self._motor_combo(channel)) is not None:
                self._run(
                    node_id,
                    partial(
                        project.griesser_set, node_id, [channel.number], motor=motor
                    ),
                )
            imgui.table_next_column()
            others = [n for n in numbers if n != channel.number]
            imgui.begin_disabled(not others)
            if imgui.button(S.COPY_TO_ALL):
                self._run(
                    node_id,
                    partial(project.griesser_copy, node_id, channel.number, others),
                )
            imgui.set_item_tooltip(S.COPY_TO_ALL_TIP)
            imgui.end_disabled()
            imgui.pop_id()
        imgui.end_table()

    @staticmethod
    def _product_combo(
        channel: GriesserChannel,
    ) -> tuple[str, griesser.Product] | None:
        """The product chosen in the channel's drop-down, also the current one again."""
        choice = channel.choice
        picked: tuple[str, griesser.Product] | None = None
        imgui.set_next_item_width(-1)
        preview = _changed(product_text(choice), choice.product_changed)
        if begin_combo("##product", preview):
            for library in griesser.LIBRARIES:
                imgui.separator_text(S.library_name(library.key))
                for product in library.products:
                    current = (
                        choice.library == library.key and choice.product == product
                    )
                    if product.hidden and not current:
                        continue
                    label = f"{product_name(product)}##{library.key}{product.id}"
                    if imgui.selectable(label, current)[0]:
                        picked = (library.key, product)
                    if current:
                        imgui.set_item_default_focus()
            end_combo()
        elif choice.product_changed:
            imgui.set_item_tooltip(S.PRODUCT_CHANGED)
        return picked

    @staticmethod
    def _motor_combo(channel: GriesserChannel) -> int | None:
        """The id of the motor chosen in the channel's drop-down, also the current one again."""
        choice = channel.choice
        picked: int | None = None
        imgui.set_next_item_width(-1)
        preview = _changed(motor_text(choice), choice.motor_changed)
        if begin_combo("##motor", preview):
            for motor in channel.motors():
                current = motor.id == choice.motor_id
                if imgui.selectable(f"{S.motor_name(motor.name)}##{motor.id}", current)[
                    0
                ]:
                    picked = motor.id
                if current:
                    imgui.set_item_default_focus()
            end_combo()
        elif choice.motor_changed:
            imgui.set_item_tooltip(S.MOTOR_CHANGED)
        return picked
