"""Check that the built packages have their translations: a .mo file beside every .po file.

    python scripts/check_packages.py dist

Git has only the .po files, and a package without the .mo files would show every text in English.
Standard library only.
"""

from __future__ import annotations

import sys
import tarfile
import zipfile
from pathlib import Path


def _names(archive: Path) -> set[str]:
    if archive.suffix == ".whl":
        with zipfile.ZipFile(archive) as wheel:
            return set(wheel.namelist())
    with tarfile.open(archive) as source:
        return set(source.getnames())


def missing(folder: Path) -> list[str]:
    """The .mo files the packages in ``folder`` lack."""
    return [
        f"{archive.name}: {mo}"
        for archive in sorted([*folder.glob("*.whl"), *folder.glob("*.tar.gz")])
        for names in [_names(archive)]
        for mo in sorted(n[:-3] + ".mo" for n in names if n.endswith(".po"))
        if mo not in names
    ]


if __name__ == "__main__":
    if found := missing(Path(sys.argv[1])):
        sys.exit("Packages without compiled translations:\n" + "\n".join(found))
