"""What the import of a product database left out, as text."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from xknxeditor.app.messages import S

if TYPE_CHECKING:
    from xknxeditor.prod.vd import LeftOut

# The parts named; the log has all of them.
_MOST_NAMED = 20


def left_out_text(parts: Sequence[tuple[str, LeftOut]]) -> str:
    """The programs and additional files that could not be converted, one per line with the
    reason, a long list cut short with the number of the others. ``parts``: each with the file it
    is missing in, empty where only one file was imported."""
    # The programs first: without them a product cannot be used.
    ordered = sorted(parts, key=lambda named: named[1].kind != "program")
    lines = [S.LEFT_OUT_HEADING.format(count=len(ordered))]
    for source, part in ordered[:_MOST_NAMED]:
        text = S.LEFT_OUT_PROGRAM if part.kind == "program" else S.LEFT_OUT_FILE
        line = text.format(name=part.name, reason=part.reason)
        # (one line each, whatever the database has in a name)
        lines.append(" ".join((f"{source}: {line}" if source else line).split()))
    if len(ordered) > _MOST_NAMED:
        lines.append(S.LEFT_OUT_MORE.format(count=len(ordered) - _MOST_NAMED))
    return "\n".join(lines)
