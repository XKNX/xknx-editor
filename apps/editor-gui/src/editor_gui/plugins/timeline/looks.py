"""The color and the kind of line each ticked group address of the Timeline is drawn in."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass

from imgui_bundle import imgui

from editor_gui.color import themed


def _rgb(code: int) -> imgui.ImVec4:
    return imgui.ImVec4(
        (code >> 16) / 255, (code >> 8 & 0xFF) / 255, (code & 0xFF) / 255, 1.0
    )


# On dark and on light themes. Chosen by calculation: any two are clearly different, also with a
# red-green color blindness, and each stands out from the background.
PALETTE = [
    (_rgb(0x4D86DB), _rgb(0x2660D3)),  # blue
    (_rgb(0xFE8F92), _rgb(0xC86761)),  # red
    (_rgb(0x3B9655), _rgb(0x19620E)),  # green
    (_rgb(0xC3A618), _rgb(0xAD8713)),  # yellow
    (_rgb(0xBC9AFC), _rgb(0x886DD4)),  # violet
    (_rgb(0x40CCC7), _rgb(0x24949D)),  # teal
    (_rgb(0xD655A9), _rgb(0x71044F)),  # magenta
    (_rgb(0xCBF64B), _rgb(0x617D01)),  # lime
    (_rgb(0xF9D5AE), _rgb(0x805947)),  # sand
    (_rgb(0xDA6007), _rgb(0x642D06)),  # orange
]

# Drawn and left out in turn, in pixels at 100 % scaling, for the first ten addresses, the next
# ten and so on: a whole line, dashes, dots, dashes with a dot between them.
_LINES: list[tuple[float, ...]] = [
    (),
    (9.0, 4.0),
    (2.5, 3.5),
    (10.0, 3.0, 2.5, 3.0),
]


@dataclass(frozen=True)
class Look:
    """How a group address is drawn: a color, and the lengths of its dashes and the gaps between
    them (none for a whole line)."""

    on_dark: imgui.ImVec4
    on_light: imgui.ImVec4
    dashes: tuple[float, ...]

    @property
    def color(self) -> imgui.ImVec4:
        return themed(self.on_dark, self.on_light)

    def parts(self, start: float, end: float, scale: float) -> Iterator[list[float]]:
        """What is drawn of a level line from ``start`` to ``end``. The dashes are at the same
        places for every line, so that they go on from one step to the next."""
        if not self.dashes:
            yield [start, end]
            return
        period = sum(self.dashes) * scale
        at = start // period * period
        while at < end:
            for i, length in enumerate(self.dashes):
                after = at + length * scale
                if i % 2 == 0 and after > start and at < end:
                    yield [max(at, start), min(after, end)]
                at = after


LOOKS = [Look(dark, light, line) for line in _LINES for dark, light in PALETTE]


class Looks:
    """Gives each ticked group address the first free look, which it keeps until it is unticked."""

    def __init__(self) -> None:
        self._places: dict[int, int] = {}

    def update(self, ticked: Iterable[int], listed: Collection[int]) -> None:
        """``listed`` are the group addresses of the project. A ticked one that is not among them
        (deleted, or of another project) keeps its look only until another one needs it."""
        ticked = set(ticked)
        self._places = {raw: at for raw, at in self._places.items() if raw in ticked}
        used = {at for raw, at in self._places.items() if raw in listed}
        for raw in sorted(ticked - self._places.keys()):
            if raw not in listed:
                continue
            at = next(i for i in range(len(used) + 1) if i not in used)
            used.add(at)
            for other in [o for o, place in self._places.items() if place == at]:
                del self._places[other]
            self._places[raw] = at

    def get(self, raw: int) -> Look | None:
        """None for a group address that is not ticked."""
        at = self._places.get(raw)
        return None if at is None else LOOKS[at % len(LOOKS)]
