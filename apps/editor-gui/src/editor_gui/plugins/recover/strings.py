"""User-facing strings for the recover plugin."""

from __future__ import annotations

from pathlib import Path

from editor_gui.strings import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("recover", _locale_dir)


class RecoverStrings:
    """Strings shown by the recover window."""

    @property
    def WINDOW_TITLE(self) -> str:
        return _("Recover Project from Bus")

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

    def SNAPSHOT_IMPORTED(self, count: int) -> str:
        return _.plural(
            "Imported %(count)d device from %(file)s.",
            "Imported %(count)d devices from %(file)s.",
            count,
        )

    @property
    def SNAPSHOT_FILTER(self) -> str:
        return _("Recovery Snapshot (*.json)")

    @property
    def ALL_FILES(self) -> str:
        return _("All Files")

    @property
    def SNAPSHOT_UNREADABLE(self) -> str:
        return _("%(file)s is no recovery snapshot: %(error)s")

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
    def CATALOG_LOGIN_REQUIRED(self) -> str:
        return _(
            "The application version missing from the local catalog was found in the "
            "alternative catalog. Downloading it needs an account for the alternative "
            "catalog. Register one, or enter your username and password, in Settings > "
            "Catalog."
        )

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
    def VERSION_MISMATCH(self) -> str:
        return _(
            "Different application version: device %(installed)s, recovery %(used)s. "
            "Not added to the project automatically."
        )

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

    def RECOVERED_DEVICES(self, count: int) -> str:
        return _.plural(
            "Recovered %(count)d device", "Recovered %(count)d devices", count
        )

    def GROUP_ADDRESSES(self, count: int) -> str:
        return _.plural("%(count)d group address", "%(count)d group addresses", count)

    def LINKS(self, count: int) -> str:
        return _.plural("%(count)d link", "%(count)d links", count)

    def PARAMETERS(self, count: int) -> str:
        return _.plural("%(count)d parameter", "%(count)d parameters", count)

    def PARAMETERS_UNRECOVERABLE(self, count: int) -> str:
        return _.plural(
            "%(count)d parameter cannot be recovered",
            "%(count)d parameters cannot be recovered",
            count,
        )

    def PARAMETERS_NOT_FOUND(self, count: int) -> str:
        return _.plural(
            "%(count)d parameter not found yet",
            "%(count)d parameters not found yet",
            count,
        )

    @property
    def COL_DETAILS(self) -> str:
        return _("Result")

    def APPLY_MERGED(self, count: int) -> str:
        return _.plural(
            "Added %(count)d device to the open project (%(target)s).",
            "Added %(count)d devices to the open project (%(target)s).",
            count,
        )

    def APPLY_NEW(self, count: int) -> str:
        return _.plural(
            "Created new project %(target)s with %(count)d device.",
            "Created new project %(target)s with %(count)d devices.",
            count,
        )

    def APPLY_FAILED(self, count: int) -> str:
        return _.plural(
            "%(count)d device could not be added; the reason is in the Result column.",
            "%(count)d devices could not be added; the reason is in the Result column.",
            count,
        )

    @property
    def KEPT_FAILED(self) -> str:
        return _("Reading it again failed, the earlier result is kept: %(error)s")

    @property
    def KEPT_COMPLETE(self) -> str:
        return _(
            "Reading it again gave an incomplete result, the complete earlier one is kept."
        )

    @property
    def NOT_REPLACED(self) -> str:
        return _(
            "Not replaced in the project: the device added before was removed, or its address "
            'or product was changed. "Add to Open Project" adds the result as a new device.'
        )

    @property
    def NOT_REPLACED_LOADED_KEY(self) -> str:
        return _(
            "Not replaced in the project: the device was downloaded securely, and its KNX "
            "Secure key would be deleted with it. The new result is kept here."
        )

    @property
    def STATUS_NOT_CONNECTED(self) -> str:
        return _("Not connected to a KNX bus.")

    @property
    def STATUS_NO_PROJECT(self) -> str:
        return _("Open or create a project to add recovered devices.")

    @property
    def STATE_FOUND(self) -> str:
        return _("Product found")

    @property
    def DETAIL_MASK(self) -> str:
        return _("Device mask: %(device)s; product mask: %(product)s")

    @property
    def DETAIL_NO_MASTER(self) -> str:
        return _("Mask compatibility data unavailable; only exact masks checked")

    @property
    def STATE_AMBIGUOUS(self) -> str:
        return _("Check the product and version, then select it")

    @property
    def STATE_NO_APP(self) -> str:
        return _("Not in the catalog: import its product in the Catalog")

    @property
    def STATE_UNPROGRAMMED(self) -> str:
        return _("Not programmed")

    @property
    def STATE_RECOVERED(self) -> str:
        return _("Recovered")

    @property
    def STATE_EXISTS(self) -> str:
        return _("Already in the project, skipped")

    @property
    def STATE_ERROR(self) -> str:
        return _("Error")

    @property
    def STATE_INCOMPLETE(self) -> str:
        return _("Recovered (incomplete)")

    @property
    def STATE_UNREAD(self) -> str:
        return _("Recovered (parts not read)")

    @property
    def DETAIL_UNREAD(self) -> str:
        return _("Could not be read: %(what)s")

    @property
    def UNREAD_GROUP_ADDRESSES(self) -> str:
        return _("group addresses")

    @property
    def UNREAD_LINKS(self) -> str:
        return _("links of the group objects")

    @property
    def UNREAD_FLAGS(self) -> str:
        return _("flags of the group objects")

    @property
    def UNREAD_MEMORY(self) -> str:
        return _("settings in memory area %(name)s")

    @property
    def UNREAD_PROPERTY(self) -> str:
        return _("settings in property %(property)s of object %(object)s")

    @property
    def UNREAD_PROPERTY_OF_TYPE(self) -> str:
        return _(
            "settings in property %(property)s of object type %(type)s, no. %(number)d"
        )

    @property
    def UNREAD_IN_PART(self) -> str:
        return _("%(part)s (in part)")

    def UNREAD_MORE(self, count: int) -> str:
        return _.plural(
            "%(count)d more part",
            "%(count)d more parts",
            count,
        )

    def ADDED_UNREAD(self, count: int) -> str:
        return _.plural(
            "%(count)d device was added without the parts that could not be read; they are "
            "named in the Result column.",
            "%(count)d devices were added without the parts that could not be read; they are "
            "named in the Result column.",
            count,
        )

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
            "to the project is replaced (one undo step)."
        )

    @property
    def STATUS_SEARCH_PROGRESS(self) -> str:
        return _("Searching %(address)s again  (%(done)d/%(total)d)…")

    @property
    def DETAIL_INCOMPLETE(self) -> str:
        return _("Differs from the device: %(what)s")

    def BYTES(self, count: int) -> str:
        return _.plural("%(count)d byte", "%(count)d bytes", count)

    def GROUP_OBJECTS(self, count: int) -> str:
        return _.plural("%(count)d group object", "%(count)d group objects", count)

    @property
    def DETAIL_NOT_READ(self) -> str:
        return _("Not read yet")

    @property
    def DETAIL_VERIFIED(self) -> str:
        return _("Verified")

    @property
    def DETAIL_VERIFY_NOT_LOADED(self) -> str:
        return _("Verify: tables not loaded in the device, needs a full download")

    @property
    def DETAIL_VERIFIED_BENIGN(self) -> str:
        return _("Verified, only harmless differences")

    @property
    def DETAIL_VERIFY_INCOMPLETE(self) -> str:
        return _("Verify: no difference found, but not everything could be compared")

    @property
    def DETAIL_VERIFY_NOTHING_COMPARED(self) -> str:
        return _("Verify: nothing was compared")

    @property
    def DETAIL_VERIFY_FAILED(self) -> str:
        return _("Verify failed: %(error)s")

    def DETAIL_VERIFY_DIFFERS(self, count: int) -> str:
        return _.plural(
            "Verify: %(count)d byte differs", "Verify: %(count)d bytes differ", count
        )

    @property
    def DETAIL_MORE_EFFORT(self) -> str:
        return _("more search effort may help")

    @property
    def ADDING_DEVICES(self) -> str:
        return _("Adding the devices to the project…")

    @property
    def CREATING_PROJECT(self) -> str:
        return _("Creating the project…")

    @property
    def IMPORTING_SNAPSHOT(self) -> str:
        return _("Importing the snapshot…")

    @property
    def NEW_IS_OPEN(self) -> str:
        return _(
            "%(name)s is the open project and is not replaced. Choose another name."
        )

    @property
    def NEW_FAILED(self) -> str:
        return _("The project could not be created: %(error)s")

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


S = RecoverStrings()
