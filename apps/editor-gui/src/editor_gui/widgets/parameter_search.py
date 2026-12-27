"""What the search of a parameter view keeps shown while its parameters are edited."""

from __future__ import annotations

from collections.abc import Callable

from xknxeditor.app.device import Device
from xknxeditor.app.parameter_search import parameter_matches
from xknxeditor.app.word_search import Words
from xknxeditor.prod.parser_v2.ui import UiParameter


class SearchHits:
    """What a view's search shows: the parameters that match, and those edited since the search
    text was entered. A row whose new value no longer matches so stays, and no other row moves
    under the mouse (a second click on a spin arrow would change that one)."""

    def __init__(self) -> None:
        self._search: tuple[int, Words] | None = None
        self._edited: set[str] = set()

    def start(self, node_id: int, words: Words) -> bool:
        """Call before drawing; whether the device or the searched words are others."""
        if self._search == (node_id, words):
            return False
        self._search = (node_id, words)
        self._edited.clear()
        return True

    def keep_edited(
        self, on_change: Callable[[Device, str, str], None]
    ) -> Callable[[Device, str, str], None]:
        """``on_change`` that also keeps the edited parameter shown."""

        def changed(device: Device, ref_id: str, value: str) -> None:
            self._edited.add(ref_id)
            on_change(device, ref_id, value)

        return changed

    def edited(self, param: UiParameter) -> bool:
        return param.ref_id in self._edited

    def matches(self, param: UiParameter, words: Words) -> bool:
        return self.edited(param) or parameter_matches(param, words)
