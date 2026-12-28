"""Access to the browser UI's file folder."""

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class FileInUseError(Exception):
    """A file of the file folder the app holds open (the open project) cannot be deleted."""


@dataclass(frozen=True)
class BrowserFile:
    name: str
    size: int
    modified: float
    in_use: bool


class BrowserFiles(Protocol):
    def list_files(self, folder: str = "") -> tuple[Path, list[BrowserFile]]:
        """The file folder, or ``folder`` in it ("Customers/House"), and its files, newest first.
        Raises FileNotFoundError when there is no such folder."""
        ...

    def list_folders(self, folder: str = "") -> list[str]:
        """The names of the folders in the file folder, or in ``folder`` in it."""
        ...

    def delete_file(self, name: str) -> None:
        """Delete a file by name, with its folders in front ("Customers/House.xknx"), raising
        FileInUseError for an open project file."""
        ...
