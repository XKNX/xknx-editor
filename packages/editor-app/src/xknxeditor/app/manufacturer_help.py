"""Open manufacturer help supplied by the user's imported product archive."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from xknxeditor.app.cache import cache_dir
from xknxeditor.app.plugins.project.messages import S


@dataclass(frozen=True)
class HelpFile:
    path: Path | None = None
    language: str | None = None
    error: str = ""


def extract_help(
    source: tuple[str, str] | None,
    filenames: Mapping[str, str],
    language: str,
) -> HelpFile:
    """Cache the preferred baggage file, falling back to another supplied language.

    ``source`` is the catalog's archive path and manufacturer ID. ``filenames`` maps
    language codes to filenames inside that manufacturer's Baggages directory.
    """
    if source is None or not Path(source[0]).is_file():
        return HelpFile(error=S.MANUFACTURER_HELP_ARCHIVE_MISSING)
    preferred = language.replace("_", "-").split("-", 1)[0].lower()
    languages = sorted(filenames, key=lambda key: key != preferred)
    try:
        with ZipFile(source[0]) as archive:
            for code in languages:
                filename = filenames[code]
                member = f"{source[1]}/Baggages/{filename}"
                if member not in archive.namelist():
                    continue
                content = archive.read(member)
                target = cache_dir() / "help" / sha256(content).hexdigest()
                target.mkdir(parents=True, exist_ok=True)
                path = target / Path(filename).name
                path.write_bytes(content)
                return HelpFile(path, code)
    except (OSError, BadZipFile) as exc:
        return HelpFile(error=str(exc))
    return HelpFile(error=S.MANUFACTURER_HELP_FILE_MISSING)
