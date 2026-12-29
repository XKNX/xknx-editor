"""What the filter above the Buildings tree finds: every text a row of the tree shows, in the
language of the window, and what the filter knows besides (the types as the project stores them,
the product of a device, descriptions)."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from editor_gui.strings import get_locale
from xknxeditor.app.plugins.project.space_text import (
    function_link_text,
    function_text,
    space_label,
    space_type_name,
    trade_label,
)
from xknxeditor.app.word_search import has_words

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import BuildingsView
    from xknxeditor.proj.core.service import (
        FunctionInfo,
        SpaceDeviceInfo,
        SpaceInfo,
        TradeInfo,
    )


def _ids() -> set[int]:
    return set()


def _texts() -> dict[int, str]:
    return {}


def _normal(text: str) -> str:
    """``text`` in lower case with every run of white space as one space: the tree puts two
    between an address and a name, which nobody types."""
    return " ".join(text.split()).lower()


# White space other than a single space, which few texts of a project have.
_OTHER_SPACE = re.compile(r"[^\S \n]| {2}")


def _joined(*texts: str | None) -> str:
    """``texts`` as one to search in; no text typed goes across a line break."""
    parts = [text for text in texts if text]
    joined = "\n".join(parts)
    if _OTHER_SPACE.search(joined) or joined.count("\n") >= len(parts):
        return "\n".join([_normal(part) for part in parts])
    return joined.lower()


@dataclass
class Found:
    """The ids of what one text finds."""

    # Building parts and trades found themselves: all that is directly in them shows.
    spaces: set[int] = field(default_factory=_ids)
    trades: set[int] = field(default_factory=_ids)
    # Those to show: found themselves, or something in or below them is.
    shown_spaces: set[int] = field(default_factory=_ids)
    shown_trades: set[int] = field(default_factory=_ids)
    devices: set[int] = field(default_factory=_ids)
    # Functions found themselves, those found by a group address, and these links.
    functions: set[int] = field(default_factory=_ids)
    functions_by_link: set[int] = field(default_factory=_ids)
    links: set[int] = field(default_factory=_ids)

    def has_function(self, function: FunctionInfo) -> bool:
        return function.id in self.functions or function.id in self.functions_by_link


@dataclass
class _Index:
    """The texts to search in, by the id of what they belong to."""

    spaces: dict[int, str] = field(default_factory=_texts)
    trades: dict[int, str] = field(default_factory=_texts)
    devices: dict[int, str] = field(default_factory=_texts)
    functions: dict[int, str] = field(default_factory=_texts)
    links: dict[int, str] = field(default_factory=_texts)


def _walk(spaces: Iterable[SpaceInfo]) -> Iterator[SpaceInfo]:
    for space in spaces:
        yield space
        yield from _walk(space.children)


def _walk_trades(trades: Iterable[TradeInfo]) -> Iterator[TradeInfo]:
    for trade in trades:
        yield trade
        yield from _walk_trades(trade.children)


class BuildingSearch:
    """Searches the Buildings view. The texts are put together once per state of the project and
    language, and searched once per text typed, not in every frame.

    ``device_label`` gives a device as its row shows it."""

    def __init__(self, device_label: Callable[[SpaceDeviceInfo], str]) -> None:
        self._device_label = device_label
        # What the index was made of. The project gives the same lists until it changes.
        self._trees: tuple[Sequence[object], ...] | None = None
        self._locale = ""
        self._index = _Index()
        self._text = ""
        self._found: Found | None = None

    def find(self, view: BuildingsView, text: str) -> Found | None:
        """What ``text`` finds in ``view``; None when nothing is typed."""
        text = _normal(text)
        if not text:
            return None
        self.prepare(view)
        if self._found is None or self._text != text:
            self._found = self._search(view, text)
            self._text = text
        return self._found

    def prepare(self, view: BuildingsView) -> None:
        """Put the texts of ``view`` together unless they are: done when the filter is clicked, so
        that the first letter shows as fast as the others."""
        trees = (view.spaces, view.trades, view.unassigned)
        locale = get_locale()
        if (
            self._trees is None
            or any(a is not b for a, b in zip(self._trees, trees, strict=True))
            or self._locale != locale
        ):
            self._index = self._make_index(view)
            self._trees, self._locale, self._found = trees, locale, None

    def _make_index(self, view: BuildingsView) -> _Index:
        index = _Index()

        def add(device: SpaceDeviceInfo) -> None:
            # A device in a building part can be in trades as well.
            if device.id not in index.devices:
                index.devices[device.id] = _joined(
                    self._device_label(device),
                    device.name,
                    device.individual_address,
                    device.product_name,
                    device.order_number,
                    device.hardware_name,
                    device.manufacturer_name,
                    device.description,
                )

        for space in _walk(view.spaces):
            index.spaces[space.id] = _joined(
                space_label(space),
                space_type_name(space.space_type),
                space.space_type,
                space.description,
            )
            for device in space.devices:
                add(device)
            for function in space.functions:
                index.functions[function.id] = _joined(
                    function_text(function).replace("  ", " "),
                    function.usage_text,
                    function.function_type,
                    function.description,
                )
                for ref in function.group_addresses:
                    index.links[ref.id] = _joined(
                        function_link_text(ref).replace("  ", " "), ref.role
                    )
        for trade in _walk_trades(view.trades):
            index.trades[trade.id] = _joined(trade_label(trade), trade.description)
            for link in trade.devices:
                add(link.device)
        for device in view.unassigned:
            add(device)
        return index

    def _search(self, view: BuildingsView, text: str) -> Found:
        def matching(texts: dict[int, str]) -> set[int]:
            return {ident for ident, searched in texts.items() if text in searched}

        index = self._index
        # Each word on its own: what is on the label of a device is in several of its texts.
        words = tuple(text.split())
        found = Found(
            spaces=matching(index.spaces),
            trades=matching(index.trades),
            devices={
                ident
                for ident, searched in index.devices.items()
                if has_words(words, searched)
            },
            functions=matching(index.functions),
            links=matching(index.links),
        )

        def show_space(space: SpaceInfo) -> bool:
            # Every child is looked at, also when the first one is shown already.
            below = [show_space(child) for child in space.children]
            for function in space.functions:
                if any(ref.id in found.links for ref in function.group_addresses):
                    found.functions_by_link.add(function.id)
            shown = (
                space.id in found.spaces
                or any(below)
                or any(device.id in found.devices for device in space.devices)
                or any(map(found.has_function, space.functions))
            )
            if shown:
                found.shown_spaces.add(space.id)
            return shown

        def show_trade(trade: TradeInfo) -> bool:
            below = [show_trade(child) for child in trade.children]
            shown = (
                trade.id in found.trades
                or any(below)
                or any(link.device.id in found.devices for link in trade.devices)
            )
            if shown:
                found.shown_trades.add(trade.id)
            return shown

        for space in view.spaces:
            show_space(space)
        for trade in view.trades:
            show_trade(trade)
        return found
