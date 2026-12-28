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

    @property
    def FOLDER_NOT_FULL(self) -> str:
        return _(
            "{folder} is not a full path. The backup folder is still {current}.\n"
            "Enter the full path of the folder. ~ stands for your home folder."
        )

    @property
    def FOLDER_STORED_SHORT(self) -> str:
        return _(
            "The backup folder was stored without its full path: {folder}\n"
            "Backups are kept in {path} now. Earlier ones may be in {earlier}, or in a folder "
            "{folder} in the place the editor was started from then. Choose the backup folder "
            "again with its full path."
        )


S = BackupMessages()
