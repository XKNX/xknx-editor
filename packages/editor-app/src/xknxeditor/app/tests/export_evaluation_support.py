from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Any

from xknxeditor.app.plugins.project.service import ProjectService

# pyright: reportPrivateUsage=false

_TREE = "1.1.5"
_TIME = re.compile(rb"20\d\d-\d\d-\d\dT[0-9:.]+(?:Z|[+-][0-9:]+)?")


def _content(written: Path) -> dict[str, bytes]:
    """The files of an export, without the time it was made."""
    if written.is_dir():
        files = {
            str(f.relative_to(written)): f.read_bytes()
            for f in written.rglob("*")
            if f.is_file()
        }
    else:
        with zipfile.ZipFile(written) as archive:
            files = {
                name: archive.read(name)
                for name in archive.namelist()
                if name.startswith("P-") and not name.endswith(".signature")
            }
    assert files
    return {name: _TIME.sub(b"TIME", data) for name, data in files.items()}


def _device(project: ProjectService) -> Any:
    return next(d for d in project.devices if d.individual_address == _TREE)
