"""Recover texts used outside the windows."""

from __future__ import annotations

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("recover", _locale_dir)


class RecoverMessages:
    @property
    def WINDOW_TITLE(self) -> str:
        return _("Recover Project from Bus")

    def SNAPSHOT_IMPORTED(self, count: int) -> str:
        return _.plural(
            "Imported %(count)d device from %(file)s.",
            "Imported %(count)d devices from %(file)s.",
            count,
        )

    @property
    def SNAPSHOT_UNREADABLE(self) -> str:
        return _("%(file)s is no recovery snapshot: %(error)s")

    @property
    def CATALOG_LOGIN_REQUIRED(self) -> str:
        return _(
            "The application version missing from the local catalog was found in the "
            "alternative catalog. Downloading it needs an account for the alternative "
            "catalog. Register one, or enter your username and password, in Settings > "
            "Catalog."
        )

    @property
    def CATALOG_LOGIN_DEVICE(self) -> str:
        # A line per device below CATALOG_LOGIN_REQUIRED. %(number)s: the application number.
        return _(
            "%(address)s: %(manufacturer)s, application %(number)s, version %(version)s"
        )

    def CATALOG_LOGIN_MORE(self, count: int) -> str:
        # The last line below CATALOG_LOGIN_REQUIRED when not every device is named.
        return _.plural(
            "and %(count)d more device", "and %(count)d more devices", count
        )

    @property
    def VERSION_MISMATCH(self) -> str:
        return _(
            "Different application version: device %(installed)s, recovery %(used)s. "
            "Not added to the project automatically."
        )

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
    def NOT_REPLACED_CHANGED(self) -> str:
        return _(
            "Not replaced in the project: settings of the device (e.g. parameters, flags or "
            "links) were changed since it was added, and that would be lost. The new result is "
            'kept here. To use it, delete the device and choose "Add to Open Project".'
        )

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
    def DETAIL_INCOMPLETE(self) -> str:
        return _("Differs from the device: %(what)s")

    def BYTES(self, count: int) -> str:
        return _.plural("%(count)d byte", "%(count)d bytes", count)

    def GROUP_OBJECTS(self, count: int) -> str:
        return _.plural("%(count)d group object", "%(count)d group objects", count)

    @property
    def PLACE_MEMORY(self) -> str:
        return _("offset %(offset)d in memory area %(name)s")

    @property
    def PLACE_MEMORY_ADDRESS(self) -> str:
        return _("offset %(offset)d in memory area %(name)s (address %(address)s)")

    @property
    def PLACE_PROPERTY(self) -> str:
        return _("offset %(offset)d in property %(property)s of object %(object)s")

    @property
    def PLACE_PROPERTY_OF_TYPE(self) -> str:
        return _(
            "offset %(offset)d in property %(property)s of object type %(type)s, "
            "no. %(number)d"
        )

    @property
    def PLACE_VALUES(self) -> str:
        return _("%(place)s: device %(device)s, planned %(planned)s")

    @property
    def PLACE_NO_SETTINGS(self) -> str:
        return _("%(place)s: %(device)s, part of a value that no settings give")

    @property
    def PLACE_BEYOND(self) -> str:
        return _(
            '%(place)s: %(device)s, not explained by the number found for "%(setting)s"'
        )

    @property
    def PLACE_SETTING(self) -> str:
        return _("setting %(names)s")

    @property
    def PLACE_FIXED(self) -> str:
        return _("fixed value of the product %(names)s")

    def PLACES_MORE(self, count: int) -> str:
        return _.plural("%(count)d more byte", "%(count)d more bytes", count)

    def PLACES_UNKNOWN(self, count: int) -> str:
        return _.plural(
            "the place of %(count)d byte is not known",
            "the places of %(count)d bytes are not known",
            count,
        )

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
    def NEW_FAILED(self) -> str:
        return _("The project could not be created: %(error)s")


S = RecoverMessages()
