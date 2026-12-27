"""What the command palette lists, and how it finds it: the texts of the entries are put together
once, and compared once with what is typed, not in every frame."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import NamedTuple

from xknxeditor.app.word_search import Words, search_text, search_words


class PaletteItem(NamedTuple):
    """A row of the command palette: what it does, where it is (a menu, the settings, a device),
    what it runs, and its shortcut."""

    label: str
    where: str
    action: Callable[[], object]
    shortcut: str = ""
    # Found as well, but listed after what is found by its label or where it is.
    description: str = ""
    # Whether ``where`` tells it apart from others of the same name (a room): it always shows.
    show_where: bool = False


class PaletteMatches(NamedTuple):
    """What the palette shows: its first rows, and how many more were found."""

    rows: list[PaletteItem]
    more: int


def _compare(words: Words, text: str, named: int) -> int:
    """How ``words`` find an entry: 0 not at all, 1 only with its description, which starts at
    ``named`` in ``text``, 2 without it."""
    how = 2
    for word in words:
        at = text.find(word)
        if at < 0:
            return 0
        if at >= named:
            how = 1
    return how


def _shown_texts(item: PaletteItem) -> tuple[str, str, str]:
    return item.label, item.where, item.description


class _Entries:
    """The entries of one origin, with their texts and what was found of them last."""

    def __init__(self) -> None:
        self._items: Sequence[PaletteItem] = ()
        # Each text to search in, and where the description starts in it.
        self._texts: list[tuple[str, int]] | None = None
        self._words: Words | None = None
        self._named: Sequence[int] = ()
        self._described: Sequence[int] = ()

    def find(
        self, items: Sequence[PaletteItem], words: Words
    ) -> tuple[Sequence[int], Sequence[int]]:
        """Which of ``items`` (their indices) ``words`` find by name, and which only by their
        description."""
        if not items:
            # Nothing is compared again when they come back: another thread held the project.
            return (), ()
        if items is not self._items:
            if len(items) != len(self._items) or any(
                _shown_texts(new) != _shown_texts(old)
                for new, old in zip(items, self._items, strict=True)
            ):
                self._texts = self._words = None
            self._items = items
        elif self._texts is None:
            # In the frame after the list came, so that neither showing it nor the first letter
            # typed waits for both.
            self._texts = [_searched(item) for item in items]
        if not words:
            return range(len(items)), ()
        if self._texts is None:
            self._texts = [_searched(item) for item in items]
        if self._words != words:
            named: list[int] = []
            described: list[int] = []
            for index, (text, end) in enumerate(self._texts):
                how = _compare(words, text, end)
                if how:
                    (named if how == 2 else described).append(index)
            self._words, self._named, self._described = words, named, described
        return self._named, self._described


def _searched(item: PaletteItem) -> tuple[str, int]:
    text = search_text((item.label, item.where))
    if not item.description:
        return text, len(text)
    return f"{text}\n{item.description.casefold()}", len(text)


class PaletteSearch:
    """Finds the entries of the palette. The commands are listed anew in every frame, as what can
    run changes; those of the project come as the same list until it changes."""

    def __init__(self) -> None:
        self._commands = _Entries()
        self._project = _Entries()

    def find(
        self,
        query: str,
        commands: Sequence[PaletteItem],
        project: Sequence[PaletteItem],
        rows: int,
    ) -> PaletteMatches:
        """The first ``rows`` entries with every word of ``query``, in their order; those found
        only by their description come last."""
        words = search_words(query)
        found = (
            (commands, self._commands.find(commands, words)),
            (project, self._project.find(project, words)),
        )
        shown: list[PaletteItem] = []
        count = 0
        for by_description in (False, True):
            for items, indices in found:
                those = indices[by_description]
                count += len(those)
                shown.extend(items[i] for i in those[: rows - len(shown)])
        return PaletteMatches(shown, count - len(shown))
