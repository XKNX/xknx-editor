"""Gira X1 texts in the same gettext domain as the service messages."""

from __future__ import annotations

from xknxeditor.gira_x1.messages import _


class GiraX1Strings:
    """Strings of the Gira X1 tab of the device editor."""

    @property
    def TAB(self) -> str:
        return _("Gira X1")

    @property
    def BTN_OPEN(self) -> str:
        return _("Open Logic Project…")

    @property
    def OPEN_HINT(self) -> str:
        return _("A .gpa project of the Gira Project Assistant or an export of the X1")

    @property
    def BTN_SAVE(self) -> str:
        return _("Save Edited Logic As…")

    @property
    def SAVE_HINT(self) -> str:
        return _(
            "The edits are written to a new file; the file opened stays unchanged. AI tools edit "
            "the logic, data points and tiles over MCP."
        )

    @property
    def FILTER(self) -> str:
        return _("Gira Projects (.gpa, .zip)")

    @property
    def NOTHING_LOADED(self) -> str:
        return _("No logic is loaded. Open a .gpa project or an export of the X1.")

    def UNSAVED(self, count: int) -> str:
        return _.plural(
            "{count} edit is not saved", "{count} edits are not saved", count
        )

    def EDITS_LOST(self, count: int) -> str:
        return _.plural(
            "The project closed; {count} edit of the Gira X1 logic was not saved",
            "The project closed; {count} edits of the Gira X1 logic were not saved",
            count,
        )

    @property
    def TAB_PAGES(self) -> str:
        return _("Logic Pages")

    @property
    def TAB_CHECKS(self) -> str:
        return _("Checks")

    @property
    def TAB_ADDRESSES(self) -> str:
        return _("Group Addresses")

    @property
    def COLUMN_NAME(self) -> str:
        return _("Name")

    @property
    def COLUMN_STATE(self) -> str:
        return _("State")

    @property
    def COLUMN_NODES(self) -> str:
        return _("Nodes")

    @property
    def COLUMN_CONNECTIONS(self) -> str:
        return _("Connections")

    @property
    def COLUMN_SEVERITY(self) -> str:
        return _("Severity")

    @property
    def COLUMN_CODE(self) -> str:
        return _("Code")

    @property
    def COLUMN_PAGE(self) -> str:
        return _("Page")

    @property
    def COLUMN_NODE(self) -> str:
        return _("Node")

    @property
    def COLUMN_MESSAGE(self) -> str:
        return _("Message")

    @property
    def COLUMN_ADDRESS(self) -> str:
        return _("Address")

    @property
    def COLUMN_PROJECT_NAME(self) -> str:
        return _("Name in Project")

    @property
    def COLUMN_DATA_POINTS(self) -> str:
        return _("Data Points")

    @property
    def COLUMN_SENT_BY(self) -> str:
        return _("Sent By")

    @property
    def COLUMN_TRIGGERS(self) -> str:
        return _("Triggers")

    @property
    def COLUMN_USE(self) -> str:
        return _("Use")

    @property
    def STATE_ACTIVE(self) -> str:
        return _("Runs")

    @property
    def STATE_INACTIVE(self) -> str:
        return _("Switched off")

    @property
    def STATE_UNASSIGNED(self) -> str:
        return _("On no device")

    @property
    def SEVERITY_ERROR(self) -> str:
        return _("Error")

    @property
    def SEVERITY_WARNING(self) -> str:
        return _("Warning")

    @property
    def SEVERITY_INFO(self) -> str:
        return _("Info")

    @property
    def NO_FINDINGS(self) -> str:
        return _("No findings")

    @property
    def NOT_IN_PROJECT(self) -> str:
        return _("Not in the project")

    @property
    def NO_ADDRESSES(self) -> str:
        return _("The running logic pages use no group addresses.")

    @property
    def USE_SENDS(self) -> str:
        return _("Sends on it")

    @property
    def USE_TRIGGERED(self) -> str:
        return _("Triggered by it")

    @property
    def LOADED(self) -> str:
        return _("Logic loaded: {name}")

    @property
    def SAVED(self) -> str:
        return _("Logic saved to {path}")

    @property
    def DISCARD_TITLE(self) -> str:
        return _("Discard Logic Edits")

    @property
    def DISCARD_TEXT(self) -> str:
        return _(
            "The loaded logic has edits that are not saved. Open the other file and discard them?"
        )

    @property
    def BTN_DISCARD(self) -> str:
        return _("Discard and Open")

    @property
    def TASK_LOAD(self) -> str:
        return _("Loading the Gira X1 logic")

    @property
    def TASK_SAVE(self) -> str:
        return _("Saving the Gira X1 logic")

    @property
    def TAB_DATAPOINTS(self) -> str:
        return _("Data Points")

    @property
    def TAB_TILES(self) -> str:
        return _("Tiles")

    @property
    def COLUMN_SENDS_ON(self) -> str:
        return _("Sends On")

    @property
    def COLUMN_READS_FROM(self) -> str:
        return _("Reads From")

    @property
    def COLUMN_LISTENS_TO(self) -> str:
        return _("Listens To")

    @property
    def COLUMN_TYPE(self) -> str:
        return _("Type")

    @property
    def COLUMN_LOGICAL_NAME(self) -> str:
        return _("Logical Name")

    @property
    def COLUMN_DEVICE(self) -> str:
        return _("Device")

    @property
    def COLUMN_STATUS(self) -> str:
        return _("Status")

    @property
    def COLUMN_NEW_NAME(self) -> str:
        return _("New Name")

    @property
    def COLUMN_TILES(self) -> str:
        return _("Tiles")

    @property
    def COLUMN_LOGIC_PAGES(self) -> str:
        return _("Logic Pages")

    @property
    def COLUMN_TIMERS(self) -> str:
        return _("Timers")

    @property
    def COLUMN_ROOMS(self) -> str:
        return _("Rooms")

    @property
    def COLUMN_CHECK(self) -> str:
        return _("Check")

    @property
    def COLUMN_DETAILS(self) -> str:
        return _("Details")

    @property
    def NO_DATAPOINTS(self) -> str:
        return _("The project has no KNX data points.")

    @property
    def NO_TILES(self) -> str:
        return _("The project has no tiles.")

    @property
    def NAME_SAME(self) -> str:
        return _("Same")

    @property
    def NAME_DIFFERENT(self) -> str:
        return _("Different")

    @property
    def NAME_SPACING(self) -> str:
        return _("Only the spaces differ")

    @property
    def NAME_AMBIGUOUS(self) -> str:
        return _("Its group addresses have different names")

    @property
    def NAME_SHARED(self) -> str:
        return _("Another data point sends on its group address too")

    @property
    def BTN_TAKE_NAMES(self) -> str:
        return _("Take Names from the KNX Project…")

    @property
    def TAKE_NAMES_HINT(self) -> str:
        return _(
            "Renames the data points whose group address has another name in the KNX project. "
            "Their logical names stay, so tiles and logic keep them."
        )

    @property
    def TAKE_NAMES_TITLE(self) -> str:
        return _("Take Names from the KNX Project")

    def TAKE_NAMES_TEXT(self, count: int) -> str:
        return _.plural(
            "{count} data point gets the name of its group address in the KNX project.",
            "{count} data points get the names of their group addresses in the KNX project.",
            count,
        )

    @property
    def BTN_RENAME(self) -> str:
        return _("Rename")

    def RENAMED(self, count: int) -> str:
        return _.plural(
            "{count} data point renamed", "{count} data points renamed", count
        )

    @property
    def RENAME_CHANGED(self) -> str:
        return _("The data points changed meanwhile; look at their names again.")

    @property
    def TASK_RENAME(self) -> str:
        return _("Renaming the data points of the Gira X1")

    @property
    def BTN_EXPORT_CSV(self) -> str:
        return _("Export CSV…")

    @property
    def EXPORT_CSV_TITLE(self) -> str:
        return _("Export Data Points")

    @property
    def EXPORTED(self) -> str:
        return _("Data points exported to {path}")

    @property
    def CHECKS_CONTENT(self) -> str:
        return _("Data Points and Tiles")

    @property
    def CHECK_TYPE_CLASH(self) -> str:
        return _("Data points of different types on one address")

    @property
    def CHECK_SHARED_WRITE(self) -> str:
        return _("Several data points send on one address")

    @property
    def CHECK_WITHOUT_ADDRESS(self) -> str:
        return _("Data point without a group address")

    @property
    def CHECK_UNUSED(self) -> str:
        return _("Data point nothing uses")

    @property
    def CHECK_EMPTY_SLOT(self) -> str:
        return _("Slot of a tile linked to no data point")

    @property
    def PASSWORD_TITLE(self) -> str:
        return _("Password of the Gira Project")

    @property
    def PASSWORD_TEXT(self) -> str:
        return _("The file is protected by a password.")

    @property
    def PROTECTED(self) -> str:
        return _("Opened with its password; the edited logic is saved without one.")


S = GiraX1Strings()
