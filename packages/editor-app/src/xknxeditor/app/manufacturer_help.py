"""Open manufacturer help supplied by the user's imported product archive."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import cast
from zipfile import BadZipFile, ZipFile

from xknxeditor.app.cache import cache_dir
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.settings import load_settings, save_settings
from xknxeditor.proj.core.whole_file import write_whole

# The settings file and key with the SHA-256 of the help files the user agreed to open.
_SETTINGS = "app"
_ACCEPTED = "accepted_help_files"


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
                # A program that shows the file may keep it locked.
                if not _holds(path, content):
                    write_whole(path, content)
                return HelpFile(path, code)
    except (OSError, BadZipFile) as exc:
        return HelpFile(error=str(exc))
    return HelpFile(error=S.MANUFACTURER_HELP_FILE_MISSING)


def _holds(path: Path, content: bytes) -> bool:
    try:
        return path.read_bytes() == content
    except OSError:
        return False


def _accepted() -> list[str]:
    stored = load_settings(_SETTINGS).get(_ACCEPTED)
    entries = cast("list[object]", stored) if isinstance(stored, list) else []
    return [str(entry) for entry in entries]


def is_accepted(path: Path) -> bool:
    """Whether the user agreed to open a help file of this content before."""
    try:
        return sha256(path.read_bytes()).hexdigest() in _accepted()
    except OSError:
        return False


def accept(path: Path) -> None:
    """Remember by its content that the user agreed to open the help file ``path``."""
    try:
        digest = sha256(path.read_bytes()).hexdigest()
    except OSError:
        return
    if digest not in (accepted := _accepted()):
        settings = load_settings(_SETTINGS)
        settings[_ACCEPTED] = [*accepted, digest]
        save_settings(_SETTINGS, settings)
