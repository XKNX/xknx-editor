"""A damaged layout file. imgui stops the app at each start with sections that do not fit
together in its settings file (cut off when the computer lost power while it was written, say), or
shows panels a pixel wide or none in its place: such sections are taken out of the file before it
is read, and the default layout comes."""

from __future__ import annotations

import re
from pathlib import Path

_DOCKING = re.compile(
    r"^\[Docking\]\[Data\]\n.*?(?=^;;;<<<|\Z)", re.MULTILINE | re.DOTALL
)
_NODE = re.compile(
    r" *(?P<kind>DockSpace|DockNode) +ID=(?P<id>0x[0-9A-F]{8})"
    r"(?: Parent=(?P<parent>0x[0-9A-F]{8}))?(?: Window=0x[0-9A-F]{8})?(?: Pos=-?\d+,-?\d+)?"
    r" Size(?:Ref)?=(?P<width>\d+),(?P<height>\d+)(?P<split> Split=[XY])?(?: [A-Za-z]+=\w+)*"
)
_DOCK_ID = re.compile(r"^DockId=(0x[0-9A-F]{8})", re.MULTILINE)
# imgui reads the sizes as 16-bit numbers.
_LARGEST = 32767


def drop_damaged_layout(ini_path: Path) -> bool:
    """Take the sections out of the layout file if they cannot be used; whether it did. The rest
    of the file (the theme, the tables) stays."""
    try:
        text = ini_path.read_text("utf-8", "replace")
    except OSError:
        return False
    found = _DOCKING.search(text)
    if found is None or _usable(found[0], text):
        return False
    try:
        ini_path.write_text(_DOCKING.sub("", text), "utf-8")
    except OSError:
        return False
    return True


def _usable(docking: str, text: str) -> bool:
    """Whether the sections ``docking`` make up one dock space, each split into two, and some
    window of the file is in one of them."""
    children: dict[str, int] = {}
    splits: set[str] = set()
    for line in docking.splitlines()[1:]:
        if not line.strip():
            continue
        node = _NODE.fullmatch(line)
        if node is None or node["id"] in children:
            return False
        if not all(0 < int(node[side]) <= _LARGEST for side in ("width", "height")):
            return False
        # imgui writes a section before those it is split into.
        if node["kind"] == "DockSpace":
            if children:
                return False
        elif node["parent"] not in splits:
            return False
        else:
            children[node["parent"]] += 1
        children[node["id"]] = 0
        if node["split"]:
            splits.add(node["id"])
    if not children or any(children[split] != 2 for split in splits):
        return False
    return any(dock in children for dock in _DOCK_ID.findall(text))
