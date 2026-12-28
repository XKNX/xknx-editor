"""The backup settings: where backups go, when they are made and how long they are kept. They
apply to every project and are kept in ``backups.json`` in the app's data folder."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import Any

from xknxeditor.app.file_names import in_home
from xknxeditor.app.plugins.backups.messages import S
from xknxeditor.app.settings import config_dir, load_settings, save_changed_settings

_NAME = "backups"

# The bounds of the numbers, so a hand-edited file cannot make a backup every second.
INTERVAL_MINUTES = (5, 24 * 60)
EXPIRE_DAYS = (1, 365 * 100)
KEEP_NEWEST = (0, 1000)


def default_folder() -> Path:
    return config_dir() / "backups"


def _clamp(value: int, bounds: tuple[int, int]) -> int:
    return min(max(value, bounds[0]), bounds[1])


@dataclass(frozen=True)
class BackupSettings:
    """``folder`` empty: the default folder. Automatic backups are made when a project is
    closed (``on_close``) and every ``interval_minutes`` while it changed (``interval``); with
    ``expire`` the automatic ones older than ``expire_days`` days are deleted, all but the newest
    ``keep_newest`` of each project file."""

    folder: str = ""
    on_close: bool = False
    interval: bool = False
    interval_minutes: int = 60
    expire: bool = True
    expire_days: int = 90
    keep_newest: int = 3

    @property
    def root(self) -> Path:
        """The full path of the backup folder, also for one an earlier version stored without it
        (see ``folder_notice``)."""
        if not self.folder:
            return default_folder()
        try:
            return in_home(self.folder).absolute()
        except ValueError:
            return Path(self.folder).absolute()

    def with_folder(self, text: str) -> BackupSettings:
        """The settings with the folder a user or an MCP client gave: its full path is kept.
        Raises :class:`ValueError` with the reason for a path that is not full."""
        text = text.strip()
        if not text:
            return replace(self, folder="")
        try:
            path = in_home(text)
        except ValueError:
            path = Path(text)
        if not path.is_absolute():
            raise ValueError(S.FOLDER_NOT_FULL.format(folder=text, current=self.root))
        return replace(self, folder=str(path))

    @property
    def folder_notice(self) -> str:
        """Where the backups are when an earlier version stored the folder without its full path,
        which it took from where the editor was started; else empty."""
        stored = Path(self.folder)
        if not self.folder or stored.is_absolute():
            return ""
        return S.FOLDER_STORED_SHORT.format(
            folder=self.folder, path=self.root, earlier=stored.absolute()
        )

    def clamped(self) -> BackupSettings:
        """The settings with their numbers within bounds and the folder without surrounding
        spaces (see :func:`save`; a folder being typed keeps them)."""
        return BackupSettings(
            folder=self.folder,
            on_close=self.on_close,
            interval=self.interval,
            interval_minutes=_clamp(self.interval_minutes, INTERVAL_MINUTES),
            expire=self.expire,
            expire_days=_clamp(self.expire_days, EXPIRE_DAYS),
            keep_newest=_clamp(self.keep_newest, KEEP_NEWEST),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(data: dict[str, Any]) -> BackupSettings:
        """The settings in ``data``; a missing or mistyped value keeps its default."""
        defaults = BackupSettings()
        values: dict[str, Any] = {}
        for f in fields(BackupSettings):
            value, default = data.get(f.name), getattr(defaults, f.name)
            same_type = type(value) is type(default)
            values[f.name] = value if same_type else default
        return BackupSettings(**values).clamped()


def load() -> BackupSettings:
    return BackupSettings.from_dict(load_settings(_NAME))


def save(settings: BackupSettings) -> BackupSettings:
    """Keep ``settings``, with the folder trimmed and the numbers within bounds; returns them as
    kept. What another editor changed meanwhile stays, but for the settings changed here."""
    kept = replace(settings.clamped(), folder=settings.folder.strip())
    save_changed_settings(_NAME, kept.to_dict(), BackupSettings().to_dict())
    return kept
