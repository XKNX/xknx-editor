"""The size of a file or of memory as a text."""

from __future__ import annotations

from xknxeditor.app import regional
from xknxeditor.app.widgets.messages import S


def human_size(num_bytes: int) -> str:
    """A size in the unit that suits it, bytes whole and larger units with one decimal in the
    regional format, its unit as the UI language writes it ("1.2 MB", "1,2 MB", "1,2 МБ")."""
    units = (S.SIZE_BYTES, S.SIZE_KB, S.SIZE_MB, S.SIZE_GB)
    size = float(num_bytes)
    step = 0
    while size >= 1024.0 and step < len(units) - 1:
        size /= 1024.0
        step += 1
    if step == 0:
        return units[0].format(size=f"{num_bytes}")
    return units[step].format(
        size=f"{size:.1f}".replace(".", regional.regional_format().decimal)
    )
