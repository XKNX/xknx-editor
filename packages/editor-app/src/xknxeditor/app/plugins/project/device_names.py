"""The names of several devices added at once: one name with a running number."""

from __future__ import annotations

import re

from xknxeditor.proj.core.text_limits import MAX_NAME

_NUMBER_AT_END = re.compile(r"[0-9]+\Z")


class NumberedNameTooLongError(ValueError):
    """A name that is longer with its number than a name may be."""

    def __init__(self, name: str) -> None:
        super().__init__(
            f"the name is too long with its number: {len(name)} characters, "
            f"at most {MAX_NAME} are allowed"
        )


def numbered_names(name: str, count: int) -> list[str]:
    """The names of ``count`` devices: "Push Button" gives "Push Button 1", "Push Button 2", …; a
    name that ends with a number counts on from it and keeps its leading zeros ("Lamp 08",
    "Lamp 09", "Lamp 10"). One device gets the name as it is, and without a name all have none.
    Raises :class:`NumberedNameTooLongError` when one of them would be too long."""
    name = name.strip()
    if not name:
        return [""] * count
    if count == 1:
        names = [name]
    else:
        number = _NUMBER_AT_END.search(name)
        if number is None:
            names = [f"{name} {n}" for n in range(1, count + 1)]
        else:
            text, digits = name[: number.start()], number.group()
            first = int(digits)
            names = [f"{text}{n:0{len(digits)}d}" for n in range(first, first + count)]
    longest = max(names, key=len)
    if len(longest) > MAX_NAME:
        raise NumberedNameTooLongError(longest)
    return names
