"""Shared editor texts."""

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("editor_gui", _locale_dir)


class EditorMessages:
    @property
    def USER_INTERFACE(self) -> str:
        return _("User Interface")

    @property
    def INTERFACE_CLASSIC(self) -> str:
        return _("Classic")

    @property
    def INTERFACE_NEXT_START(self) -> str:
        return _("The user interface will change the next time you start the editor.")

    @property
    def INTEGRATION_UNAVAILABLE(self) -> str:
        return _("The {name} integration is unavailable.")

    @property
    def PARAM_OFF(self) -> str:
        return _("Off")

    @property
    def PARAM_ON(self) -> str:
        return _("On")

    def time_unit(self, unit: str) -> str:
        """Name of a time parameter's unit shown next to its value."""
        names = {
            "Hours": _("Hours"),
            "Minutes": _("Minutes"),
            "Seconds": _("Seconds"),
            "HundredMilliseconds": _("x 100 ms"),
            "TenMilliseconds": _("x 10 ms"),
            "Milliseconds": _("Milliseconds"),
        }
        # The packed units are stored as a count of seconds or of milliseconds.
        names["PackedDaysHoursMinutesAndSeconds"] = names["Seconds"]
        names["PackedSecondsAndMilliseconds"] = names["Milliseconds"]
        names["PackedMinutesSecondsAndMilliseconds"] = names["Milliseconds"]
        return names.get(unit, unit)

    @property
    def STATUS_NO_PROJECT(self) -> str:
        return _("No project open")

    @property
    def MENU_FILE(self) -> str:
        return _("File")

    @property
    def MENU_SAVE_AS(self) -> str:
        return _("Save As…")

    @property
    def FILLING_CATALOG(self) -> str:
        return _("Filling the product catalog")

    @property
    def CATALOG_NOT_USABLE_NOW(self) -> str:
        return _(
            "The product catalog cannot be used now ({error}). Another program may have locked "
            "it, or access to it is denied."
        )

    @property
    def IMPORT_NOTES_TITLE(self) -> str:
        return _("Good to Know")

    @property
    def IMPORT_NOTES_INTRO_IMPORT(self) -> str:
        return _(
            "Your project opened fine and everything you need to work with is here. "
            "A few extra details from the original file are shown a bit more simply:"
        )

    @property
    def IMPORT_NOTES_INTRO_EXPORT(self) -> str:
        return _(
            "This project came from a file with a few extra details this editor does not "
            "use. The export leaves these out:"
        )

    @property
    def IMPORT_NOTES_TITLE_MISSING(self) -> str:
        return _("Not Everything Was Imported")

    @property
    def IMPORT_NOTES_INTRO_IMPORT_MISSING(self) -> str:
        return _("The project is open, but parts of the original file are missing:")

    @property
    def IMPORT_NOTES_INTRO_EXPORT_MISSING(self) -> str:
        return _(
            "This project was imported without some parts of the original file. They can be "
            "missing in this export too:"
        )

    @property
    def IMPORT_NOTE_NEWER_PROJECT_SCHEMA(self) -> str:
        return _(
            "The original file has project format {version}, which was too new for this "
            "editor. Some of its data can be missing. If your ETS can export the project in "
            "format {supported}, import that file instead."
        )

    @property
    def IMPORT_NOTE_NEWER_PRODUCT_SCHEMA(self) -> str:
        return _(
            "The product data in the original file has format {version} and could not be "
            "read. Devices whose products are not in the catalog cannot be edited. Import "
            "the .knxprod files of these products and open the project again."
        )

    def IMPORT_NOTE_SKIPPED_INSTALLATIONS(self, count: int) -> str:
        return _.plural(
            "{count} more installation of the original file was not imported ({files}). Its "
            "devices and group addresses are missing here and in every export. Keep the "
            "original file.",
            "{count} more installations of the original file were not imported ({files}). "
            "Their devices and group addresses are missing here and in every export. Keep "
            "the original file.",
            count,
        )

    def IMPORT_NOTE_SKIPPED_DEVICES(self, count: int) -> str:
        return _.plural(
            "{count} device of the original file was not imported ({devices}). It is missing "
            "here and in every export. Keep the original file.",
            "{count} devices of the original file were not imported ({devices}). They are "
            "missing here and in every export. Keep the original file.",
            count,
        )

    def IMPORT_NOTE_INCOMPLETE_DEVICES(self, count: int) -> str:
        return _.plural(
            "{count} device was imported without some of its data, which could not be read "
            "({devices}). Check it before you program it.",
            "{count} devices were imported without some of their data, which could not be "
            "read ({devices}). Check them before you program them.",
            count,
        )

    def IMPORT_NOTE_UNREADABLE_PRODUCTS(self, count: int) -> str:
        return _.plural(
            "{count} device cannot be edited, as the data of its product could not be read: "
            "{products}. Get the product from the online catalog, or load its .knxprod file. "
            "The device is complete then.",
            "{count} devices cannot be edited, as the data of their products could not be "
            "read: {products}. Get the products from the online catalog, or load their "
            ".knxprod files. The devices are complete then.",
            count,
        )

    def IMPORT_NOTE_MISSING_FUNCTION_ADDRESSES(self, count: int) -> str:
        return _.plural(
            "{count} function refers to group addresses that are missing in the original "
            "file. It was imported without them: {functions}",
            "{count} functions refer to group addresses that are missing in the original "
            "file. They were imported without them: {functions}",
            count,
        )

    def IMPORT_NOTE_UNKNOWN_SPACE_TYPES(self, count: int) -> str:
        return _.plural(
            "{count} building part has a type this editor does not know. It was imported as "
            "a general building part: {parts}",
            "{count} building parts have a type this editor does not know. They were "
            "imported as general building parts: {parts}",
            count,
        )

    def IMPORT_NOTE_MISSING_LINK_ADDRESSES(self, count: int) -> str:
        return _.plural(
            "{count} group object is linked to group addresses that are not in the "
            "project. These links were left out: {objects}",
            "{count} group objects are linked to group addresses that are not in the "
            "project. These links were left out: {objects}",
            count,
        )

    def IMPORT_NOTE_DAMAGED_PRODUCT_FILES(self, count: int) -> str:
        return _.plural(
            "{count} product file is damaged in the original file: {files}. The project "
            "cannot be exported because of it. Get an undamaged copy of the original file "
            "and import that one.",
            "{count} product files are damaged in the original file: {files}. The project "
            "cannot be exported because of them. Get an undamaged copy of the original "
            "file and import that one.",
            count,
        )

    def IMPORT_NOTE_UNUSABLE_CERTIFICATES(self, count: int) -> str:
        return _.plural(
            "{count} device certificate of the original file cannot be used, as its serial "
            "number or key is not valid: {serials}. Add it again from the label of the "
            "device before you commission the device securely.",
            "{count} device certificates of the original file cannot be used, as their "
            "serial numbers or keys are not valid: {serials}. Add them again from the "
            "labels of the devices before you commission the devices securely.",
            count,
        )

    def IMPORT_NOTE_AND_MORE(self, count: int) -> str:
        return _.plural("{items} and {count} more", "{items} and {count} more", count)

    @property
    def IMPORT_NOTE_DIFFERENT_COUNTS(self) -> str:
        return _(
            "The numbers in the original file and in the project differ for an unknown "
            "reason. {kind}: {in_file} in the file, {stored} in the project. Keep the "
            "original file."
        )

    @property
    def IMPORT_NOTE_COUNTED_KINDS(self) -> dict[str, str]:
        return {
            "devices": _("Devices"),
            "group_addresses": _("Group Addresses"),
            "links": _("Links"),
            "building_parts": _("Building Parts"),
            "functions": _("Functions"),
        }

    def IMPORT_NOTE_MULTIPLE_INSTALLATIONS(self, count: int) -> str:
        return _.plural(
            "The original file had {count} installation. It was combined into one.",
            "The original file had {count} installations. They were combined into one.",
            count,
        )

    def IMPORT_NOTE_UNASSIGNED_DEVICES(self, count: int) -> str:
        return _.plural(
            "{count} device isn't assigned to a line. It's kept in the project and "
            "included on export, but can't be edited here yet.",
            "{count} devices aren't assigned to a line. They're kept in the project "
            "and included on export, but can't be edited here yet.",
            count,
        )

    def IMPORT_NOTE_COM_OBJECT_TEXT_OVERRIDES(self, count: int) -> str:
        return _.plural(
            "{count} group object had an extra description in the original file. The "
            "custom name and function are kept; only that description is not shown "
            "here.",
            "{count} group objects had an extra description in the original file. The "
            "custom name and function are kept; only that description is not shown "
            "here.",
            count,
        )

    @property
    def IMPORT_NOTE_EXAMPLES(self) -> str:
        return _("For example: {examples}")

    def IMPORT_NOTE_IP_CONFIG(self, count: int) -> str:
        return _.plural(
            "{count} IP or function setting from the original file is not used here.",
            "{count} IP or function settings from the original file are not used here.",
            count,
        )

    def IMPORT_NOTE_MULTI_SEGMENT(self, count: int) -> str:
        return _.plural(
            "{count} line has several segments. ETS 5 does not know segments, so in this "
            "file the devices are directly on the line.",
            "{count} lines have several segments. ETS 5 does not know segments, so in this "
            "file the devices are directly on the lines.",
            count,
        )

    def IMPORT_NOTE_DROPPED_DUPLICATE_LINES(self, count: int) -> str:
        return _.plural(
            "{count} line had the same address in different installations. One of each "
            "was kept when combining.",
            "{count} lines had the same address in different installations. One of "
            "each was kept when combining.",
            count,
        )

    @property
    def EXPORT_PROGRESS_TEXT(self) -> str:
        return _("Exporting {name} — this can take a while for large projects.")

    @property
    def EXPORT_OPENS(self) -> str:
        # {ets} is "ETS 5" or "ETS 6". The reasons below follow the answer in the same line.
        return _("{ets} can open the file.")

    @property
    def EXPORT_REJECTED(self) -> str:
        return _("{ets} will reject the file.")

    @property
    def EXPORT_OPENS_UNKNOWN(self) -> str:
        return _("It is not known whether {ets} can open the file.")

    @property
    def EXPORT_NOT_FOR_ETS(self) -> str:
        return _("This file is not made for ETS: ETS may reject it.")

    @property
    def EXPORT_REASON_NO_KEY(self) -> str:
        return _("No signing key is set.")

    @property
    def EXPORT_REASON_MISSING_DATA(self) -> str:
        return _("It lacks product data the project refers to.")

    @property
    def EXPORT_REASON_NEWER_DATA(self) -> str:
        return _("The product data of some devices only exists for a newer ETS.")

    @property
    def EXPORT_REASON_FILE_NAMES(self) -> str:
        return _(
            "The signature may be invalid, as some file names contain special characters."
        )

    @property
    def EXPORT_REASON_MISSING_PRODUCT(self) -> str:
        return _("The product of a device is missing in the file.")

    @property
    def EXPORT_REASON_LONG_NAMES(self) -> str:
        return _("Some names are longer than a KNX project allows.")

    @property
    def EXPORT_REASON_NO_CERTIFICATE(self) -> str:
        return _(
            "ETS 6 asks for a certificate, and the editor does not know whether that holds "
            "for small projects too."
        )

    @property
    def EXPORT_REASON_PROJECT_SIZE(self) -> str:
        return _(
            "The editor does not know whether ETS 5 opens projects of any size without a "
            "dongle."
        )

    @property
    def EXPORT_SUMMARY_FILE_SIZE(self) -> str:
        return _("File Size")

    @property
    def EXPORT_SUMMARY_PROJECT(self) -> str:
        return _("Project")

    @property
    def EXPORT_SUMMARY_FORMAT(self) -> str:
        return _("Format")

    @property
    def EXPORT_SUMMARY_DEVICES(self) -> str:
        return _("Devices")

    @property
    def EXPORT_SUMMARY_BUILDINGS(self) -> str:
        return _("Buildings")

    @property
    def EXPORT_SUMMARY_GROUP_ADDRESSES(self) -> str:
        return _("Group Addresses")

    @property
    def EXPORT_SUMMARY_GROUP_OBJECT_LINKS(self) -> str:
        return _("Group Object Links")

    @property
    def EXPORT_SUMMARY_TOPOLOGY(self) -> str:
        return _("Areas/Lines")

    @property
    def EXPORT_SUMMARY_FLOORS_ROOMS(self) -> str:
        return _("Floors/Rooms")

    @property
    def EXPORT_SUMMARY_FUNCTIONS(self) -> str:
        return _("Functions")

    @property
    def EXPORT_SUMMARY_MASTER_VERSION(self) -> str:
        return _("KNX Master Version")

    @property
    def EXPORT_SUMMARY_EXPORTED_AT(self) -> str:
        return _("Exported at")

    @property
    def EXPORT_SUMMARY_MANUFACTURERS(self) -> str:
        return _("Manufacturer Data (M Folders)")

    @property
    def EXPORT_SUMMARY_SIGNED(self) -> str:
        return _("Signed")

    @property
    def EXPORT_SUMMARY_CERTIFICATE(self) -> str:
        return _("Certificate")

    @property
    def EXPORT_SUMMARY_YES(self) -> str:
        return _("yes")

    @property
    def EXPORT_SUMMARY_NO(self) -> str:
        return _("no")

    @property
    def EXPORT_CLEANED_TEXTS(self) -> str:
        # A list of the texts follows.
        return _(
            "These texts contain invisible control characters, which the file cannot hold. They "
            "were left out of the file or became a space:"
        )

    def EXPORT_SUMMARY_LEFT_OUT(self, count: int) -> str:
        return _.plural(
            "This device is missing in the file, as the chosen ETS version cannot read its "
            "product data. The project still has it:",
            "These devices are missing in the file, as the chosen ETS version cannot read their "
            "product data. The project still has them:",
            count,
        )

    def EXPORT_SUMMARY_NO_PRODUCT(self, count: int) -> str:
        # A list of the devices follows.
        return _.plural(
            "Import the missing product into the catalog and export again. The file does not have "
            "the product of this device:",
            "Import the missing products into the catalog and export again. The file does not have "
            "the products of these devices:",
            count,
        )

    @property
    def EXPORT_SUMMARY_UNSIGNED(self) -> str:
        return _(
            "The signature of this export may be invalid, so ETS may reject the import: the file "
            "names below contain special characters whose sort order is unknown (e.g. Cyrillic or "
            "Japanese). Rename these files in the original project and import it again."
        )

    @property
    def EXPORT_SUMMARY_NO_KEY(self) -> str:
        return _(
            "ETS will reject this file: it has to be signed with a signing key, and none was set "
            "for the export. The editor can still open it. For ETS, set the key under {place} and "
            "export the project again."
        )

    @property
    def EXPORT_SUMMARY_NOT_CERTIFIED(self) -> str:
        return _(
            "No certificate was requested, as it would not be valid without a correct signature."
        )

    @property
    def EXPORT_SUMMARY_INCOMPAT(self) -> str:
        return _(
            "This file will NOT import into the chosen ETS version: the product data of these "
            "manufacturers only exists for a newer ETS (e.g. an ETS 6 product in an ETS 5 "
            "export), so the whole project is rejected."
        )

    def EXPORT_SUMMARY_INCOMPAT_LEAVE_OUT(self, count: int) -> str:
        return _.plural(
            "Export for the newer ETS, or leave the affected device out of the file. The project "
            "keeps it.",
            "Export for the newer ETS, or leave the affected devices out of the file. The project "
            "keeps them.",
            count,
        )

    @property
    def SETTINGS_TITLE(self) -> str:
        return _("Settings")

    @property
    def SETTINGS_PAGE_GENERAL(self) -> str:
        return _("General")

    @property
    def SIGNING_KEY_TITLE(self) -> str:
        return _(".knxproj Signing Key")

    @property
    def SIGNING_KEY_PLACE(self) -> str:
        """Where the signing key is set, by the names the Settings window shows."""
        return (
            f"{self.SETTINGS_TITLE} > {self.SETTINGS_PAGE_GENERAL} > "
            f"{self.SIGNING_KEY_TITLE}"
        )

    @property
    def PROGRESS_DEVICES(self) -> str:
        return _("{done}/{total} devices")

    @property
    def LEFT_OUT_HEADING(self) -> str:
        return _("Left out, as it could not be converted ({count}):")

    @property
    def LEFT_OUT_PROGRAM(self) -> str:
        return _("Application program {name}: {reason}")

    @property
    def LEFT_OUT_FILE(self) -> str:
        return _("Additional file {name}: {reason}")

    @property
    def LEFT_OUT_MORE(self) -> str:
        return _("More, all of them in the log: {count}")

    @property
    def KNXPROD_IMPORT_DIFFERS(self) -> str:
        return _(
            "These products are in the catalog from a project, with other product data than this "
            "file has. The catalog keeps the data from the project. To use the file's data, delete "
            "the products from the catalog and load the file again:"
        )

    @property
    def KNXPROD_IMPORT_APPLICATION_DIFFERS(self) -> str:
        return _(
            "These products are in the catalog from a project and share an application program "
            "with this file, but its content differs. Devices with this application program use "
            "either the version from the project or the one from the file:"
        )

    @property
    def PROJECT_ELSEWHERE_TEXT(self) -> str:
        return _(
            "{name} is already open in another XKNX Editor. Once one of the two has changed it, "
            "the other can change it only after opening it again."
        )

    @property
    def FLAG_LETTER_COMMUNICATION(self) -> str:
        return _("C")

    @property
    def FLAG_LETTER_READ(self) -> str:
        return _("R")

    @property
    def FLAG_LETTER_WRITE(self) -> str:
        return _("W")

    @property
    def FLAG_LETTER_TRANSMIT(self) -> str:
        return _("T")

    @property
    def FLAG_LETTER_UPDATE(self) -> str:
        return _("U")

    @property
    def FLAG_LETTER_READ_ON_INIT(self) -> str:
        return _("I")

    @property
    def FLAG_NAME_COMMUNICATION(self) -> str:
        return _("Communication")

    @property
    def FLAG_NAME_READ(self) -> str:
        return _("Read")

    @property
    def FLAG_NAME_WRITE(self) -> str:
        return _("Write")

    @property
    def FLAG_NAME_TRANSMIT(self) -> str:
        return _("Transmit")

    @property
    def FLAG_NAME_UPDATE(self) -> str:
        return _("Update")

    @property
    def FLAG_NAME_READ_ON_INIT(self) -> str:
        return _("Read on Init")

    @property
    def LANGUAGE_ENGLISH(self) -> str:
        return _("English")

    @property
    def LANGUAGE_GERMAN(self) -> str:
        return _("German")

    @property
    def LANGUAGE_DUTCH(self) -> str:
        return _("Dutch")

    @property
    def LANGUAGE_SPANISH(self) -> str:
        return _("Spanish")

    @property
    def LANGUAGE_GREEK(self) -> str:
        return _("Greek")

    @property
    def LANGUAGE_CHINESE(self) -> str:
        return _("Simplified Chinese")

    @property
    def LANGUAGE_JAPANESE(self) -> str:
        return _("Japanese")

    @property
    def LANGUAGE_CZECH(self) -> str:
        return _("Czech")

    @property
    def LANGUAGE_DANISH(self) -> str:
        return _("Danish")

    @property
    def LANGUAGE_FINNISH(self) -> str:
        return _("Finnish")

    @property
    def LANGUAGE_FRENCH(self) -> str:
        return _("French")

    @property
    def LANGUAGE_ITALIAN(self) -> str:
        return _("Italian")

    @property
    def LANGUAGE_NORWEGIAN(self) -> str:
        return _("Norwegian")

    @property
    def LANGUAGE_POLISH(self) -> str:
        return _("Polish")

    @property
    def LANGUAGE_PORTUGUESE(self) -> str:
        return _("Portuguese")

    @property
    def LANGUAGE_RUSSIAN(self) -> str:
        return _("Russian")

    @property
    def LANGUAGE_SWEDISH(self) -> str:
        return _("Swedish")

    @property
    def LANGUAGE_TURKISH(self) -> str:
        return _("Turkish")

    @property
    def LANGUAGE_UKRAINIAN(self) -> str:
        return _("Ukrainian")

    @property
    def LANGUAGE_ALBANIAN(self) -> str:
        return _("Albanian")

    @property
    def LANGUAGE_HUNGARIAN(self) -> str:
        return _("Hungarian")

    @property
    def LANGUAGE_ROMANIAN(self) -> str:
        return _("Romanian")

    @property
    def LANGUAGE_SLOVAK(self) -> str:
        return _("Slovak")

    @property
    def LANGUAGE_SLOVENIAN(self) -> str:
        return _("Slovenian")

    @property
    def LANGUAGE_ICELANDIC(self) -> str:
        return _("Icelandic")


S = EditorMessages()
