"""Names of the files the editor writes and opens."""

from __future__ import annotations

from pathlib import Path


def with_ending(path: str | Path, ending: str) -> Path:
    """``path`` with ``ending`` (".xknx") added unless it ends with it, in capitals too. A dot in
    the name is part of the name: "Haus 2.0" becomes "Haus 2.0.xknx"."""
    path = Path(path)
    if path.name.lower().endswith(ending.lower()):
        return path
    return path.with_name(f"{path.name}{ending}")


def in_home(text: str) -> Path:
    """``text`` as a path, with ``~`` and ``~/…`` standing for the user's home folder. A ``~``
    anywhere else is part of a name ("/data/~old", "~old"). Raises :class:`ValueError` when the
    system does not tell the home folder."""
    path = Path(text)
    # "./~/x" is a folder "~" here; Path has dropped the "./" already.
    if not text.startswith("~") or path.parts[0] != "~":
        return path
    try:
        return Path.home().joinpath(*path.parts[1:])
    except RuntimeError as e:
        raise ValueError(
            f"the home folder is not known; give the full path instead of {text}"
        ) from e


def full_path(text: str) -> str:
    """The full path of the file or folder ``text`` (see :func:`in_home`); one that is not full
    counts from the folder the editor was started from. A text that names nothing stays as it
    is."""
    path = in_home(text)
    return str(path.absolute()) if path.name else text


def file_name(name: str) -> str:
    """``name`` usable as a file name on every operating system."""
    cleaned = "".join("_" if ch in '<>:"/\\|?*' or ord(ch) < 32 else ch for ch in name)
    return cleaned.strip().rstrip(". ")
