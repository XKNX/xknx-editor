"""What the Griesser tab shows and offers, as plain values: a user interface only draws them.
Changes go through a ``GriesserSession``."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from xknxeditor.app.plugins.project.griesser.strings import S
from xknxeditor.app.plugins.project.tab_blocks import (
    ActionView,
    CellView,
    ChoiceView,
    ColumnView,
    InputView,
    Notice,
    RowView,
    TableView,
)
from xknxeditor.vendor import griesser

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service_mixins.griesser import GriesserChannel

# The keys of the columns with a choice, and of the button.
PRODUCT = "product"
MOTOR = "motor"
COPY = "copy_to_all"


@dataclass(frozen=True)
class GriesserView:
    """The rows are the channels, by their number."""

    notices: tuple[Notice, ...]
    blocks: tuple[TableView, ...]


def _product_name(product: griesser.Product) -> str:
    """A product's name; a hidden one with its id, as a product of the same name can be
    offered beside it."""
    name = S.product_name(product.name)
    return f"{name} ({product.id})" if product.hidden else name


def _product_key(library: str, product: griesser.Product) -> str:
    return f"{library}:{product.id}"


def product_of(key: object) -> tuple[str, int]:
    """The library and the id of the product with this choice's value."""
    library, _, product = str(key).rpartition(":")
    if not library or not product.isdecimal():
        raise ValueError(S.UNKNOWN_PRODUCT)
    return library, int(product)


def motor_of(key: object) -> int:
    """The id of the motor with this choice's value."""
    if type(key) is not int:
        raise ValueError(S.UNKNOWN_MOTOR)
    return key


def _product_choice(library: str, product: griesser.Product) -> ChoiceView:
    return ChoiceView(
        value=_product_key(library, product),
        text=_product_name(product),
        group=S.library_name(library),
    )


def _cell(
    key: str,
    title: str,
    value: str | int | None,
    text: str,
    note: str,
    choices: tuple[ChoiceView, ...],
) -> CellView:
    """A drop-down; ``note`` when a setting has another value than the choice gives."""
    return CellView(
        column=key,
        text=f"{text} {S.CHANGED}" if note else text,
        input=InputView(
            key=key,
            kind="choice",
            text=title,
            value=value,
            minimum=0,
            maximum=0,
            choices=choices,
            error="",
            # The settings are set anew.
            again=True,
        ),
        editable=True,
        note=note,
    )


def _product(channel: GriesserChannel) -> CellView:
    choice = channel.choice
    product = choice.product
    return _cell(
        PRODUCT,
        S.PRODUCT,
        None if product is None else _product_key(choice.library, product),
        S.unknown_product(choice.text)
        if product is None
        else S.choice(S.library_name(choice.library), _product_name(product)),
        S.PRODUCT_CHANGED if choice.product_changed else "",
        # A hidden product is offered only where it is.
        (_product_choice(choice.library, product),)
        if product is not None and product.hidden
        else (),
    )


def _motor(channel: GriesserChannel) -> CellView:
    choice = channel.choice
    return _cell(
        MOTOR,
        S.MOTOR,
        None if choice.motor is None else choice.motor.id,
        S.unknown_product(str(choice.motor_id))
        if choice.motor is None
        else S.motor_name(choice.motor.name),
        S.MOTOR_CHANGED if choice.motor_changed else "",
        tuple(ChoiceView(m.id, S.motor_name(m.name)) for m in channel.motors()),
    )


def griesser_view(channels: Sequence[GriesserChannel]) -> GriesserView:
    """``channels`` in the current language."""
    copy = ActionView(
        key=COPY,
        text=S.COPY_TO_ALL,
        enabled=len(channels) > 1,
        reason="" if len(channels) > 1 else S.ONLY_CHANNEL,
        inputs=(),
        note=S.COPY_TO_ALL_TIP,
    )
    return GriesserView(
        notices=(Notice("hint", S.HINT),),
        blocks=(
            TableView(
                key="channels",
                title="",
                row_title=S.CHANNEL,
                columns=(
                    ColumnView("description", S.DESCRIPTION),
                    ColumnView(
                        PRODUCT,
                        S.PRODUCT,
                        tuple(
                            _product_choice(library.key, product)
                            for library in griesser.LIBRARIES
                            for product in library.products
                            if not product.hidden
                        ),
                    ),
                    ColumnView(MOTOR, S.MOTOR),
                    ColumnView(COPY, ""),
                ),
                rows=tuple(
                    RowView(
                        key=str(channel.number),
                        text=str(channel.number),
                        selected=False,
                        cells=(
                            CellView("description", channel.description, None, False),
                            _product(channel),
                            _motor(channel),
                            CellView(COPY, "", None, False, action=copy),
                        ),
                    )
                    for channel in channels
                ),
            ),
        ),
    )
