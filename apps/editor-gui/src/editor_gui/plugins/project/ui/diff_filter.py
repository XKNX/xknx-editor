"""What Project Diff shows of a comparison: the texts of its entries, and the filter that leaves
some of them.

Without imgui, so it is tested on its own."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Literal

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.element_details import latency_options
from editor_gui.strings import get_locale
from xknxeditor.app.plugins.project.element_status import status_label, usage_label
from xknxeditor.app.plugins.project.project_diff import (
    DiffEntry,
    DiffResult,
    FieldChange,
)
from xknxeditor.app.plugins.project.space_text import (
    function_type_label,
    space_type_name,
    with_role_name,
)
from xknxeditor.app.word_search import has_words, search_text, search_words

# The entries shown: all, those in both projects or those only in one of them.
type Sides = Literal["all", "changed", "open_project", "other_project"]

SIDES: tuple[Sides, ...] = ("all", "changed", "open_project", "other_project")


def _type_text(code: str) -> str:
    """The type of a function (a KNX FunctionType code) or of a part of the building."""
    if not code or code.startswith("FT-"):
        return function_type_label(code)
    return space_type_name(code)


def _values(change: FieldChange) -> tuple[str, str]:
    """The values of a field that differs, in the open project and in the other one."""
    texts: dict[str, Callable[[str], str]] = {
        "security": lambda mode: {
            "Auto": S.GA_SECURITY_AUTO,
            "On": S.SECURITY_FORCED_ON,
            "Off": S.SECURITY_FORCED_OFF,
        }.get(mode, mode),
        "style": lambda style: {
            "ThreeLevel": S.GA_STYLE_THREE_LEVEL,
            "TwoLevel": S.GA_STYLE_TWO_LEVEL,
            "Free": S.GA_STYLE_FREE,
        }.get(style, style),
        "status": status_label,
        "type": _type_text,
        "usage": lambda usage: usage_label(usage) if usage else "",
        "latency": lambda ms: dict(latency_options()).get(int(ms), f"{ms} ms"),
    }

    def value(raw: str | bool | None) -> str:
        if isinstance(raw, bool):
            return S.BTN_YES if raw else S.BTN_NO
        text = raw or ""
        return texts[change.name](text) if change.name in texts else text

    return value(change.current), value(change.other)


def change_text(change: FieldChange, other_name: str) -> str:
    """A field that differs, with its value in the open project and in the other one, which is
    named ``other_name``."""
    if (differs := S.TOOLS_DIFF_DIFFERS.get(change.name)) is not None:
        return differs
    current, other = _values(change)
    return S.TOOLS_DIFF_VALUES.format(
        field=S.TOOLS_DIFF_FIELD[change.name],
        current=current,
        other=other,
        name=other_name,
    )


def entry_name(entry: DiffEntry) -> str:
    """What an entry is about: its address or place, and its name where nothing else in the entry
    tells that."""
    name = entry.key
    if entry.type and not entry.type.startswith("FT-"):
        kinds = S.TOOLS_DIFF_TOPOLOGY_TYPE
        name = f"{kinds.get(entry.type) or space_type_name(entry.type)} {name}"
    if (
        entry.kind == "changed"
        and entry.name
        # The key of a segment ends with its name.
        and not entry.key.endswith(f"({entry.name})")
        and all(change.name != "name" for change in entry.changes)
    ):
        name = f"{name}  {entry.name}"
    return name


def _entry_texts(entry: DiffEntry) -> Iterator[str]:
    """What the filter searches of an entry itself. The words around the values are left out, as
    every entry has them."""
    yield entry_name(entry)
    yield entry.name
    if not entry.changes:
        yield entry.detail
    for change in entry.changes:
        differs = S.TOOLS_DIFF_DIFFERS.get(change.name)
        if differs is not None:
            yield differs
        else:
            yield S.TOOLS_DIFF_FIELD[change.name]
            yield from _values(change)


def _row_texts(entry: DiffEntry) -> Iterator[str]:
    """The same of the rows below an entry."""
    for row in entry.rows:
        yield row.label
        yield with_role_name(row.current, row.roles[0])
        yield with_role_name(row.other, row.roles[1])


@dataclass(frozen=True)
class _Searched:
    """An entry as the filter searches it."""

    entry: DiffEntry
    own: str
    all: str


class DiffFilter:
    """The filter of one comparison: its ``text`` and which ``sides`` it shows."""

    def __init__(self, result: DiffResult) -> None:
        self.result = result
        self.text = ""
        self.sides: Sides = "all"
        # The texts of all entries, made when the first word is typed, with their language.
        self._searched: tuple[str, list[list[_Searched]]] | None = None
        # The entries shown, for the filter and the language they were found with.
        self._shown: tuple[object, list[list[DiffEntry]]] | None = None
        # Those (by ``id``) that only a row below them has a word of.
        self._in_rows: frozenset[int] = frozenset()

    def shown(self) -> list[list[DiffEntry]]:
        """The entries that fit, in the sections of the result; found anew only when the filter
        changes."""
        words = search_words(self.text)
        key = (words, self.sides, get_locale())
        if self._shown is not None and self._shown[0] == key:
            return self._shown[1]
        in_rows: set[int] = set()
        if words:
            shown: list[list[DiffEntry]] = []
            for section in self._texts():
                found = [
                    s
                    for s in section
                    if self._side(s.entry) and has_words(words, s.all)
                ]
                in_rows.update(
                    id(s.entry) for s in found if not has_words(words, s.own)
                )
                shown.append([s.entry for s in found])
        else:
            shown = [[e for e in s if self._side(e)] for s in self.result.sections]
        self._shown = (key, shown)
        self._in_rows = frozenset(in_rows)
        return shown

    def found_in_rows(self, entry: DiffEntry) -> bool:
        """Whether ``entry`` is only shown for what is in the rows below it."""
        return id(entry) in self._in_rows

    def _side(self, entry: DiffEntry) -> bool:
        return self.sides == "all" or self.sides == (entry.only_in or "changed")

    def _texts(self) -> list[list[_Searched]]:
        language = get_locale()
        if self._searched is None or self._searched[0] != language:
            self._searched = (
                language,
                [[_search(e) for e in s] for s in self.result.sections],
            )
        return self._searched[1]


def _search(entry: DiffEntry) -> _Searched:
    own = search_text(_entry_texts(entry))
    return _Searched(entry, own, search_text((own, *_row_texts(entry))))
