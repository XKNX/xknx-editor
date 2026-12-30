"""Backups window texts in the same gettext domain as the service messages."""

from xknxeditor.app.plugins.backups.messages import _


class BackupStrings:
    @property
    def MENU(self) -> str:
        return _("Backups")

    @property
    def MENU_CREATE_BACKUP(self) -> str:
        return _("Create Backup…")

    @property
    def MENU_SHOW(self) -> str:
        return _("Show Backups…")

    @property
    def COMMENT_LINE(self) -> str:
        return _("Comment: {comment}")

    @property
    def MENU_SETTINGS(self) -> str:
        return _("Settings…")

    @property
    def WINDOW_TITLE(self) -> str:
        return _("Backups")

    @property
    def NO_PROJECT(self) -> str:
        return _("Open a project to see its backups.")

    @property
    def NO_BACKUPS(self) -> str:
        return _("This project has no backups yet.")

    @property
    def FOLDER(self) -> str:
        return _("Folder: {path}")

    @property
    def BTN_CREATE(self) -> str:
        return _("Create Backup…")

    @property
    def BTN_OPEN_FOLDER(self) -> str:
        return _("Open Folder")

    @property
    def BTN_COMPARE(self) -> str:
        return _("Compare")

    @property
    def BTN_RESTORE(self) -> str:
        return _("Restore…")

    @property
    def BTN_EXPORT(self) -> str:
        return _("Export as .xknx…")

    @property
    def BTN_PIN(self) -> str:
        return _("Pin")

    @property
    def BTN_UNPIN(self) -> str:
        return _("Unpin")

    @property
    def BTN_CHECK(self) -> str:
        return _("Check")

    @property
    def BTN_DELETE(self) -> str:
        return _("Delete…")

    @property
    def TIP_COMPARE(self) -> str:
        return _("Show what differs between the project now and this backup")

    @property
    def TIP_PIN(self) -> str:
        return _("A pinned backup is never deleted automatically")

    @property
    def PIN_NOT_NEEDED(self) -> str:
        return _("Backups you create yourself are never deleted automatically")

    @property
    def TIP_CHECK(self) -> str:
        return _("Check that the backup can be restored")

    @property
    def COL_CREATED(self) -> str:
        return _("Created")

    @property
    def COL_FILE(self) -> str:
        return _("Project File")

    @property
    def ANOTHER_FILE(self) -> str:
        """Below the name of a project file that is not the open one."""
        return _("Another file")

    @property
    def FILE_UNKNOWN(self) -> str:
        return _("Not known")

    @property
    def MADE_FROM(self) -> str:
        return _("Made from: {path}")

    @property
    def MADE_FROM_UNKNOWN(self) -> str:
        return _("It is not known from which project file this backup was made.")

    @property
    def COL_KIND(self) -> str:
        return _("Kind")

    @property
    def COL_COMMENT(self) -> str:
        return _("Comment")

    @property
    def COL_COMPUTER(self) -> str:
        return _("Computer")

    @property
    def COL_USER(self) -> str:
        return _("User")

    @property
    def COL_SIZE(self) -> str:
        return _("Size")

    @property
    def KIND(self) -> dict[str, str]:
        """The kinds of backups, by ``store.KIND_*``."""
        return {
            "manual": _("Manual"),
            "close": _("On close"),
            "interval": _("Interval"),
            "restore": _("Before restore"),
            "history": _("Before going back in the history"),
            "import": _("Before replacement"),
        }

    @property
    def PINNED(self) -> str:
        return _("Pinned")

    @property
    def CREATE_TITLE(self) -> str:
        return _("Create Backup")

    @property
    def CREATE_TEXT(self) -> str:
        return _("The backup holds the project as it is now.")

    @property
    def CREATE_COMMENT(self) -> str:
        return _("Comment")

    @property
    def BTN_CREATE_OK(self) -> str:
        return _("Create")

    @property
    def BTN_CANCEL(self) -> str:
        return _("Cancel")

    @property
    def BTN_OK(self) -> str:
        return _("OK")

    @property
    def CREATED(self) -> str:
        return _("Backup created: {name}")

    @property
    def FAILED(self) -> str:
        return _("The backup failed: {error}")

    @property
    def NOT_FINISHED(self) -> str:
        return _("Writing the backup took too long")

    @property
    def RESTORE_TITLE(self) -> str:
        return _("Restore Backup")

    @property
    def RESTORE_TEXT(self) -> str:
        return _(
            "Restore the project to its state of {created}?\n\nThe project as it is now is "
            "saved as a backup first, so you can go back to it."
        )

    @property
    def RESTORE_OTHER_FILE(self) -> str:
        return _(
            "This backup was made from another project file:\n{backup_path}\n\nThe open project "
            "file is:\n{open_path}\n\nThat is fine if the project was renamed or moved, or if "
            "the backup was made on another computer. But if you work with both files, {open} "
            "will then hold the project from {backup}."
        )

    @property
    def BTN_RESTORE_OK(self) -> str:
        return _("Restore")

    @property
    def STEP_TITLE(self) -> str:
        return _("Restore Step")

    @property
    def STEPS_KEPT(self) -> str:
        """After going to an older step of the history."""
        return _(
            "The next change deletes the later steps from the history. They are kept in the backup "
            "of {created} (File > Backups)."
        )

    @property
    def STEPS_NOT_KEPT(self) -> str:
        return _(
            "The later steps cannot be saved as a backup: {error}\n\nRestore the chosen step "
            "anyway? The next change then deletes the later steps for good."
        )

    @property
    def STEPS_CHANGED(self) -> str:
        return _(
            "The project changed while the backup was made, so the step was not restored. Try "
            "again."
        )

    @property
    def KEYS_MISSING_TEXT(self) -> str:
        return _("Devices with a KNX Secure key that this backup does not have:")

    @property
    def KEYS_NEEDED(self) -> str:
        return _(
            "Without its key, a device can only be used again after a reset by hand."
        )

    @property
    def CERTIFICATES_MISSING_TEXT(self) -> str:
        return _(
            "Serial numbers of scanned device certificates that this backup does not have:"
        )

    @property
    def CERTIFICATES_NEEDED(self) -> str:
        return _(
            "Without its certificate, a device can only be commissioned with KNX Secure after its "
            "label has been scanned again."
        )

    @property
    def MISSING_KEPT(self) -> str:
        return _(
            "The project as it is now is kept as a backup that is never deleted automatically. "
            "Restore that backup to get the missing data back."
        )

    @property
    def OPEN_DAMAGED_TEXT(self) -> str:
        return _(
            "The open project file {name} is damaged, so the project as it is now cannot be saved "
            "as a backup first. The backup of {created} is intact.\n\nRestore it anyway? The "
            "damaged file is kept under another name."
        )

    @property
    def KEYS_UNREADABLE(self) -> str:
        return _(
            "The KNX Secure keys in the damaged file cannot be read completely. Newer keys than "
            "those in the backup may be only in that file, and a device cannot be programmed "
            "without its key."
        )

    @property
    def MISSING_ONLY_IN_DAMAGED(self) -> str:
        return _("After the restore, only the damaged file has this data.")

    @property
    def DOWNLOADS_NOT_KNOWN(self) -> str:
        return _(
            "The damaged file does not reliably tell what was loaded into the devices since this "
            "backup was made. More devices than the project shows may need a download."
        )

    @property
    def BTN_RESTORE_ANYWAY(self) -> str:
        return _("Restore Anyway")

    @property
    def RESTORE_PASSWORD(self) -> str:
        return _(
            "The project had another password when this backup was made. Enter that password:"
        )

    @property
    def WRONG_PASSWORD(self) -> str:
        return _("Wrong password")

    @property
    def PROGRESS_RESTORE(self) -> str:
        return _("Restoring the backup…")

    @property
    def RESTORED(self) -> str:
        return _("Project restored to its state of {created}")

    def RESTORED_DEVICES(self, count: int) -> str:
        """After ``RESTORED``: how many devices no longer hold what the project says now."""
        return _.plural(
            "{count} device holds something other than this state and needs a download.",
            "{count} devices hold something other than this state and need a download.",
            count,
        )

    @property
    def RESTORE_FAILED(self) -> str:
        return _("The backup could not be restored: {error}")

    @property
    def DELETE_TITLE(self) -> str:
        return _("Delete Backup")

    @property
    def DELETE_TEXT(self) -> str:
        return _("Delete the backup of {created}? This cannot be undone.")

    @property
    def BTN_DELETE_OK(self) -> str:
        return _("Delete")

    @property
    def EXPORT_TITLE(self) -> str:
        return _("Export Backup as Project File")

    @property
    def EXPORT_FILTER(self) -> str:
        return _("XKNX Editor projects")

    @property
    def PROGRESS_EXPORT(self) -> str:
        return _("Exporting the backup…")

    @property
    def EXPORTED(self) -> str:
        return _("Backup exported: {name}")

    @property
    def PROGRESS_CHECK(self) -> str:
        return _("Checking the backup…")

    @property
    def CHECK_OK(self) -> str:
        return _("The backup is intact and can be restored.")

    @property
    def CHECK_FAILED(self) -> str:
        return _("The backup is damaged: {error}")

    @property
    def COMPARE_NAME(self) -> str:
        return _("Backup of {created}")

    @property
    def DAMAGED_TITLE(self) -> str:
        return _("Project Not Opened")

    @property
    def DAMAGED_TEXT(self) -> str:
        return _(
            "The project {name} could not be opened. The file is damaged or is not a project file."
        )

    @property
    def COPY_DAMAGED_TEXT(self) -> str:
        return _("The project {name} could not be opened. Its local copy is damaged.")

    @property
    def INACCESSIBLE_TEXT(self) -> str:
        return _(
            "The project file {name} cannot be accessed. Its drive or server may be unavailable, "
            "or you may lack permission for its folder."
        )

    @property
    def NOT_OPENED_TEXT(self) -> str:
        return _("The project {name} could not be opened. The reason is in the log.")

    @property
    def NO_BACKUP_OF_FILE(self) -> str:
        return _("No backup of this file was found in the backup folder.")

    @property
    def PROJECT_CLOSED(self) -> str:
        return _("The project {name} that was open before is now closed.")

    @property
    def DAMAGED_OFFER(self) -> str:
        return _(
            "Its newest backup is from {created}. Restore the project from it? A file that is "
            "there now is kept under another name."
        )

    @property
    def DAMAGED_KEPT(self) -> str:
        return _("The damaged file was kept as {name}.")

    @property
    def BACKUPS_HINT(self) -> str:
        return _(
            "A backup is one file with the complete project, which can be restored on its "
            "own. Each project has a folder of its own in the backup folder. A network drive or a "
            "folder synchronized with a cloud service keeps the backups off this computer."
        )

    @property
    def BACKUP_FOLDER(self) -> str:
        return _("Backup Folder")

    @property
    def BTN_CHOOSE_FOLDER(self) -> str:
        return _("Choose Folder…")

    @property
    def BTN_DEFAULT_FOLDER(self) -> str:
        return _("Default")

    @property
    def CHOOSE_FOLDER_TITLE(self) -> str:
        return _("Choose the Backup Folder")

    @property
    def ON_CLOSE(self) -> str:
        return _("Create a backup when a project is closed")

    @property
    def INTERVAL(self) -> str:
        return _("Create backups at regular intervals while a project is open")

    @property
    def INTERVAL_MINUTES(self) -> str:
        return _("Interval in Minutes")

    @property
    def EXPIRE(self) -> str:
        return _("Delete old automatic backups")

    @property
    def EXPIRE_DAYS(self) -> str:
        return _("Delete After (Days)")

    @property
    def KEEP_NEWEST(self) -> str:
        return _("Always Keep the Newest")

    @property
    def AUTOMATIC_HINT(self) -> str:
        return _(
            "An automatic backup is only made when the project changed since its newest "
            "backup. Backups you create yourself and pinned backups are never deleted "
            "automatically."
        )


S = BackupStrings()
