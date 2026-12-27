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
    # Found as well, but listed last.
    description: str = ""
    # Whether ``where`` tells it apart from others of the same name (a room): it always shows.
    show_where: bool = False
    # Whether ``label`` is the path of a file: its name shows, and its whole folder.
    is_path: bool = False


class PaletteMatches(NamedTuple):
    """What the palette shows: its first rows, and how many more were found."""

    rows: list[PaletteItem]
    more: int


class _Texts(NamedTuple):
    """What is searched of each entry, ignoring case: its name, that with where it is, and all."""

    names: list[str]
    shown: list[str]
    all: list[str]


# Which entries (their indices) are found by each way, the best first: the name is what is typed,
# every word is in the name, a word only in where it is, or only in the description.
_EXACT, _NAME, _PLACE, _DESCRIPTION = range(4)
type _Found = tuple[Sequence[int], ...]
_NOTHING: _Found = ((), (), (), ())


def _with_words(words: Words, texts: list[str], those: Sequence[int]) -> Sequence[int]:
    """Which of ``those`` have every word."""
    for word in words:
        those = [i for i in those if word in texts[i]]
    return those


def _without(those: Sequence[int], others: Sequence[int]) -> Sequence[int]:
    """``those`` that are not among ``others``, which are some of them."""
    if len(those) == len(others):
        return ()
    left_out = set(others)
    return [i for i in those if i not in left_out]


def _compare(words: Words, texts: _Texts) -> _Found:
    """Which entries ``words`` find. One pass over all of them, then only over what it found."""
    found = _with_words(words, texts.all, range(len(texts.all)))
    named = _with_words(words, texts.names, found)
    rest = _without(found, named)
    placed = _with_words(words, texts.shown, rest)
    # Also without the "…" of what opens a dialog.
    name = " ".join(words)
    names = {name, f"{name}…"}
    exact = [i for i in named if texts.names[i] in names]
    return exact, _without(named, exact), placed, _without(rest, placed)


def _shown_texts(item: PaletteItem) -> tuple[str, str, str]:
    return item.label, item.where, item.description


class _Entries:
    """The entries of one origin, with their texts and what was found of them last."""

    def __init__(self) -> None:
        self._items: Sequence[PaletteItem] = ()
        self._texts: _Texts | None = None
        self._words: Words | None = None
        self._found: _Found = _NOTHING

    def find(self, items: Sequence[PaletteItem], words: Words) -> _Found:
        """Which of ``items`` ``words`` find, by the way they do."""
        if not items:
            # Nothing is compared again when they come back: another thread held the project.
            return _NOTHING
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
            self._texts = _searched(items)
        if not words:
            return (range(len(items)), *_NOTHING[1:])
        if self._texts is None:
            self._texts = _searched(items)
        if self._words != words:
            self._words, self._found = words, _compare(words, self._texts)
        return self._found


def _searched(items: Sequence[PaletteItem]) -> _Texts:
    shown = [search_text((item.label, item.where)) for item in items]
    return _Texts(
        # With one space between address and name, as the words typed are put together.
        [item.label.casefold().replace("  ", " ") for item in items],
        shown,
        [
            f"{text}\n{item.description.casefold()}" if item.description else text
            for text, item in zip(shown, items, strict=True)
        ],
    )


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
        """Up to ``rows`` entries with every word of ``query``. The one named so comes first, then
        those with the words in their name, in where they are, and in their description; those
        found alike keep their order. When there are more, the commands are kept: hundreds of
        group addresses do not push them out."""
        words = search_words(query)
        own = self._commands.find(commands, words)
        others = self._project.find(project, words)
        kept: list[tuple[int, PaletteItem]] = []
        for way, items, found in (
            (_EXACT, commands, own),
            (_EXACT, project, others),
            (_NAME, commands, own),
            (_PLACE, commands, own),
            (_NAME, project, others),
            (_PLACE, project, others),
            (_DESCRIPTION, commands, own),
            (_DESCRIPTION, project, others),
        ):
            kept.extend((way, items[i]) for i in found[way][: rows - len(kept)])
        kept.sort(key=lambda entry: entry[0])
        count = sum(map(len, own)) + sum(map(len, others))
        return PaletteMatches([item for _, item in kept], count - len(kept))
