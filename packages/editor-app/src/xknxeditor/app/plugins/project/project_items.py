"""The parts of a project a comparison (see ``project_diff``) finds again in another one by the
same steps: devices, group addresses and the :class:`Item` of its trees (main and middle groups,
areas, lines and segments, rooms, functions, trades).

Pure, without imgui and database."""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol


class Element(Protocol):
    """What has an id in its project and the one of the project file it was imported from ("" for
    one added in the editor)."""

    @property
    def id(self) -> int: ...

    @property
    def source_id(self) -> str: ...


@dataclass(frozen=True)
class Member:
    """A group address of a function (``value``: its role) or a device of a trade, by its id in
    the project, with its ``label`` and how the entry shows it (``shown``)."""

    ref: int
    label: str
    shown: str
    value: str = ""


@dataclass(frozen=True)
class Item:
    """An entry of one of the project's trees as compared.

    ``place`` is what tells it from the others below the same ``parent`` (the id of the item
    above it): its number where it is ``numbered``, else its name. ``key`` is how it is shown, with
    what it is in where the name alone does not tell, and ``location`` what it is in."""

    key: str
    place: str
    fields: Mapping[str, str | bool]
    type: str = ""
    id: int = 0
    source_id: str = ""
    parent: int | None = None
    location: str = ""
    numbered: bool = False
    # The name shown for one that is added or removed, where ``key`` does not have it.
    label: str = ""
    members: tuple[Member, ...] = ()
    # The Current Line of a room: the line's id and how it is shown.
    line: int | None = None
    line_text: str = ""
    # The fields a project file of its version has no room for: no difference to another file.
    not_stored: frozenset[str] = field(default_factory=frozenset[str])


# Whether two projects are files of the same one, or even one project before and after edits
# ("later"): then an element is the same one exactly when it has the same id, and one created at
# the place of a removed one is another.
type SameProject = bool | Literal["later"]


class Matcher[T: Element]:
    """Pairs what is the same in two projects, one ``by`` after the other; ``left`` and
    ``right`` are what is still without a counterpart, in their order."""

    def __init__(self, base: Iterable[T], other: Iterable[T]) -> None:
        self.left = dict(enumerate(base))
        self.right = dict(enumerate(other))
        self.pairs: list[tuple[T, T]] = []

    def pair(self, left: int, right: int) -> None:
        self.pairs.append((self.left.pop(left), self.right.pop(right)))

    def by(
        self,
        key: Callable[[T], object | None],
        allowed: Callable[[T, T], bool] = lambda _a, _b: True,
    ) -> None:
        """Pair those with the same ``key``, except for one that is None or that several of a
        project share."""
        theirs = _unique(self.right, key)
        for k, left in _unique(self.left, key).items():
            right = theirs.get(k)
            if right is not None and allowed(self.left[left], self.right[right]):
                self.pair(left, right)

    def by_id(self, *, same_project: SameProject, reused: Collection[int] = ()) -> None:
        """Pair by the id from the imported file, then (two files of one project) by the id in
        the project where not both have one from the file. ``reused`` are the ids that stand for
        two different elements there."""
        self.by(lambda e: e.source_id or None)
        if same_project:
            self.by(
                lambda e: None if e.id in reused else e.id or None,
                lambda a, b: not (a.source_id and b.source_id),
            )

    def all(self) -> list[tuple[T | None, T | None]]:
        """The pairs, then what is only in the one or the other project."""
        return [
            *self.pairs,
            *((e, None) for e in self.left.values()),
            *((None, e) for e in self.right.values()),
        ]


def _unique[T](
    elements: Mapping[int, T], key: Callable[[T], object | None]
) -> dict[object, int]:
    """The index of each element by its ``key``, without a key that is None or shared."""
    found: dict[object, int] = {}
    shared: set[object] = set()
    for index, element in elements.items():
        k = key(element)
        if k is None:
            continue
        if k in found:
            shared.add(k)
        found[k] = index
    return {k: index for k, index in found.items() if k not in shared}


def match_items(
    base: Sequence[Item],
    other: Sequence[Item],
    *,
    same_project: SameProject,
    alike: Callable[[Item, Item], bool],
    above: Mapping[int, int] | None = None,
    reused: Collection[int] = (),
) -> Matcher[Item]:
    """Pair the items of two projects that are the same one: by their ids (see
    :meth:`Matcher.by_id`), then by their place below the same item, from the top down.
    ``above`` are the pairs of the items they are in, None where that are items of the same tree.
    Of several in one place (two rooms of the same name) those that are ``alike`` come first, then
    the remaining ones in their order."""
    matcher = Matcher(base, other)
    matcher.by_id(same_project=same_project, reused=reused)
    if same_project == "later":
        return matcher
    lefts, rights = _below(matcher.left), _below(matcher.right)
    parents: deque[tuple[int | None, int | None]] = deque([(None, None)])
    if above is None:
        parents.extend((b.id, o.id) for b, o in matcher.pairs)
    else:
        parents.extend(above.items())
    while parents:
        left_parent, right_parent = parents.popleft()
        theirs = rights.get(right_parent, {})
        for place, mine in lefts.get(left_parent, {}).items():
            free = list(theirs.get(place, ()))
            pairs: list[tuple[int, int]] = []
            waiting: list[int] = []
            for left in mine:
                same = next(
                    (r for r in free if alike(matcher.left[left], matcher.right[r])),
                    None,
                )
                if same is None:
                    waiting.append(left)
                else:
                    free.remove(same)
                    pairs.append((left, same))
            pairs.extend(zip(waiting, free, strict=False))
            for left, right in pairs:
                if above is None:
                    parents.append((matcher.left[left].id, matcher.right[right].id))
                matcher.pair(left, right)
    return matcher


def _below(items: Mapping[int, Item]) -> dict[int | None, dict[str, list[int]]]:
    """The indexes of the items by the item they are in and their place in it."""
    below: dict[int | None, dict[str, list[int]]] = {}
    for index, item in items.items():
        below.setdefault(item.parent, {}).setdefault(item.place, []).append(index)
    return below


def natural_key(text: str) -> list[tuple[int, int, str]]:
    """Orders 1/1/2 before 1/1/10 and "Room 2" before "Room 10"."""
    return [
        (1, int(part), "") if part.isdecimal() else (0, 0, part)
        for part in re.split(r"(\d+)", text.casefold())
        if part
    ]
