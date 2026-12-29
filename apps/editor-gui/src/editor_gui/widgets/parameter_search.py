"""What the search of a parameter view keeps shown while its parameters are edited."""

from __future__ import annotations

from collections.abc import Callable

from xknxeditor.app.device import Device
from xknxeditor.app.parameter_search import (
    choice_text,
    matching_option,
    parameter_matches,
)
from xknxeditor.app.word_search import Words
from xknxeditor.prod.parser_v2.ui import UiParameter


class SearchHits:
    """What a view's search shows: the parameters that match, and those edited since the search
    text was entered. A row whose new value no longer matches so stays, and no other row moves
    under the mouse (a second click on a spin arrow would change that one). A parameter found
    only by an option it offers stays among those when the option is chosen."""

    def __init__(self) -> None:
        self._search: tuple[int, Words] | None = None
        self._edited: set[str] = set()
        # The text of the option each parameter was found by, and of those edited since.
        self._options: dict[str, str] = {}
        self._edited_options: dict[str, str] = {}

    def start(self, node_id: int, words: Words) -> bool:
        """Call before drawing; whether the device or the searched words are others."""
        if self._search == (node_id, words):
            return False
        self._search = (node_id, words)
        self._edited.clear()
        self._options.clear()
        self._edited_options.clear()
        return True

    def keep_edited(
        self, on_change: Callable[[Device, str, str], None]
    ) -> Callable[[Device, str, str], None]:
        """``on_change`` that also keeps the edited parameter shown."""

        def changed(device: Device, ref_id: str, value: str) -> None:
            if ref_id not in self._edited and ref_id in self._options:
                self._edited_options[ref_id] = self._options[ref_id]
            else:
                self._edited.add(ref_id)
            on_change(device, ref_id, value)

        return changed

    def edited(self, param: UiParameter) -> bool:
        return param.ref_id in self._edited

    def matches(self, param: UiParameter, words: Words) -> bool:
        if param.ref_id in self._edited_options:
            return False
        return self.edited(param) or parameter_matches(param, words)

    def option(self, param: UiParameter, words: Words) -> str | None:
        """The text of the option ``param`` is found by; ``None`` when it matches as it is, or
        not at all."""
        if (kept := self._edited_options.get(param.ref_id)) is not None:
            return kept
        if self.matches(param, words):
            return None
        choice = matching_option(param, words)
        if choice is None:
            return None
        text = self._options[param.ref_id] = choice_text(choice)
        return text
