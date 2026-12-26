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
    def list_files(self) -> tuple[Path, list[BrowserFile]]:
        """The folder and its files, newest first."""
        ...

    def delete_file(self, name: str) -> None:
        """Delete a file by name, raising FileInUseError for an open project file."""
        ...
