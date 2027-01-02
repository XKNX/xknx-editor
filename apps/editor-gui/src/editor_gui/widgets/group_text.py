"""How lists and trees show a group of group addresses."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from xknxeditor.proj.core.service import GroupRangeInfo


def group_text(node: "GroupRangeInfo") -> str:
    """A group as lists and trees show it: its number and name ("1/2  Lights"), a Free style
    range its addresses and name ("1-1024  Lights")."""
    base = node.name or f"[{node.id}]"
    number = node.address or (
        f"{node.range_start}-{node.range_end}" if node.range_end else ""
    )
    return f"{number}  {base}" if number else base
