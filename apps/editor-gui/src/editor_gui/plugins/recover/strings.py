"""Recover window texts in the same gettext domain as the service messages."""

from __future__ import annotations

from xknxeditor.app.plugins.recover.messages import _


class RecoverStrings:
    """Strings shown by the recover window."""

    @property
    def RANGE_START(self) -> str:
        return _("From Address")

    @property
    def RANGE_END(self) -> str:
        return _("To Address")

    @property
    def BTN_SCAN(self) -> str:
        return _("Scan")

    @property
    def BTN_STOP(self) -> str:
        return _("Stop")

    @property
    def AUTO_APPLY(self) -> str:
        return _("Add to open project when read")

    @property
    def BTN_RECOVER_SELECTED(self) -> str:
        return _("Recover Selected")

    @property
    def BTN_ADD_NEW(self) -> str:
        return _("Create New Project…")

    @property
    def BTN_ADD_MERGE(self) -> str:
        return _("Add to Open Project")

    @property
    def BTN_VERIFY(self) -> str:
        return _("Verify (Read-Only)")

    @property
    def BTN_EXPORT_SNAPSHOT(self) -> str:
        return _("Export Snapshot…")

    @property
    def BTN_IMPORT_SNAPSHOT(self) -> str:
        return _("Import Snapshot…")

    @property
    def SNAPSHOT_FILTER(self) -> str:
        return _("Recovery Snapshot (*.json)")

    @property
    def ALL_FILES(self) -> str:
        return _("All Files")

    @property
    def STATUS_VERIFYING(self) -> str:
        return _("Verifying (re-reading and comparing)…")

    def OVERVIEW_WARNINGS(self, count: int) -> str:
        return _.plural(
            "%(count)d group address has no sender or multiple senders.",
            "%(count)d group addresses have no sender or multiple senders.",
            count,
        )

    @property
    def COL_ADDRESS(self) -> str:
        return _("Address")

    @property
    def COL_MASK(self) -> str:
        return _("Mask")

    @property
    def COL_PRODUCT(self) -> str:
        return _("Product/Application")

    @property
    def COL_STATUS(self) -> str:
        return _("Status")

    @property
    def STATUS_IDLE(self) -> str:
        return _("Set an address range and scan the bus.")

    @property
    def STATUS_SCANNING(self) -> str:
        return _("Scanning the bus…")

    @property
    def STATUS_SCAN_PROGRESS(self) -> str:
        return _("Scanning %(address)s  (%(done)d/%(total)d, %(found)d found)")

    @property
    def STATUS_FETCHING(self) -> str:
        return _("Loading missing products from online catalog: %(what)s")

    @property
    def OTHER_VERSIONS(self) -> str:
        return _("Other Application Versions")

    @property
    def BTN_OTHER_VERSIONS(self) -> str:
        return _("Other Versions…")

    @property
    def OTHER_VERSION_NOTICE(self) -> str:
        return _(
            "The device runs application %(installed)s. These other versions are available "
            "in the online catalog. Loading product data does not change the device. Their "
            "suitability for recovery is unconfirmed; parameters and group objects may differ."
        )

    @property
    def BTN_LOAD_VERSION(self) -> str:
        return _("Load Product Data for Version %(version)s")

    @property
    def STATUS_RECOVERING(self) -> str:
        return _("Reading devices…")

    @property
    def STATUS_RECOVER_PROGRESS(self) -> str:
        return _("Reading %(address)s  (%(done)d/%(total)d)  -  %(stage)s")

    @property
    def STAGE_GROUP_COMMUNICATION(self) -> str:
        return _("group communication tables")

    @property
    def STAGE_PARAMETERS(self) -> str:
        return _("parameter memory")

    @property
    def COL_DETAILS(self) -> str:
        return _("Result")

    @property
    def STATUS_NOT_CONNECTED(self) -> str:
        return _("Not connected to a KNX bus.")

    @property
    def STATUS_NO_PROJECT(self) -> str:
        return _("Open or create a project to add recovered devices.")

    @property
    def SEARCH_EFFORT(self) -> str:
        return _("Search Effort")

    @property
    def SEARCH_EFFORT_HINT(self) -> str:
        return _(
            "How many values are tried for the settings a device keeps no copy of. More "
            "effort finds settings in devices with many channels, but takes longer. Unlimited "
            "goes on until no value fits better; Stop ends the search."
        )

    @property
    def EFFORT_FAST(self) -> str:
        return _("Fast")

    @property
    def EFFORT_MEDIUM(self) -> str:
        return _("Medium")

    @property
    def EFFORT_MAXIMUM(self) -> str:
        return _("Maximum")

    @property
    def EFFORT_UNLIMITED(self) -> str:
        return _("Unlimited")

    @property
    def BTN_SEARCH_AGAIN(self) -> str:
        return _("Search Again")

    @property
    def SEARCH_AGAIN_HINT(self) -> str:
        return _(
            "Searches the settings of the selected incomplete devices again in what was read "
            "from them, with the chosen search effort. Needs no bus. A device already added "
            "to the project gets the new parameters, flags and links (one undo step)."
        )

    @property
    def STATUS_SEARCH_PROGRESS(self) -> str:
        return _("Searching %(address)s again  (%(done)d/%(total)d)…")

    @property
    def NEW_IS_OPEN(self) -> str:
        return _(
            "%(name)s is the open project and is not replaced. Choose another name."
        )

    @property
    def COL_NAME(self) -> str:
        return _("Name")

    @property
    def COL_NOTE(self) -> str:
        return _("Note")

    @property
    def SILENT_TITLE(self) -> str:
        return _("Devices That Did Not Answer (%(count)d)")

    @property
    def SILENT_HINT(self) -> str:
        return _(
            "The project has these devices, but nothing answered at their addresses. Possible "
            "reasons: no power, not connected to the bus, another address than in the project, "
            "or a coupler in between that does not pass the telegrams on."
        )

    @property
    def SILENT_NOT_PROGRAMMED(self) -> str:
        return _(
            "According to the project never programmed with this address: it cannot answer "
            "there yet"
        )

    @property
    def UNREADABLE_TITLE(self) -> str:
        return _("Devices That Could Not Be Read (%(count)d)")

    @property
    def UNREADABLE_HINT(self) -> str:
        return _(
            "A device responded at these addresses, but its data could not be read."
        )

    @property
    def SCAN_PARTIAL(self) -> str:
        return _(
            "Only a part of the range was scanned. Nothing is known about the other addresses."
        )

    @property
    def SCAN_INTERRUPTED(self) -> str:
        return _(
            "The connection to the interface was interrupted during the scan. Addresses that "
            "did not answer from then on are not listed."
        )

    @property
    def COL_PROJECT(self) -> str:
        return _("Project")

    @property
    def NOT_IN_PROJECT(self) -> str:
        return _("Not in the project")

    @property
    def OTHER_VERSION(self) -> str:
        return _("%(name)s: Other version (project %(project)s, device %(device)s)")

    @property
    def OTHER_APPLICATION(self) -> str:
        return _("%(name)s: Other application")

    @property
    def NO_APPLICATION_REPORTED(self) -> str:
        return _("%(name)s: No application reported")

    @property
    def NOTHING_TO_COMPARE(self) -> str:
        return _("%(name)s: Nothing to compare")

    @property
    def HIDE_SAME(self) -> str:
        return _("Hide devices with the same application and version")

    def DEVICES_HIDDEN(self, count: int) -> str:
        return _.plural("%(count)d device hidden", "%(count)d devices hidden", count)

    def HIDDEN_SELECTED(self, count: int) -> str:
        return _.plural(
            "%(count)d of them selected", "%(count)d of them selected", count
        )


S = RecoverStrings()
