"""Compiles the translations: gettext reads .mo files, Git has only the .po files they are made from.

Used by ``scripts/translations.py``, the build hooks of the packages (``hatch_build.py``), the desktop
app's spec, the tests, and an editor started from a checkout. An installed editor has the .mo files.
The build hooks run this file without the editor installed, so it must not import from it. Babel is
a development dependency and only imported to compile.
"""

from __future__ import annotations

import io
import logging
import os
from datetime import UTC, datetime
from pathlib import Path

_log = logging.getLogger(__name__)

# Babel writes a date into every file. Always the same one, so that the same texts give the same file.
_DATE = datetime(2000, 1, 1, tzinfo=UTC)


def po_files(root: Path) -> list[Path]:
    """The .po files of the repository or of one of its packages."""
    return [
        path
        for src in ("src", "apps/*/src", "packages/*/src")
        for path in sorted(root.glob(f"{src}/**/locales/*/LC_MESSAGES/*.po"))
    ]


def compile_file(po: Path) -> bool:
    """Compile a .po file. Whether its .mo file changed."""
    from babel.messages.mofile import write_mo
    from babel.messages.pofile import read_po

    with po.open("rb") as stream:
        catalog = read_po(stream, locale=po.parents[1].name)
    catalog.creation_date = _DATE
    compiled = io.BytesIO()
    write_mo(compiled, catalog)
    mo = po.with_suffix(".mo")
    if mo.is_file() and mo.read_bytes() == compiled.getvalue():
        mo.touch()
        return False
    # In one step: another editor may be reading the file.
    temporary = po.with_suffix(f".{os.getpid()}.tmp")
    temporary.write_bytes(compiled.getvalue())
    temporary.replace(mo)
    return True


def is_outdated(po: Path) -> bool:
    """Whether the .mo of a .po file is missing or older."""
    mo = po.with_suffix(".mo")
    return not mo.is_file() or mo.stat().st_mtime < po.stat().st_mtime


def compile_outdated(root: Path) -> None:
    """Compile the .po files of the repository or a package whose .mo is missing or older."""
    for po in po_files(root):
        if is_outdated(po):
            compile_file(po)


def compile_for_checkout() -> None:
    """Compile what is missing or older when the editor runs from a checkout. Without Babel, in a
    folder it cannot write to, or with a mistake in a .po file, the editor still starts, with these
    texts in English. The warning only goes to the terminal, as the editor has no log yet."""
    parents = Path(__file__).resolve().parents
    if parents[2].name != "src":
        return
    for po in po_files(parents[5]):
        try:
            if is_outdated(po):
                compile_file(po)
        except ImportError as error:
            _log.warning("Translations not compiled: %s", error)
            return
        # Babel raises ValueError for some mistakes in a .po file.
        except (OSError, ValueError) as error:
            _log.warning("%s not compiled: %s", po, error)
