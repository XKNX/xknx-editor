"""Backups texts used outside the windows."""

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("backups", _locale_dir)


class BackupMessages:
    @property
    def STEP(self) -> dict[str, str]:
        """What a backup being made does now."""
        return {
            "copy": _("Creating a backup: copying the project…"),
            "check": _("Creating a backup: checking the project…"),
            "write": _("Creating a backup: compressing…"),
        }

    @property
    def NOT_BACKED_UP(self) -> str:
        return _(
            "No backup of {project} was made in the backup folder {folder}: {error}\n"
            "Make sure that the folder can be reached, or choose another one in the settings."
        )

    @property
    def MISSING_TEXT(self) -> str:
        return _("The project file {name} no longer exists.")

    @property
    def FILE_REPLACED(self) -> str:
        return _("The project file {name} was replaced while it was copied. Try again.")


S = BackupMessages()
