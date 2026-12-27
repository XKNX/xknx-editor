"""Settings shared by the editor and MCP, with localized search and visibility rules."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from xknxeditor.app.i18n import get_locale, in_english
from xknxeditor.app.word_search import matches as matches

Kind = Literal["bool", "choice", "text", "password", "int", "info", "custom"]


def _always() -> bool:
    return True


def _never() -> bool:
    return False


def _any_value(_value: Any) -> bool:
    return True


@dataclass(frozen=True, slots=True)
class Setting:
    """One setting: its name, how it is read and changed, and how the window shows it.

    ``kind`` picks the control: a checkbox (``bool``), a drop-down of ``choices`` (``choice``),
    a text, password or number field, a value to read only (``info``), or ``render`` drawing it
    (``custom``, e.g. buttons; any other kind can be drawn by a ``render`` too). ``get``/``set`` read and change the value; MCP uses them too, so
    a setting without ``set`` is read-only there. ``hint`` is shown below it and searched, like
    ``keywords``."""

    key: str
    label: Callable[[], str]
    kind: Kind
    get: Callable[[], Any] | None = None
    set: Callable[[Any], None] | None = None
    # (value, label) per choice of a drop-down.
    choices: Callable[[], Sequence[tuple[str, str]]] | None = None
    bounds: tuple[int, int] | None = None
    hint: Callable[[], str] | None = None
    keywords: Callable[[], str] | None = None
    render: Callable[[], None] | None = None
    shown: Callable[[], bool] = _always
    read_only: Callable[[], bool] = _never
    # Drawn across the whole page, its name above it, instead of beside it.
    wide: bool = False
    # A secret: MCP tells whether it is set, never the value.
    secret: bool = False
    # The values MCP may set (``settings_set``); the rest only the user sets, in the window.
    mcp_may_set: Callable[[Any], bool] = _any_value
    # A text set once its field is done (Enter, or leaving it), not with every key: setting it
    # does something (e.g. connects again). MCP sets it at once.
    applied_when_done: bool = False
    # A choice in the window may ask a question before applying the value.
    on_select: Callable[[str], None] | None = None

    def bounded(self, number: int) -> int:
        if self.bounds is None:
            return number
        return min(max(number, self.bounds[0]), self.bounds[1])


@dataclass(frozen=True, slots=True)
class SettingsPage:
    key: str
    title: Callable[[], str]
    settings: Sequence[Setting] = ()
    # A text above the page's settings, saying what they are for (searched like a hint).
    intro: Callable[[], str] | None = None


def _words(text: str) -> str:
    return " ".join(text.casefold().split())


class SettingsModel:
    """Find the currently available settings by key or search text."""

    def __init__(self, pages: Callable[[], Sequence[SettingsPage]]) -> None:
        self._pages = pages
        # The texts each setting is found by, per language: its name, hint and keywords, plus
        # its page's title, in that language and in English.
        self._search_texts: dict[tuple[str, str], tuple[str, ...]] = {}

    def pages(self) -> list[SettingsPage]:
        """The pages (categories) shown in this mode (desktop, browser, Home Assistant). The first
        page (General) stays on top as the one opened by default; the rest follow it alphabetically
        by title in the interface language. Each page keeps its own setting order."""
        shown_pages: list[SettingsPage] = []
        for page in self._pages():
            shown = [s for s in page.settings if s.shown()]
            if shown:
                shown_pages.append(
                    SettingsPage(page.key, page.title, shown, page.intro)
                )
        if not shown_pages:
            return []
        first, *rest = shown_pages
        rest.sort(key=lambda p: _words(p.title()))
        return [first, *rest]

    def setting(self, key: str) -> tuple[SettingsPage, Setting] | None:
        for page in self.pages():
            for setting in page.settings:
                if setting.key == key:
                    return page, setting
        return None

    def search(self, query: str) -> list[tuple[SettingsPage, list[Setting]]]:
        """The settings ``query`` finds, by page; all of them for an empty query."""
        found: list[tuple[SettingsPage, list[Setting]]] = []
        for page in self.pages():
            hits = [s for s in page.settings if matches(query, self._texts(page, s))]
            if hits:
                found.append((page, hits))
        return found

    def _texts(self, page: SettingsPage, setting: Setting) -> tuple[str, ...]:
        cache_key = (get_locale(), setting.key)
        texts = self._search_texts.get(cache_key)
        if texts is None:
            texts = (*_own_texts(page, setting), *_english(page, setting))
            self._search_texts[cache_key] = texts
        return texts


def _own_texts(page: SettingsPage, setting: Setting) -> tuple[str, ...]:
    texts = [page.title(), setting.label()]
    if page.intro is not None:
        texts.append(page.intro())
    if setting.hint is not None:
        texts.append(setting.hint())
    if setting.keywords is not None:
        texts.append(setting.keywords())
    return tuple(texts)


def _english(page: SettingsPage, setting: Setting) -> tuple[str, ...]:
    with in_english():
        return _own_texts(page, setting)
