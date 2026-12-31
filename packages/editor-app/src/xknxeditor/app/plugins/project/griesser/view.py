"""What the Griesser tab shows and offers, as plain values: a user interface only draws them.
Changes go through ``ProjectService.griesser_set`` and ``griesser_copy``."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from xknxeditor.app.plugins.project.griesser.strings import S
from xknxeditor.vendor import griesser

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service_mixins.griesser import GriesserChannel


@dataclass(frozen=True)
class ProductOption:
    """A product the channel can be given, by its ``library`` and ``product`` id."""

    library: str
    product: int
    label: str
    current: bool


@dataclass(frozen=True)
class ProductGroup:
    """The products of one library, in its order."""

    label: str
    options: tuple[ProductOption, ...]


@dataclass(frozen=True)
class ProductView:
    """``changed``: a setting has another value than the product gives; ``note`` says so."""

    text: str
    changed: bool
    note: str
    groups: tuple[ProductGroup, ...]


@dataclass(frozen=True)
class MotorOption:
    motor: int
    label: str
    current: bool


@dataclass(frozen=True)
class MotorView:
    """``changed`` and ``note`` as in :class:`ProductView`."""

    text: str
    changed: bool
    note: str
    options: tuple[MotorOption, ...]


@dataclass(frozen=True)
class ChannelView:
    number: int
    description: str
    product: ProductView
    motor: MotorView
    # The other channels, for Copy to All Channels. It is refused as a whole when one of them
    # cannot have the product (a hidden one).
    copy_to: tuple[int, ...]


@dataclass(frozen=True)
class GriesserLabels:
    """The texts that are the same for every channel; ``changed`` follows a changed choice."""

    channel: str
    description: str
    product: str
    motor: str
    changed: str
    copy_to_all: str
    copy_to_all_note: str


@dataclass(frozen=True)
class GriesserView:
    hint: str
    labels: GriesserLabels
    channels: tuple[ChannelView, ...]


def _product_name(product: griesser.Product) -> str:
    """A product's name; a hidden one with its id, as a product of the same name can be
    offered beside it."""
    name = S.product_name(product.name)
    return f"{name} ({product.id})" if product.hidden else name


def _product(channel: GriesserChannel) -> ProductView:
    choice = channel.choice
    return ProductView(
        text=(
            S.unknown_product(choice.text)
            if choice.product is None
            else S.choice(S.library_name(choice.library), _product_name(choice.product))
        ),
        changed=choice.product_changed,
        note=S.PRODUCT_CHANGED if choice.product_changed else "",
        groups=tuple(
            ProductGroup(
                label=S.library_name(library.key),
                options=tuple(
                    ProductOption(
                        library=library.key,
                        product=product.id,
                        label=_product_name(product),
                        current=channel.has(library.key, product),
                    )
                    for product in library.products
                    if channel.may_have(library.key, product)
                ),
            )
            for library in griesser.LIBRARIES
        ),
    )


def _motor(channel: GriesserChannel) -> MotorView:
    choice = channel.choice
    return MotorView(
        text=(
            S.unknown_product(str(choice.motor_id))
            if choice.motor is None
            else S.motor_name(choice.motor.name)
        ),
        changed=choice.motor_changed,
        note=S.MOTOR_CHANGED if choice.motor_changed else "",
        options=tuple(
            MotorOption(
                motor=motor.id,
                label=S.motor_name(motor.name),
                current=motor.id == choice.motor_id,
            )
            for motor in channel.motors()
        ),
    )


def griesser_view(channels: Sequence[GriesserChannel]) -> GriesserView:
    """``channels`` in the current language."""
    numbers = [c.number for c in channels]
    return GriesserView(
        hint=S.HINT,
        labels=GriesserLabels(
            channel=S.CHANNEL,
            description=S.DESCRIPTION,
            product=S.PRODUCT,
            motor=S.MOTOR,
            changed=S.CHANGED,
            copy_to_all=S.COPY_TO_ALL,
            copy_to_all_note=S.COPY_TO_ALL_TIP,
        ),
        channels=tuple(
            ChannelView(
                number=channel.number,
                description=channel.description,
                product=_product(channel),
                motor=_motor(channel),
                copy_to=tuple(n for n in numbers if n != channel.number),
            )
            for channel in channels
        ),
    )
