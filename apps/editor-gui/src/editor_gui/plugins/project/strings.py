from pathlib import Path

from editor_gui.strings import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("project", _locale_dir)


class ProjectStrings:
    # A change that could not be written to the project file. {save_as} is the menu command
    # in quotes ("File > Save As…"), {path} the file.
    @property
    def WRITE_ERROR_MOVED(self) -> str:
        return _(
            "The change was not saved: the project file {path} was renamed, moved or "
            "deleted. Save the project to a new file with {save_as}, or put the file "
            "back and try again."
        )

    @property
    def WRITE_ERROR_READ_ONLY(self) -> str:
        return _(
            "The change was not saved: the project file {path} or its folder is "
            "write-protected. Save the project somewhere else with {save_as}, or "
            "remove the write protection and open the project again."
        )

    @property
    def WRITE_ERROR_FULL(self) -> str:
        return _(
            "The change was not saved: the disk with the project file {path} is full. "
            "Free up some space and try again, or save the project to another disk "
            "with {save_as}."
        )

    @property
    def WRITE_ERROR_IN_USE(self) -> str:
        return _(
            "The change was not saved: another program is using the project file "
            "{path}. Close it there and try again."
        )

    @property
    def WRITE_ERROR_FAILED(self) -> str:
        return _(
            "The change was not saved: the project file {path} could not be written. "
            "Check the disk and try again, or save the project somewhere else with "
            "{save_as}."
        )

    @property
    def PROJECT_UNREACHABLE(self) -> str:
        return _(
            "The project file {path} cannot be reached. Connect its drive again, then open the "
            "project again."
        )

    @property
    def WRITE_ERROR_CHANGED(self) -> str:
        return _(
            "The change was not saved: another editor has changed the project {path} "
            "since it was opened here. Open the project again to go on with its current "
            "state."
        )

    @property
    def WRITE_ERROR_KEY_NOT_STORED(self) -> str:
        return _(
            "The Tool Key the device has now could not be stored in the project {path}: during "
            "the download, another editor has removed the device, or changed its key and the "
            "project password. Undo this there. Otherwise the device can only be reached after "
            "a factory reset."
        )

    @property
    def PROJECT_READ_ONLY(self) -> str:
        return _(
            "The project file {path} is write-protected, so changes cannot be saved. "
            "To edit the project, save it somewhere else with {save_as}."
        )

    @property
    def LOCAL_COPY_OF(self) -> str:
        # Takes the place of {path} in the messages above.
        return _("{path} (the editor's local copy of it)")

    @property
    def LOCAL_COPY_KEPT(self) -> str:
        return _("The other version of the project is kept as {path}.")

    @property
    def LOCAL_COPY_DAMAGED(self) -> str:
        return _(
            "The editor's local copy of {home} is damaged, so the file on the network drive was "
            "opened. It may lack your last changes. The damaged copy is kept as {path}."
        )

    @property
    def LOCAL_COPY_ONLY(self) -> str:
        return _(
            "{home} cannot be reached. The editor's local copy was opened instead."
        )

    @property
    def LOCAL_COPY_STAYS(self) -> str:
        return _(
            "The editor cannot write to the folder {path}, so it can only work on a local "
            "copy of the project. Your changes stay in this copy until the folder can be "
            "written to. To save the project somewhere else, use {save_as}."
        )

    @property
    def LOCAL_COPY_NOT_WRITTEN(self) -> str:
        return _(
            "The project could not be written to {home}: {error}\n"
            "Your changes are kept in the editor's local copy. To try again, open the project "
            "and close it."
        )

    @property
    def LOCAL_COPY_CONFLICT(self) -> str:
        return _(
            "{home} was changed elsewhere while the project was open, so it was not "
            "overwritten. Your changes are kept in the editor's local copy. Open the project "
            "again to choose between the two versions."
        )

    @property
    def MANUFACTURER_HELP_ARCHIVE_MISSING(self) -> str:
        return _(
            "The imported product archive is missing. Import the product again to open its help."
        )

    @property
    def MANUFACTURER_HELP_FILE_MISSING(self) -> str:
        return _("The imported product data contains no manufacturer help file.")

    @property
    def MANUFACTURER_HELP_OPEN_FAILED(self) -> str:
        return _("Could not open the manufacturer help file.")

    @property
    def GIRA_GATEWAY_HIDE_ASSIGNED(self) -> str:
        return _("Hide assigned devices")

    @property
    def GIRA_GATEWAY_CONTINUOUS_BLINK(self) -> str:
        return _("Blink continuously")

    @property
    def GIRA_GATEWAY_FOUND(self) -> str:
        return _("Found ECGs")

    @property
    def GIRA_GATEWAY_NEW(self) -> str:
        return _("New ECGs")

    @property
    def GIRA_GATEWAY_DELETE_NAMES(self) -> str:
        return _("Delete ECG Names…")

    @property
    def GIRA_GATEWAY_DELETE_NAMES_CONFIRM(self) -> str:
        return _("Delete all ECG names?")

    @property
    def GIRA_GATEWAY_CREATE_ALL(self) -> str:
        return _("Create All")

    @property
    def GIRA_GATEWAY_RESET(self) -> str:
        return _("Reset Configuration…")

    @property
    def GIRA_GATEWAY_RESET_CONFIRM(self) -> str:
        return _("Reset all gateway settings and object associations?")

    @property
    def GIRA_GATEWAY_DELETE_CONFIRM(self) -> str:
        return _("Delete the selected item and its assignments?")

    @property
    def GIRA_GATEWAY_EXPORT_REPORT(self) -> str:
        return _("Export Gateway Report…")

    @property
    def GIRA_GATEWAY_IMPORT_EMERGENCY(self) -> str:
        return _(
            "The XML contains individual battery emergency lights. These will be removed on import."
        )

    @property
    def GIRA_GATEWAY_IMPORT_XML(self) -> str:
        return _("Import Gateway XML…")

    @property
    def GIRA_GATEWAY_EXPORT_XML(self) -> str:
        return _("Export Gateway XML…")

    @property
    def GIRA_GATEWAY_IMPORT_CONFIRM(self) -> str:
        return _(
            "Replace the gateway configuration and object associations with the selected XML file?"
        )

    @property
    def GIRA_GATEWAY_ACCELERATION(self) -> str:
        return _("Acceleration")

    @property
    def GIRA_GATEWAY_PARTIAL(self) -> str:
        return _("Partial commissioning")

    @property
    def GIRA_GATEWAY_STEP(self) -> str:
        return _("Step")

    @property
    def GIRA_GATEWAY_SAVE_BRIGHTNESS(self) -> str:
        return _("Save brightness")

    @property
    def GIRA_GATEWAY_SAVE_COLOUR(self) -> str:
        return _("Save color temperature")

    @property
    def E64_BUS_ACTIONS(self) -> dict[str, str]:
        return {
            "read": _("Read from Device"),
            "write": _("Write"),
            "test": _("Test"),
            "start": _("Start"),
            "stop": _("Stop"),
            "discover": _("Discover Inputs"),
            "identify": _("Blink"),
            "stop_identify": _("Stop Blinking"),
            "function": _("Function Test"),
            "duration": _("Duration Test"),
            "battery": _("Battery Test"),
            "read_calibration": _("Read Calibration"),
            "set_calibration": _("Set Calibration Level"),
            "save_calibration": _("Save Calibration"),
            "read_memory": _("Read Memory Byte"),
            "write_memory": _("Write Memory Byte"),
            "read_names": _("Read Names"),
            "write_names": _("Write Names"),
            "read_motion": _("Read Motion Diagnostics"),
            "inhibit": _("Inhibit Converters"),
            "replace": _("Replace ECGs…"),
            "restore": _("Restore Gateway…"),
        }

    @property
    def E64_SERVICE(self) -> str:
        return _("Service")

    @property
    def E64_CALIBRATION(self) -> str:
        return _("Calibration")

    @property
    def E64_MEMORY_BANK(self) -> str:
        return _("Memory Bank")

    @property
    def E64_LUX(self) -> str:
        return _("Measured Illuminance (lx)")

    @property
    def E64_MEMORY_LOCK(self) -> str:
        return _("Enable memory write lock")

    @property
    def E64_REPLACE_CONFIRM(self) -> str:
        return _(
            "Start automatic ECG replacement on this gateway? This changes the DALI assignments and cannot be undone in the project."
        )

    @property
    def E64_RESTORE_CONFIRM(self) -> str:
        return _(
            "Restore the saved physical inventory and configuration to this gateway and restart it? This overwrites its DALI state and cannot be undone in the project."
        )

    @property
    def E64_IMPORT_DESCRIPTIONS(self) -> str:
        return _("Import Descriptions…")

    @property
    def E64_EXPORT_DESCRIPTIONS(self) -> str:
        return _("Export Descriptions…")

    @property
    def E64_IMPORT_DESCRIPTIONS_CONFIRM(self) -> str:
        return _(
            "Replace the descriptions included in the file? You can undo this change."
        )

    @property
    def E64_CLEAR_DESCRIPTIONS(self) -> str:
        return _("Clear Descriptions")

    @property
    def E64_DESCRIPTION_TEXT_LOSS(self) -> str:
        return _("These descriptions cannot be preserved as TXT. Choose XML.")

    @property
    def E64_INSERT(self) -> str:
        return _("Insert Before")

    @property
    def E64_SORT_TIME(self) -> str:
        return _("Sort by Time")

    @property
    def E64_SORT_FUNCTION(self) -> str:
        return _("Sort by Function")

    @property
    def E64_CLEAR_COMMANDS(self) -> str:
        return _("Clear Actions")

    @property
    def E64_INPUT_TYPES(self) -> dict[int, str]:
        return {
            0: _("Generic sensor"),
            1: _("Push button"),
            2: _("Value input"),
            3: _("Motion sensor"),
            4: _("Brightness sensor"),
            6: _("Event sensor"),
            255: _("Unknown"),
        }

    @property
    def E64_CONVERTER_STATES(self) -> dict[int, str]:
        return {
            0: _("Unknown"),
            1: _("Normal"),
            2: _("Inhibit"),
            3: _("Fixed inhibit"),
            4: _("Rest"),
            5: _("Emergency"),
            6: _("Extended emergency"),
            7: _("Function test running"),
            8: _("Duration test running"),
        }

    @property
    def E64_EMERGENCY_STATUS(self) -> str:
        return _("Emergency Status")

    @property
    def E64_EMERGENCY_MODE(self) -> str:
        return _("Emergency Mode")

    @property
    def E64_EMERGENCY_FAILURE(self) -> str:
        return _("Emergency Failure")

    @property
    def E64_INPUT_INCOMPATIBLE(self) -> str:
        return _("The input types are not compatible.")

    @property
    def E64_INPUT_ASSIGNED(self) -> str:
        return _("This physical input is already assigned.")

    @property
    def E64_IMPORT_SLOT_CONFIRM(self) -> str:
        return _(
            "Replace the selected slot with the XML configuration? Other slots remain unchanged."
        )

    @property
    def E64_DESCRIPTIONS(self) -> str:
        return _("Descriptions")

    @property
    def E64_DESCRIPTIONS_HINT(self) -> str:
        return _("Edit several descriptions and apply them together in one undo step.")

    @property
    def E64_REPORT(self) -> str:
        return _("Diagnostic Report")

    @property
    def E64_READ_REPORT(self) -> str:
        return _("Read Report")

    @property
    def E64_NO_REPORT(self) -> str:
        return _(
            "Read the diagnostic report from the gateway to display its current counters and saved test results."
        )

    @property
    def E64_COUNT(self) -> str:
        return _("Count")

    @property
    def E64_ERRORS(self) -> str:
        return _("Errors")

    @property
    def E64_FAILURE_RATE(self) -> str:
        return _("Failure Rate")

    @property
    def E64_TOTAL_FAILURE_RATE(self) -> str:
        return _("Total Failure Rate")

    @property
    def E64_LAMPS(self) -> str:
        return _("Lamps")

    @property
    def E64_CONVERTERS(self) -> str:
        return _("Converters")

    @property
    def E64_DATE(self) -> str:
        return _("Date")

    @property
    def E64_RESULT(self) -> str:
        return _("Result")

    @property
    def E64_STATUS(self) -> str:
        return _("Status")

    @property
    def E64_DURATION(self) -> str:
        return _("Duration")

    @property
    def E64_BATTERY(self) -> str:
        return _("Battery")

    @property
    def E64_TEST(self) -> str:
        return _("Test")

    @property
    def E64_TEMPLATE_MEMBERS(self) -> str:
        return _("Template members")

    @property
    def E64_TEST_PENDING(self) -> str:
        return _("A test is pending.")

    @property
    def E64_ACTIONS(self) -> str:
        return _("Actions")

    @property
    def E64_ACTIVE(self) -> str:
        return _("Active")

    @property
    def E64_ADDRESS(self) -> str:
        return _("Address")

    @property
    def E64_ADD_COMMAND(self) -> str:
        return _("Add Command")

    @property
    def E64_ADD_TARGET(self) -> str:
        return _("Add Target…")

    @property
    def E64_ALL(self) -> str:
        return _("All")

    @property
    def E64_APPLY(self) -> str:
        return _("Apply")

    @property
    def E64_APPROXIMATE_PREVIEW(self) -> str:
        return _("Approximate preview")

    @property
    def E64_ASSIGNED_GROUPS_AND_ECGS(self) -> str:
        return _("Assigned Groups and ECGs…")

    @property
    def E64_BRIGHTNESS(self) -> str:
        return _("Brightness")

    @property
    def E64_CANCEL(self) -> str:
        return _("Cancel")

    @property
    def E64_COLOR(self) -> str:
        return _("Color")

    @property
    def E64_COLOR_TEMPERATURE(self) -> str:
        return _("Color Temperature")

    @property
    def E64_CONTROL_GEAR_AND_GROUPS(self) -> str:
        return _("Control Gear and Groups")

    @property
    def E64_COPY(self) -> str:
        return _("Copy")

    @property
    def E64_DELAY(self) -> str:
        return _("Delay")

    @property
    def E64_DESCRIPTION(self) -> str:
        return _("Description")

    @property
    def E64_DEVICE(self) -> str:
        return _("Device")

    @property
    def E64_ECG(self) -> str:
        return _("ECG")

    @property
    def E64_EFFECTS(self) -> str:
        return _("Effects")

    @property
    def E64_FADE_TIME(self) -> str:
        return _("Fade Time")

    @property
    def E64_FLAG(self) -> str:
        return _("Flag")

    @property
    def E64_FUNCTION(self) -> str:
        return _("Function")

    @property
    def E64_GENERAL_INPUTS(self) -> str:
        return _("General Inputs")

    @property
    def E64_GROUP(self) -> str:
        return _("Group")

    @property
    def E64_GROUPS(self) -> str:
        return _("Groups")

    @property
    def E64_INPUT_DEVICES(self) -> str:
        return _("Input Devices")

    @property
    def E64_INSTANCE(self) -> str:
        return _("Instance")

    @property
    def E64_KEEP_COLOR(self) -> str:
        return _("Keep Color")

    @property
    def E64_KEEP_VALUE(self) -> str:
        return _("Keep Value")

    @property
    def E64_KNX_SCENE(self) -> str:
        return _("KNX Scene")

    @property
    def E64_LONG_ADDRESS(self) -> str:
        return _("Long Address")

    @property
    def E64_LOOP(self) -> str:
        return _("Loop")

    @property
    def E64_MANUAL_OVERRIDE(self) -> str:
        return _("Manual override")

    @property
    def E64_MAX_BRIGHTNESS(self) -> str:
        return _("Max. Brightness")

    @property
    def E64_MIDNIGHT_RESET(self) -> str:
        return _("Midnight reset")

    @property
    def E64_MIN_BRIGHTNESS(self) -> str:
        return _("Min. Brightness")

    @property
    def E64_CALL_SCENE(self) -> str:
        return _("Call scene")

    @property
    def E64_CALL_EFFECT(self) -> str:
        return _("Call effect")

    @property
    def E64_START(self) -> str:
        return _("Start")

    @property
    def E64_CONTROLLED(self) -> str:
        return _("Controlled by effect object")

    @property
    def E64_MODE(self) -> str:
        return _("Mode")

    @property
    def E64_MOTION_BRIGHTNESS(self) -> str:
        return _("Motion / Brightness")

    @property
    def E64_NO_ENTRIES(self) -> str:
        return _("No entries")

    @property
    def E64_OFF(self) -> str:
        return _("Off")

    @property
    def E64_PHYSICAL_DEVICES_WITHOUT_A_UNIQUE_ASSIGNMENT(self) -> str:
        return _("Physical Devices Without a Unique Assignment")

    @property
    def E64_PHYSICAL_INPUTS(self) -> str:
        return _("Physical Inputs")

    @property
    def E64_PUSH_BUTTONS(self) -> str:
        return _("Push-Buttons")

    @property
    def E64_REMOVE(self) -> str:
        return _("Remove")

    @property
    def E64_SCENES(self) -> str:
        return _("Scenes")

    @property
    def E64_SEARCH(self) -> str:
        return _("Search")

    @property
    def E64_SHORT_ADDRESS(self) -> str:
        return _("Short Address")

    @property
    def E64_SINGLE_ECG(self) -> str:
        return _("Single ECG")

    @property
    def E64_SWITCH_ON_LIMIT(self) -> str:
        return _("Switch-on Limit")

    @property
    def E64_TARGET(self) -> str:
        return _("Target")

    @property
    def E64_TIME(self) -> str:
        return _("Time")

    @property
    def E64_TIME_CONTROL(self) -> str:
        return _("Time Control")

    @property
    def E64_TYPE(self) -> str:
        return _("Type")

    @property
    def E64_UNASSIGNED(self) -> str:
        return _("Unassigned")

    @property
    def E64_VALUE(self) -> str:
        return _("Value")

    @property
    def E64_WHITE(self) -> str:
        return _("White")

    @property
    def E64_IMPORT_TITLE(self) -> str:
        return _("Import DCA Configuration")

    @property
    def E64_HISTORY_EDIT(self) -> str:
        return _("Edit DCA configuration")

    @property
    def E64_HISTORY_IMPORT(self) -> str:
        return _("Import DCA configuration")

    @property
    def E64_INVALID_CONFIGURATION(self) -> str:
        return _("Invalid DCA configuration.")

    @property
    def E64_INCOMPLETE_CONFIGURATION(self) -> str:
        return _("Expected a complete DCA device configuration.")

    @property
    def E64_CONFIGURATION_CHANGED(self) -> str:
        return _("DALI project data changed. Reopen the selection and try again.")

    @property
    def E64_INVALID_SELECTION(self) -> str:
        return _("The selected DCA item is unavailable. Reopen the selection.")

    @property
    def E64_INVALID_VALUE(self) -> str:
        return _("Invalid value.")

    @property
    def E64_INVALID_COLOR(self) -> str:
        return _("Invalid or unsupported color value.")

    @property
    def E64_UNSUPPORTED_OPERATION(self) -> str:
        return _("This DCA operation is not supported.")

    @property
    def E64_NUMBER_RANGE(self) -> str:
        return _("Expected {minimum}-{maximum}.")

    @property
    def E64_TIME_FORMAT(self) -> str:
        return _("Expected HH:MM.")

    @property
    def E64_WEEKDAYS_FORMAT(self) -> str:
        return _("Select seven weekdays.")

    @property
    def E64_DUPLICATE_TARGET(self) -> str:
        return _("The target already belongs to the scene.")

    @property
    def E64_COMMAND_LIMIT(self) -> str:
        return _("At most 300 time control commands are supported.")

    @property
    def E64_EFFECT_LIMIT(self) -> str:
        return _("At most 500 effect steps are supported.")

    @property
    def E64_DESCRIPTION_LIMIT(self) -> str:
        return _("Descriptions can contain at most {maximum} characters.")

    @property
    def E64_WEEKDAYS(self) -> dict[str, str]:
        return {
            "0": _("Mo"),
            "1": _("Tu"),
            "2": _("We"),
            "3": _("Th"),
            "4": _("Fr"),
            "5": _("Sa"),
            "6": _("Su"),
        }

    @property
    def E64_DCA_DETAILS(self) -> str:
        return _("DCA Details")

    @property
    def E64_IMPORT_XML(self) -> str:
        return _("Import DCA XML…")

    @property
    def E64_EXPORT_XML(self) -> str:
        return _("Export DCA XML…")

    @property
    def E64_IMPORT_CONFIRM(self) -> str:
        return _(
            "Replace the DCA configuration of {device} with the selected XML file?"
        )

    @property
    def E64_PROGRAM(self) -> str:
        return _("Program DCA State…")

    @property
    def E64_PROGRAM_CONFIRM(self) -> str:
        return _(
            "Program {device}? Its DALI configuration is replaced with the one saved in the project."
        )

    @property
    def E64_PROGRAM_CHANGED(self) -> str:
        return _(
            "The project changed while the question was open. Nothing was programmed. Please try again."
        )

    @property
    def E64_IMPORTED(self) -> str:
        return _("DCA configuration imported.")

    @property
    def E64_EXPORTED(self) -> str:
        return _("DCA configuration exported.")

    @property
    def MDT_FIRMWARE_READ(self) -> str:
        return _("Read Firmware Version")

    @property
    def MDT_FIRMWARE_IMPORT(self) -> str:
        return _("Import Firmware Catalog (.etsapp/.zip)…")

    @property
    def MDT_FIRMWARE_INSTALLED(self) -> str:
        return _("Installed Version")

    @property
    def MDT_FIRMWARE_COMPATIBLE(self) -> str:
        return _("Latest Compatible Version")

    @property
    def MDT_FIRMWARE_UNDETERMINED(self) -> str:
        return _("Not determined")

    @property
    def MDT_FIRMWARE_READ_AT(self) -> str:
        return _("Read At")

    @property
    def MDT_FIRMWARE_CATALOG(self) -> str:
        return _("Catalog: {source} (latest entry: {date}).")

    @property
    def MDT_FIRMWARE_FIELDS(self) -> dict[str, str]:
        return {
            "hardware_key": _("Hardware/Software Key"),
            "version_code": _("Bootloader Version Code"),
            "max_telegram_length": _("Firmware Telegram Limit (Bytes)"),
            "filename": _("Compatible Firmware File"),
            "modified": _("Catalog File Modified"),
            "crc_type_code": _("CRC Type Code"),
            "encryption_type_code": _("Firmware Encryption Type Code"),
            "bsl_info_hex": _("Bootloader Information (Raw)"),
            "version_property_hex": _("Version Property (Raw)"),
        }

    @property
    def MDT_FIRMWARE_CODES_HELP(self) -> str:
        return _(
            "Bootloader version, CRC and encryption are reported as numeric codes. They do not describe KNX Secure."
        )

    @property
    def MDT_FIRMWARE_HELP(self) -> str:
        return _(
            "Compares the device's hardware/software identity with this catalog. Does not install firmware. Catalog import: MDT Firmware Update .etsapp or Firmware.zip."
        )

    @property
    def MDT_FIRMWARE_OTHER_PRODUCT(self) -> str:
        return _(
            "Another product answered: the device reports {reported}, the project has {product}. Check the individual address and the product."
        )

    @property
    def MDT_FIRMWARE_STATUS(self) -> dict[str, str]:
        return {
            "hardware_identity_not_read": _(
                "Hardware/software identity could not be determined. Read the device to check compatibility."
            ),
            "no_compatible_release": _("No compatible firmware in this catalog."),
            "installed_version_unknown": _(
                "Installed version could not be determined."
            ),
            "update_available": _(
                "A newer compatible version is available in this catalog."
            ),
            "up_to_date": _("Up to date with this catalog."),
            "newer_than_catalog": _(
                "Newer than this catalog (installed {installed}, catalog {catalog}); the catalog may be outdated."
            ),
        }

    @property
    def MDT_FIRMWARE_NOT_MDT(self) -> str:
        return _("This is not an MDT device.")

    @property
    def MDT_FIRMWARE_OTHER_MANUFACTURER(self) -> str:
        return _("The device at this address is not from MDT.")

    @property
    def MDT_FIRMWARE_DEVICE_CHANGED(self) -> str:
        return _("The device was changed while it was read. Please read it again.")

    @property
    def MDT_FIRMWARE_IDENTITY_PROBLEMS(self) -> dict[str, str]:
        return {
            "unavailable": _(
                "This device does not provide its hardware/software identity."
            ),
            "invalid": _(
                "The device answered with an invalid hardware/software identity."
            ),
            "unanswered": _(
                "The device stopped answering before its hardware/software identity was read. Please read it again."
            ),
        }

    @property
    def MDT_FIRMWARE_CATALOG_DAMAGED(self) -> str:
        return _(
            "The firmware catalog stored in the project is damaged. The editor's own is used until one is imported again."
        )

    @property
    def MDT_FIRMWARE_CATALOG_INVALID(self) -> str:
        return _(
            "This file contains no valid firmware catalog. Choose the MDT Firmware Update .etsapp or Firmware.zip."
        )

    @property
    def MDT_READ_SYMBOLS(self) -> str:
        return _("Read Symbols from Device")

    @property
    def MDT_READ_SYMBOLS_BUTTON(self) -> str:
        return _("Read Symbols from Device…")

    @property
    def MDT_READ_SYMBOLS_CONFIRM(self) -> str:
        return _(
            "Read all symbols from {address}? This takes about 2:30 minutes. The images will be saved in this project; the device stays unchanged."
        )

    @property
    def MDT_READ_SYMBOLS_HELP(self) -> str:
        return _(
            "Reads the device's images into this project. Reading takes about 2:30 minutes. Undo restores the previous symbols; the device is unchanged."
        )

    @property
    def MDT_ADD_DEFAULT_LIBRARY(self) -> str:
        return _("Import from .etsapp…")

    @property
    def MDT_ADD_DEFAULT_LIBRARY_HELP(self) -> str:
        return _(
            "Choose the MDT .etsapp file. Only symbol resources are added; custom symbols and library selections stay unchanged."
        )

    @property
    def MDT_MANAGE_LIBRARY(self) -> str:
        return _("Manage Symbol Library")

    @property
    def MDT_LOAD_DEFAULTS(self) -> str:
        return _("Load Default Symbols")

    @property
    def MDT_LOAD_FIRST_LIBRARY(self) -> str:
        return _("Load Defaults (1st Generation)")

    @property
    def MDT_LOAD_SECOND_LIBRARY(self) -> str:
        return _("Load Defaults (2nd Generation)")

    @property
    def MDT_IMPORT_LIBRARY(self) -> str:
        return _("Import Symbol Library…")

    @property
    def MDT_EXPORT_LIBRARY(self) -> str:
        return _("Export Symbol Library…")

    @property
    def MDT_INVERT_LIBRARY(self) -> str:
        return _("Invert imported library")

    @property
    def MDT_INCLUDE_DEFAULTS(self) -> str:
        return _("Include default symbols when programming")

    @property
    def MDT_SYNCHRONIZE_SYMBOLS(self) -> str:
        return _("Synchronize Symbols")

    @property
    def MDT_LIBRARY_HELP(self) -> str:
        return _(
            "Loading defaults replaces all custom symbols in the project. Undo restores them. Program with defaults included to transfer the entire library."
        )

    @property
    def MDT_ZIP_HELP(self) -> str:
        return _(
            "ZIP: Symbol_{first}.bmp through Symbol_{last}.bmp at the archive root, each 64 x 64 pixels. Import replaces all editable symbols; export saves their black-and-white device pixels."
        )

    @property
    def MDT_SYNC_HELP(self) -> str:
        return _(
            "Compare only reads checksums. Synchronize also refreshes Smart device checksums, without changing pixels or the project."
        )

    @property
    def MDT_PROGRAM_ALL_CONFIRM(self) -> str:
        return _(
            "Write the entire symbol library, including defaults, to this device and restart it?"
        )

    @property
    def MDT_LIBRARY_MISSING(self) -> str:
        return _("The complete default library is not attached to this project.")

    @property
    def MDT_IMPORT_STALE(self) -> str:
        return _(
            "The project changed while choosing the library. Please import it again."
        )

    @property
    def MDT_SYMBOL_IMPORT_HINT(self) -> str:
        return _("Import: PNG/BMP, exactly 64 x 64 pixels, or MDT .data.")

    @property
    def MDT_SYMBOL_FORMAT_DETAILS(self) -> str:
        return _("Format Details")

    @property
    def MDT_SYMBOL_IMAGE_HELP(self) -> str:
        return _(
            "Images are not resized. Use black and white with a solid white background. "
            "Transparency is ignored."
        )

    @property
    def MDT_SYMBOL_COLOR_HELP(self) -> str:
        return _(
            "Colors are converted to the average of red, green and blue. Values below "
            "128 appear black on the device; 128 and above appear white."
        )

    @property
    def MDT_SYMBOL_DATA_HELP(self) -> str:
        return _("MDT .data contains one symbol: 514 bytes including a valid checksum.")

    @property
    def MDT_SYMBOL_EXPORT_HELP(self) -> str:
        return _(
            "Export saves the selected symbol as a 64 x 64 PNG. Imported grayscale "
            "values are preserved."
        )

    @property
    def MDT_SYMBOL_IMPORT_PROJECT_HELP(self) -> str:
        return _(
            "Import replaces only the selected symbol in the project. To transfer it "
            "to the device, use {button}."
        )

    @property
    def MDT_SYMBOL_ROLES(self) -> dict[str, str]:
        return {
            "special": _("Special Symbol"),
            "automatic": _("Mode: Automatic"),
            "comfort": _("Mode: Comfort"),
            "standby": _("Mode: Standby"),
            "night": _("Mode: Night"),
            "frost_protection": _("Mode: Frost Protection"),
            "heat_protection": _("Mode: Heat Protection"),
            "temperature": _("Temperature"),
            "cooling": _("Cooling"),
            "heating": _("Heating"),
        }

    @property
    def MDT_SYMBOL_GROUPS(self) -> dict[str, str]:
        return {
            "functional": _("Functionally Linked Symbols"),
            "normal": _("Normal Symbols"),
        }

    @property
    def MDT_SYMBOL_PROTECTED(self) -> str:
        return _("This symbol is fixed and cannot be changed.")

    @property
    def MDT_SYMBOL_UNAVAILABLE(self) -> str:
        return _("No symbol preview is available in this project.")

    @property
    def MDT_STATUS_DAY(self) -> str:
        return _("Standby Page (Day)")

    @property
    def MDT_STATUS_NIGHT(self) -> str:
        return _("Standby Page (Night)")

    @property
    def MDT_RESTORE_SYMBOL(self) -> str:
        return _("Restore Default Symbol")

    @property
    def MDT_DEFAULT_VALUE(self) -> str:
        return _("Default")

    @property
    def MDT_NO_PAGES(self) -> str:
        return _(
            "Select the device type and enable a page in Parameters to edit its layout."
        )

    @property
    def MDT_UNSAVED_PAGES(self) -> str:
        return _(
            "Not saved yet: {pages}. These changes are lost when the project or the editor is closed."
        )

    @property
    def MDT_PAGE_CHANGED(self) -> str:
        return _(
            "The stored page was changed meanwhile. Overwrite it with your changes, or discard them to see it."
        )

    @property
    def MDT_OVERWRITE_PAGE(self) -> str:
        return _("Overwrite Stored Page")

    @property
    def MDT_DISCARD_PAGE(self) -> str:
        return _("Discard Changes")

    @property
    def MDT_PROGRAM_SYMBOLS(self) -> str:
        return _("Program Symbols…")

    @property
    def MDT_COMPARE_SYMBOLS(self) -> str:
        return _("Compare Symbols with Device")

    @property
    def MDT_PROGRAM_CONFIRM(self) -> str:
        return _("Write the custom symbols to this device and restart it?")

    @property
    def MDT_LAYOUT_FIELDS(self) -> dict[str, str]:
        return {
            "page": _("Page"),
            "tile": _("Tile"),
            "color": _("Color"),
            "transparency": _("Transparency"),
        }

    @property
    def MDT_SYMBOL(self) -> str:
        return _("Symbol")

    @property
    def MDT_NEW_LIBRARY(self) -> str:
        return _("Use the newer symbol library")

    @property
    def MDT_IMPORT_SYMBOL(self) -> str:
        return _("Import Symbol…")

    @property
    def MDT_EXPORT_SYMBOL(self) -> str:
        return _("Export Symbol…")

    @property
    def MDT_DRAW_SYMBOL(self) -> str:
        return _("Draw pixels")

    @property
    def MDT_DEFAULT_SYMBOL(self) -> str:
        return _("No custom symbol is stored in this slot.")

    @property
    def PLUGIN_ORIGINAL_FIELDS(self) -> dict[str, str]:
        return {
            "database": _("Database"),
            "database_version": _("Database Version"),
            "product_type": _("Product Type"),
            "database_code": _("Database Code"),
            "metadata_verified": _("Metadata Verified"),
        }

    @property
    def PLUGIN_INTERNAL_VALUES(self) -> str:
        return _("Internal Values")

    @property
    def PLUGIN_NATIVE_IMPORT(self) -> str:
        return _("Import Plugin Configuration…")

    @property
    def PLUGIN_NATIVE_EXPORT(self) -> str:
        return _("Export Plugin Configuration…")

    @property
    def PLUGIN_NATIVE_SETUP(self) -> str:
        return _("Set Up Plugin")

    @property
    def PLUGIN_NATIVE_SETUP_HINT(self) -> str:
        return _("Create a new configuration with the default settings.")

    @property
    def PLUGIN_NATIVE_CONFIG_HINT(self) -> str:
        return _(
            "Save the configuration to a JSON file of this editor, or load it from one."
        )

    @property
    def PLUGIN_NATIVE_LOST_LINKS(self) -> str:
        return _("The change removed these group address links:")

    def PARAMETER_REMOVED_LINKS(self, count: int) -> str:
        return _.plural(
            "The change removed {count} group address link. Undo brings it back.",
            "The change removed {count} group address links. Undo brings them back.",
            count,
        )

    @property
    def PARAMETER_REMOVED_LINKS_MORE(self) -> str:
        return _("+ {count} more")

    @property
    def PANEL_DEVICE(self) -> str:
        return _("Device")

    @property
    def PANEL_MANUFACTURER(self) -> str:
        return _("Manufacturer")

    @property
    def PANEL_COMMENT(self) -> str:
        return _("Comment")

    @property
    def PANEL_AREA(self) -> str:
        return _("Area")

    @property
    def PANEL_LINE(self) -> str:
        return _("Line")

    @property
    def PANEL_SEGMENT(self) -> str:
        return _("Segment")

    @property
    def PANEL_BACKBONE(self) -> str:
        return _("Backbone")

    @property
    def NETWORK_LATENCY(self) -> str:
        return _("Network Latency")

    @property
    def LATENCY_LAN(self) -> str:
        return _("LAN (< 400ms)")

    @property
    def LATENCY_WLAN(self) -> str:
        return _("WLAN (< 1s)")

    @property
    def LATENCY_WAN(self) -> str:
        return _("WAN (< 2s)")

    @property
    def LATENCY_MOBILE(self) -> str:
        return _("Mobile (< 4s)")

    @property
    def LATENCY_SATELLITE(self) -> str:
        return _("Satellite (< 8s)")

    @property
    def LATENCY_INVALID(self) -> str:
        return _(
            "The network latency must be a number of milliseconds from 1 to 65535."
        )

    @property
    def MULTICAST_ADDRESS(self) -> str:
        return _("Multicast Address")

    @property
    def MULTICAST_ADDRESS_INVALID(self) -> str:
        return _("Enter a multicast address from 224.0.0.0 to 239.255.255.255.")

    @property
    def BUS_CONNECTION(self) -> str:
        return _("Bus Connection")

    @property
    def BUS_CONNECTION_AUTOMATIC(self) -> str:
        return _("Automatic")

    @property
    def MEDIUM(self) -> str:
        return _("Medium")

    @property
    def DOMAIN_ADDRESS(self) -> str:
        return _("Domain Address")

    @property
    def SEGMENT_NAME(self) -> str:
        # The name a sub-segment without one is shown with ("TP segment").
        return _("{medium} segment")

    @property
    def MEDIUM_ERROR_SEGMENT_HAS_DEVICES(self) -> str:
        return _("The medium of a segment can only change while it holds no device.")

    @property
    def MEDIUM_ERROR_COUPLER_BELOW(self) -> str:
        return _(
            "As long as a coupler exists at a sub line or sub segment, a change of the"
            " medium type is not possible."
        )

    @property
    def MEDIUM_ERROR_MAIN_LINE_RF(self) -> str:
        return _("A main line of a project cannot have medium type RF.")

    @property
    def MEDIUM_ERROR_BACKBONE_IP_OR_TP(self) -> str:
        return _(
            "The operation could not be executed, because as medium type of the backbone"
            " only IP and TP are allowed."
        )

    @property
    def MEDIUM_ERROR_SUB_SEGMENT_IP_OR_PL(self) -> str:
        return _("A sub-segment of KNX medium type IP or PL is not allowed.")

    @property
    def MEDIUM_ERROR_SUB_SEGMENT_IOT(self) -> str:
        return _(
            "The medium type of the segment '{segment}' cannot be changed to IoT,"
            " because its parent line '{line}' is not of medium type IP."
        )

    @property
    def MEDIUM_ERROR_MAIN_LINE_PL_BELOW(self) -> str:
        return _(
            "The medium type of the main line '{line}' can no longer be changed to PL,"
            " because it already contains lines or segments that are not allowed in PL"
            " main lines."
        )

    @property
    def MEDIUM_ERROR_MAIN_LINE_IOT_BACKBONE(self) -> str:
        return _(
            "The medium type of the main line '{line}' cannot be changed to IoT, because"
            " the backbone line '{backbone}' is not of medium type IP."
        )

    @property
    def MEDIUM_ERROR_MAIN_LINE_IOT_BELOW(self) -> str:
        return _(
            "The medium type of the main line '{line}' can no longer be changed to IoT,"
            " because it already contains lines or segments that are not allowed in IoT"
            " main lines."
        )

    @property
    def MEDIUM_ERROR_IOT_BELOW(self) -> str:
        return _(
            "The medium type of the line '{line}' cannot be changed, because it already"
            " contains lines or segments that require an IoT or IP main line."
        )

    @property
    def MEDIUM_ERROR_RF_NO_SUB_SEGMENTS(self) -> str:
        return _(
            "A sub-segment is not allowed below a main segment of KNX medium type RF."
        )

    @property
    def MEDIUM_ERROR_PL_NO_SUB_SEGMENTS(self) -> str:
        return _(
            "A sub-segment is not allowed below a main segment of KNX medium type PL."
        )

    @property
    def MEDIUM_ERROR_IOT_NO_SUB_SEGMENTS(self) -> str:
        return _(
            "A sub-segment of KNX medium type IoT is not allowed below a main segment of"
            " the same type."
        )

    @property
    def MEDIUM_ERROR_RF_MAIN_LINE(self) -> str:
        return _(
            "The operation could not be executed, because a RF main line '{line}'"
            " requires all other lines in the area to be RF lines as well."
        )

    @property
    def MEDIUM_ERROR_PL_MAIN_LINE(self) -> str:
        return _(
            "The operation could not be executed, because a PL main line '{line}'"
            " requires all other lines in the area to be PL lines as well."
        )

    @property
    def MEDIUM_ERROR_IOT_MAIN_LINE(self) -> str:
        return _(
            "The operation could not be executed, because a IoT main line '{line}'"
            " requires all other lines in the area to be IoT lines as well."
        )

    @property
    def MEDIUM_ERROR_SUB_LINE_IOT(self) -> str:
        return _(
            "The medium type of the line '{line}' cannot be changed to IoT, because its"
            " main line '{main}' is not of medium type IP."
        )

    @property
    def MEDIUM_ERROR_SUB_LINE_IOT_BELOW(self) -> str:
        return _(
            "The medium type of the line '{line}' can no longer be changed to IoT,"
            " because it already contains segments that are not allowed in IoT lines."
        )

    @property
    def MEDIUM_ERROR_IP_BACKBONE_ROUTERS(self) -> str:
        return _(
            "The operation could not be executed, because the line is the IP backbone"
            " line and the project contains KNXnet/IP routers. KNXnet/IP routers require"
            " an IP backbone line."
        )

    @property
    def MEDIUM_ERROR_IP_MAIN_LINE_ROUTERS(self) -> str:
        return _(
            "The operation could not be executed, because the line is the IP main line"
            " and the project contains KNXnet/IP routers. KNXnet/IP routers require an"
            " IP main line."
        )

    @property
    def MEDIUM_ERROR_IP_BACKBONE_IP_LINES(self) -> str:
        return _(
            "The operation could not be executed, because the line is the IP backbone"
            " line and the project contains IoT or IP lines."
        )

    @property
    def MEDIUM_ERROR_IP_NEEDS_IP_MAIN_LINE(self) -> str:
        return _(
            "The operation could not be executed, because the medium type of the line"
            " can only be set to IP if an IP main line exists."
        )

    @property
    def MEDIUM_ERROR_IP_NEEDS_IP_BACKBONE(self) -> str:
        return _(
            "The operation could not be executed, because the medium type of the line"
            " can only be set to IP if an IP backbone line exists."
        )

    @property
    def MEDIUM_ERROR_BELOW_TP(self) -> str:
        return _(
            "The operation could not be executed, because below a TP main segment only"
            " segments of KNX medium type TP, RF or PL can exist."
        )

    @property
    def MEDIUM_ERROR_BELOW_IP(self) -> str:
        return _(
            "Below a main segment of KNX medium type IP only segments of medium type TP"
            " or RF can exist."
        )

    @property
    def MEDIUM_ERROR_PL_SUB_SEGMENT(self) -> str:
        return _(
            "A sub-segment of KNX medium type PL is not allowed below a main segment."
        )

    @property
    def MEDIUM_ERROR_TOO_MANY_SEGMENTS(self) -> str:
        return _("The maximum number of segments has been reached.")

    @property
    def MEDIUM_ERROR_IP_ROUTER_BACKBONE(self) -> str:
        return _("An IP router requires an IP backbone line.")

    @property
    def MEDIUM_ERROR_COUPLER_MAIN_LINE(self) -> str:
        return _(
            "The operation could not be executed, because a coupler needs a main line."
        )

    @property
    def MEDIUM_ERROR_AREA_COUPLER_BACKBONE(self) -> str:
        return _(
            "The operation could not be executed, because an area coupler requires a "
            "backbone line."
        )

    @property
    def MEDIUM_ERROR_COUPLER_MAIN_LINE_MEDIUM(self) -> str:
        return _(
            "The operation could not be executed, because this coupler needs a main line "
            "with the medium type '{medium}' ."
        )

    @property
    def MEDIUM_ERROR_ONE_WORLD_COUPLER(self) -> str:
        return _(
            "The operation could not be executed, because only one IP router is allowed "
            "as a world coupler."
        )

    @property
    def MEDIUM_ERROR_WORLD_COUPLER_IP_ROUTER(self) -> str:
        return _(
            "The operation could not be executed, because only IP router area allowed as "
            "a world coupler."
        )

    @property
    def MEDIUM_ERROR_WORLD_COUPLER_PRESENT(self) -> str:
        return _(
            "The backbone line contains a world coupler. It is not possible to use an IP "
            "router below another IP router."
        )

    @property
    def MEDIUM_ERROR_WORLD_COUPLER_IP_ROUTERS(self) -> str:
        return _(
            "It is not possible to use a world coupler, when there are already IP routers"
            " in the project."
        )

    @property
    def MEDIUM_ERROR_WORLD_COUPLER_TP_BACKBONE(self) -> str:
        return _(
            "A world coupler can only be used, when the medium type of the backbone is "
            "TP."
        )

    @property
    def MEDIUM_ERROR_COUPLER_NO_SEGMENTS(self) -> str:
        return _(
            "The coupler does not support segment coupling, so the sub-segment must be of"
            " the same KNX medium type as the main segment."
        )

    @property
    def MEDIUM_ERROR_COUPLER_MEDIA_ABOVE(self) -> str:
        return _(
            "The operation could not be executed, because this device couples medium "
            "'{above}' (above) to medium '{below}' (below), but the segment above is "
            "'{segment}'."
        )

    @property
    def MEDIUM_ERROR_COUPLER_SEGMENTS_FULL(self) -> str:
        return _(
            "The operation could not be executed, because medium type of coupler device "
            "matches only sub segment, but maximum amount of segments reached."
        )

    @property
    def MEDIUM_ERROR_COUPLER_MEDIA_BELOW(self) -> str:
        return _(
            "The operation could not be executed, because this device couples medium "
            "'{above}' (above) to medium '{below}' (below), but the medium type of the "
            "lower segment is '{segment}'."
        )

    @property
    def MEDIUM_ERROR_DOMAIN_INVALID(self) -> str:
        return _("The given domain address is invalid.")

    @property
    def MEDIUM_ERROR_PL_DOMAIN_RANGE(self) -> str:
        return _("Domain address is not valid! Valid values are 1 to 255.")

    @property
    def MEDIUM_ERROR_RF_DOMAIN_MINIMUM(self) -> str:
        return _(
            "DomainAddress of mediumType 'RF' is lower than the minimum value of "
            "0001:00000000."
        )

    @property
    def MEDIUM_ERROR_DOMAIN_MAXIMUM(self) -> str:
        return _(
            "DomainAddress of medium type '{medium}' exceeds the maximum valid value of "
            "{maximum}"
        )

    @property
    def MEDIUM_ERROR_RF_SUB_LINE_DOMAIN(self) -> str:
        return _(
            "DomainAddress of RF sublines must be equal to DomainAdress of main line."
        )

    @property
    def MEDIUM_ERROR_IOT_SUB_LINE_DOMAIN(self) -> str:
        return _(
            "Domain Address of IoT sublines must be equal to Domain Address of main line."
        )

    @property
    def MEDIUM_ERROR_RF_DOMAIN_UNIQUE(self) -> str:
        return _("Each line in a project must have a unique domain address.")

    @property
    def DOMAIN_ADDRESS_GENERATE(self) -> str:
        return _("Generate New")

    @property
    def MEDIUM_ERROR_MAIN_SEGMENT(self) -> str:
        return _("The main segment cannot be deleted.")

    @property
    def MEDIUM_ERROR_MAIN_SEGMENT_MOVE(self) -> str:
        return _("The main segment cannot be moved.")

    @property
    def MEDIUM_ERROR_TOO_MANY_LINES(self) -> str:
        return _("The maximum number of lines has been reached.")

    @property
    def MEDIUM_ERROR_LINE_IN_AREA(self) -> str:
        return _("The line is already assigned to an area.")

    @property
    def MEDIUM_ERROR_MAIN_LINE_MOVE(self) -> str:
        return _("The main line cannot be moved.")

    @property
    def MEDIUM_ERROR_DEVICE_LINE(self) -> str:
        return _("Device '{device}' is incompatible with line's medium type.")

    @property
    def MEDIUM_ERROR_DEVICE_SEGMENT(self) -> str:
        return _("Device '{device}' is incompatible with segment's medium type.")

    @property
    def TOPOLOGY_ADDRESS_INVALID(self) -> str:
        return _("The address is a number from 0 to 15.")

    @property
    def TOPOLOGY_ADDRESS_IN_USE(self) -> str:
        return _("Address {address} is already in use.")

    @property
    def ADDRESS_NO_LINE(self) -> str:
        # {line}: the area and line of an individual address, e.g. 1.7
        return _("The project has no line {line}.")

    @property
    def HISTORY_EV_SET_AREA_DESCRIPTION(self) -> str:
        return _("Set area description")

    @property
    def HISTORY_EV_SET_LINE_DESCRIPTION(self) -> str:
        return _("Set line description")

    @property
    def HISTORY_EV_SET_AREA_ADDRESS(self) -> str:
        return _("Set area address")

    @property
    def HISTORY_EV_SET_LINE_ADDRESS(self) -> str:
        return _("Set line address")

    @property
    def PANEL_MAIN_GROUP(self) -> str:
        return _("Main Group")

    @property
    def PANEL_MIDDLE_GROUP(self) -> str:
        return _("Middle Group")

    @property
    def PANEL_GROUP_RANGE(self) -> str:
        return _("Group Range")

    @property
    def PANEL_GROUP_ADDRESS(self) -> str:
        return _("Group Address")

    @property
    def PANEL_FUNCTION(self) -> str:
        return _("Function")

    @property
    def PANEL_TRADE(self) -> str:
        return _("Trade")

    @property
    def GROUP_MAIN_NUMBER_INVALID(self) -> str:
        return _("The main group is a number from 0 to 31.")

    @property
    def GROUP_MIDDLE_NUMBER_INVALID(self) -> str:
        return _("The middle group is a number from 0 to 7.")

    @property
    def HISTORY_EV_SET_GA_DESCRIPTION(self) -> str:
        return _("Set group address description")

    @property
    def HISTORY_EV_SET_GROUP_RANGE_DESCRIPTION(self) -> str:
        return _("Set group range description")

    @property
    def HISTORY_EV_SET_GROUP_RANGE_ADDRESS(self) -> str:
        return _("Set group range address")

    @property
    def HISTORY_EV_MOVE_GROUP_RANGE(self) -> str:
        return _("Move middle group")

    @property
    def HISTORY_EV_MOVE_LINE(self) -> str:
        return _("Move line")

    @property
    def HISTORY_EV_MOVE_SEGMENT(self) -> str:
        return _("Move segment")

    @property
    def HISTORY_EV_MOVE_FUNCTION(self) -> str:
        return _("Move function")

    @property
    def GA_MOVE_NO_FREE(self) -> str:
        return _("The group has no free group address.")

    @property
    def GROUP_MOVE_NO_FREE(self) -> str:
        return _("The main group has no free middle group.")

    @property
    def GROUP_MOVE_NO_ROOM(self) -> str:
        return _("The group range does not fit there.")

    @property
    def GROUP_MOVE_INTO_ITSELF(self) -> str:
        return _("A group range cannot go into itself or a range in it.")

    @property
    def GROUP_MOVE_ADDRESS_TAKEN(self) -> str:
        return _("A group address of the range is already in use there.")

    @property
    def GROUP_NUMBER_RESERVED(self) -> str:
        return _(
            "Group address {address} would become {reserved}, which is not valid. "
            "Give it another number first."
        )

    @property
    def COMMENT_INSTALLATION_HINTS(self) -> str:
        return _("Installation Hints")

    @property
    def COMMENT_NOTHING_SELECTED(self) -> str:
        return _("Select an element in a tree to see its comment.")

    @property
    def PANEL_TOPOLOGY(self) -> str:
        return _("Topology")

    def DRAG_DEVICES(self, count: int) -> str:
        return _.plural(
            "{count} device",
            "{count} devices",
            count,
        )

    @property
    def PASTE_TITLE(self) -> str:
        return _("Paste Special")

    @property
    def CONTEXT_COPY(self) -> str:
        return _("Copy")

    @property
    def CONTEXT_CUT(self) -> str:
        return _("Cut")

    @property
    def PASTE_CANNOT_MOVE(self) -> str:
        return _("What was cut cannot be moved there.")

    @property
    def CONTEXT_PASTE(self) -> str:
        return _("Paste")

    @property
    def CONTEXT_PASTE_SPECIAL(self) -> str:
        return _("Paste Special…")

    @property
    def PASTE_COUNT(self) -> str:
        return _("Number of Items")

    @property
    def PASTE_GA_DONT_COPY(self) -> str:
        return _("Don't copy")

    @property
    def PASTE_GA_KEEP(self) -> str:
        return _("Keep")

    @property
    def PASTE_GA_NEW_MIDDLE(self) -> str:
        return _("Create new group address in middle group")

    @property
    def PASTE_GA_NEW_MAIN(self) -> str:
        return _("Create new group address in main group")

    @property
    def PASTE_GA_NEW_RANGE(self) -> str:
        return _("Create new group address in group range")

    @property
    def PASTE_GENERATE(self) -> str:
        return _("Generate Address")

    @property
    def PASTE_FILL_UP(self) -> str:
        return _("Fill up (use first free)")

    @property
    def PASTE_APPEND(self) -> str:
        return _("Append")

    @property
    def PASTE_START_WITH(self) -> str:
        return _("Start with")

    @property
    def PASTE_OFFSET(self) -> str:
        return _("Offset")

    @property
    def PASTE_NOT_MIDDLE(self) -> str:
        return _("Enter a middle group, e.g. 1/2.")

    @property
    def PASTE_NOT_MAIN(self) -> str:
        return _("Enter a main group, e.g. 1.")

    @property
    def PASTE_NO_GA_ROOM(self) -> str:
        return _("The group has too few free group addresses for the copies.")

    @property
    def ELEMENT_DELETED(self) -> str:
        # An element something was asked for (to paste, to add to) was deleted elsewhere before
        # the user answered.
        return _("The element was deleted in the meantime.")

    @property
    def PASTE_OTHER_PROJECT(self) -> str:
        # What was copied (or cut) cannot be pasted here.
        return _(
            "This was copied in another project, or before this project was opened again. Copy "
            "it in this project to paste it."
        )

    @property
    def PASTE_NO_RANGE_ROOM(self) -> str:
        return _("The maximum number of group ranges has been reached.")

    @property
    def PASTE_NO_TARGET_RANGE(self) -> str:
        return _("There is no group for the new group addresses.")

    @property
    def HISTORY_EV_COPIED(self) -> str:
        return _("Copied '{name}' to '{target}'.")

    def HISTORY_EV_COPIED_DEVICES(self, count: int) -> str:
        return _.plural(
            "Copied {count} device to '{target}'.",
            "Copied {count} devices to '{target}'.",
            count,
        )

    def HISTORY_EV_COPIED_SPACES(self, count: int) -> str:
        return _.plural(
            "Copied {count} building part to '{target}'.",
            "Copied {count} building parts to '{target}'.",
            count,
        )

    def HISTORY_EV_COPIED_TRADES(self, count: int) -> str:
        return _.plural(
            "Copied {count} trade to '{target}'.",
            "Copied {count} trades to '{target}'.",
            count,
        )

    def HISTORY_EV_COPIED_FUNCTIONS(self, count: int) -> str:
        return _.plural(
            "Copied {count} function to '{target}'.",
            "Copied {count} functions to '{target}'.",
            count,
        )

    def HISTORY_EV_COPIED_GROUP_ADDRESSES(self, count: int) -> str:
        return _.plural(
            "Copied {count} group address to '{target}'.",
            "Copied {count} group addresses to '{target}'.",
            count,
        )

    def HISTORY_EV_COPIED_MIDDLE_GROUPS(self, count: int) -> str:
        return _.plural(
            "Copied {count} middle group to '{target}'.",
            "Copied {count} middle groups to '{target}'.",
            count,
        )

    def HISTORY_EV_COPIED_MAIN_GROUPS(self, count: int) -> str:
        return _.plural(
            "Copied {count} main group to '{target}'.",
            "Copied {count} main groups to '{target}'.",
            count,
        )

    def HISTORY_EV_COPIED_GROUP_RANGES(self, count: int) -> str:
        return _.plural(
            "Copied {count} group range to '{target}'.",
            "Copied {count} group ranges to '{target}'.",
            count,
        )

    def HISTORY_EV_COPIED_LINES(self, count: int) -> str:
        return _.plural(
            "Copied {count} line to '{target}'.",
            "Copied {count} lines to '{target}'.",
            count,
        )

    def HISTORY_EV_COPIED_SEGMENTS(self, count: int) -> str:
        return _.plural(
            "Copied {count} segment to '{target}'.",
            "Copied {count} segments to '{target}'.",
            count,
        )

    @property
    def PANEL_CONFIGURE(self) -> str:
        return _("Configure")

    @property
    def PANEL_HISTORY(self) -> str:
        return _("History")

    @property
    def PANEL_EDITOR(self) -> str:
        return _("Editor")

    @property
    def PANEL_GROUP_ADDRESSES(self) -> str:
        return _("Group Addresses")

    @property
    def PANEL_BUILDINGS(self) -> str:
        return _("Buildings")

    @property
    def PANEL_PROJECT_INFO(self) -> str:
        return _("Project")

    @property
    def PANEL_PROJECT_LOG(self) -> str:
        return _("Project Log")

    @property
    def PANEL_MASS_LINKER(self) -> str:
        return _("Mass Linker")

    @property
    def ML_TAB_GA_CO(self) -> str:
        return _("Object <> GA")

    @property
    def ML_TAB_CO_CO(self) -> str:
        return _("Object <> Object")

    @property
    def ML_TAB_LOG(self) -> str:
        return _("Log")

    @property
    def ML_NO_PROJECT(self) -> str:
        return _("Open a project to use the Mass Linker.")

    @property
    def ML_HELP(self) -> str:
        return _(
            "Pairs are matched by list order (1st with 1st, …). Surplus items on the "
            "longer side are ignored. Reorder a list via its right-click menu."
        )

    @property
    def ML_GUIDE_GA_CO(self) -> str:
        return _("Link group objects to existing group addresses.")

    @property
    def ML_GUIDE_GA_CO_1(self) -> str:
        return _('Add objects with "{add_device}" or "{add_objects}".')

    @property
    def ML_GUIDE_GA_CO_2(self) -> str:
        return _(
            'Pick a group address per row, or fill all with "{match}" or "{sequential}".'
        )

    @property
    def ML_GUIDE_GA_CO_3(self) -> str:
        return _('"{link_all}" links every row that has one.')

    @property
    def ML_GUIDE_CO_CO(self) -> str:
        return _(
            "Link objects to each other through a new group address each: the source sends, "
            "the target receives."
        )

    @property
    def ML_GUIDE_CO_CO_1(self) -> str:
        return _('Add the source objects with "{add_device}" or "{add_objects}".')

    @property
    def ML_GUIDE_CO_CO_2(self) -> str:
        return _(
            "Pick a target object per row. Address and name are suggested and can be changed."
        )

    @property
    def ML_GUIDE_CO_CO_3(self) -> str:
        return _('"{link_all}" creates the group addresses and links them.')

    @property
    def ML_GUIDE_CO_CO_4(self) -> str:
        return _(
            "Pairs that already share a group address are left out, unless you enter a new "
            "one."
        )

    @property
    def ML_LINK_ALL_NAME(self) -> str:
        return _("Link All")

    @property
    def ML_DESC_LOG(self) -> str:
        return _("Chronological record of every mass-link operation in this session.")

    @property
    def ML_SOURCE(self) -> str:
        return _("Source (objects)")

    @property
    def ML_TARGET_GA(self) -> str:
        return _("Target (Group Addresses)")

    @property
    def ML_TARGET_CO(self) -> str:
        return _("Target (objects)")

    @property
    def ML_PREVIEW(self) -> str:
        return _("Preview & Link")

    @property
    def ML_ADD_OBJECTS(self) -> str:
        return _("Add Group Objects…")

    @property
    def ML_ADD_GAS(self) -> str:
        return _("Add Group Addresses…")

    @property
    def ML_ADD_SELECTED(self) -> str:
        return _("Add Selected")

    @property
    def ML_CLEAR_ALL(self) -> str:
        return _("Clear")

    @property
    def ML_REMOVE(self) -> str:
        return _("Remove")

    @property
    def ML_MOVE_UP(self) -> str:
        return _("Move up")

    @property
    def ML_MOVE_DOWN(self) -> str:
        return _("Move Down")

    def ML_COUNT(self, count: int) -> str:
        return _.plural(
            "{count} item",
            "{count} items",
            count,
        )

    def ML_PAIR_COUNT(self, count: int) -> str:
        return _.plural(
            "{count} pair",
            "{count} pairs",
            count,
        )

    @property
    def ML_UNPAIRED(self) -> str:
        return _("{count} unpaired (ignored)")

    @property
    def ML_LINK(self) -> str:
        return _("Link")

    @property
    def ML_NAME_TEMPLATE(self) -> str:
        return _("GA Name ({source}, {target}, {n})")

    @property
    def ML_START_ADDRESS(self) -> str:
        return _("Start Address")

    @property
    def ML_FILTER_HINT(self) -> str:
        return _("Filter…")

    @property
    def ML_PICK_OBJECTS_TITLE(self) -> str:
        return _("Add Group Objects")

    @property
    def ML_PICK_GAS_TITLE(self) -> str:
        return _("Add Group Addresses")

    @property
    def ML_RESULT_TITLE(self) -> str:
        return _("Mass Linker Result")

    @property
    def HISTORY_EV_PASTED_CONFIG(self) -> str:
        return _("Pasted configuration")

    @property
    def HISTORY_EV_PASTED_GROUP_OBJECTS(self) -> str:
        return _("Pasted group objects")

    def ML_LINK_GA_CO_DONE(self, count: int) -> str:
        return _.plural(
            "Linked {count} object to a group address",
            "Linked {count} objects to group addresses",
            count,
        )

    def ML_LINK_CO_CO_DONE(self, count: int) -> str:
        return _.plural(
            "Linked {count} object pair via a new group address",
            "Linked {count} object pairs via new group addresses",
            count,
        )

    def ML_ERRORS(self, count: int) -> str:
        return _.plural(
            "{count} error",
            "{count} errors",
            count,
        )

    @property
    def ML_LOG_CLEAR(self) -> str:
        return _("Clear All")

    @property
    def ML_LOG_EMPTY(self) -> str:
        return _("No operations yet.")

    @property
    def ML_COL_DEVICE(self) -> str:
        return _("Device")

    @property
    def ML_COL_OBJECT(self) -> str:
        return _("Group Object")

    @property
    def ML_COL_DPT(self) -> str:
        return _("DPT")

    @property
    def ML_COL_TARGET_GA(self) -> str:
        return _("Target Group Address")

    @property
    def ML_COL_TARGET_CO(self) -> str:
        return _("Target Group Object")

    @property
    def ML_COL_GA_ADDR(self) -> str:
        return _("Group Address")

    @property
    def ML_COL_GA_NAME(self) -> str:
        return _("Group Address Name")

    @property
    def ML_COL_STATUS(self) -> str:
        return _("Status")

    @property
    def ML_PAIR_LINKED(self) -> str:
        """The state of a pair of objects, with the group addresses both are linked to."""
        return _("Linked: {addresses}")

    @property
    def ML_TARGET_NONE(self) -> str:
        return _("(none)")

    @property
    def ML_MATCHING_DPT_ONLY(self) -> str:
        return _("Matching DPT Only")

    @property
    def ML_MATCHING_DPT_TIP(self) -> str:
        return _(
            "Only group addresses with the object's main datapoint type, and those without one "
            "(they take the object's type when linked)."
        )

    @property
    def ML_GA_NO_DPT(self) -> str:
        return _("no DPT")

    @property
    def ML_MATCHING_DPT_OBJECT_TIP(self) -> str:
        return _(
            "Only objects with the same main datapoint type, and those without one."
        )

    @property
    def ML_NOTE_NO_DEVICE(self) -> str:
        return _("Select a device in the tree first.")

    @property
    def ML_NOTE_NO_OBJECTS(self) -> str:
        return _("{device} has no group objects.")

    @property
    def ML_NOTE_ALL_LISTED(self) -> str:
        return _("All objects of {device} are in the list already.")

    @property
    def ML_ADD_DEVICE(self) -> str:
        return _("+ Selected Device")

    @property
    def ML_SELECT_ALL(self) -> str:
        return _("Select All")

    @property
    def ML_TABLE_EMPTY(self) -> str:
        return _("No objects yet — add the selected device or pick objects.")

    @property
    def ML_SEQ_FROM(self) -> str:
        return _("From")

    @property
    def ML_ASSIGN_SEQ(self) -> str:
        return _("Assign Sequential")

    @property
    def ML_MATCH_NAME(self) -> str:
        return _("Match by Name")

    @property
    def ML_LINK_ALL(self) -> str:
        return _("Link All ({count})")

    @property
    def ML_SUMMARY(self) -> str:
        return _(
            "{ready} ready · {amb} ambiguous · {bad} incompatible · {none} unmatched"
        )

    @property
    def ML_SHOW_PROBLEMS(self) -> str:
        return _("Only Problems")

    @property
    def ML_STATUS_READY(self) -> str:
        return _("Ready to link.")

    @property
    def ML_STATUS_AMBIGUOUS(self) -> str:
        return _(
            "Check the group address: several match, or a datapoint type is unknown."
        )

    @property
    def ML_STATUS_INCOMPATIBLE(self) -> str:
        return _("The datapoint types do not match; this row is not linked.")

    @property
    def ML_STATUS_UNMATCHED(self) -> str:
        return _("No group address chosen yet.")

    @property
    def ML_OK(self) -> str:
        return _("OK")

    @property
    def ML_CANCEL(self) -> str:
        return _("Cancel")

    @property
    def PANEL_TOOLS(self) -> str:
        return _("Tools")

    @property
    def TOOLS_NO_PROJECT(self) -> str:
        return _("Open a project to use the tools.")

    @property
    def TOOLS_NO_DEVICES(self) -> str:
        return _("No devices in this project.")

    @property
    def TOOLS_TAB_COPY(self) -> str:
        return _("Extended Copy")

    @property
    def TOOLS_TAB_REPLACE(self) -> str:
        return _("Replace Device")

    @property
    def TOOLS_REPLACE_DESC(self) -> str:
        return _(
            "Swap a device for a copy of another one in the project (the template). It takes over "
            "the room, trade, texts, status and addresses, and the links and settings of the group "
            "objects with the same number and size. Its parameters are those of the template. What "
            "it cannot take over is listed afterwards."
        )

    @property
    def TOOLS_REPLACE_LOST(self) -> str:
        # Above a list of what the replacement of a device did not take over from it.
        return _("Not taken over:")

    @property
    def TOOLS_REPLACE_NO_OBJECT(self) -> str:
        # {object}: a group object of the replaced device, with its group addresses
        return _("{object}: no matching group object")

    @property
    def TOOLS_REPLACE_SETTINGS_REFUSED(self) -> str:
        # {object}: a group object of the replaced device
        return _("{object}: some of its settings")

    @property
    def TOOLS_REPLACE_CHANNEL_NAMES(self) -> str:
        return _("Channel names")

    @property
    def TOOLS_REPLACE_TUNNELS(self) -> str:
        # Names, passwords and group addresses of the tunnels of an IP interface
        return _("Settings of the tunnels")

    @property
    def TOOLS_REPLACE_P2P_LINKS(self) -> str:
        # KNX Secure links between two devices, without a group address
        return _("Secure point-to-point links")

    @property
    def TOOLS_REPLACE_TARGET(self) -> str:
        return _("Device to Replace")

    @property
    def TOOLS_REPLACE_WITH(self) -> str:
        return _("Replace with (Template)")

    @property
    def TOOLS_REPLACE_PREVIEW(self) -> str:
        return _("Group Object Mapping (by Number)")

    def TOOLS_REPLACE_COUNT(self, count: int) -> str:
        return _.plural(
            "{count} object will be re-mapped",
            "{count} objects will be re-mapped",
            count,
        )

    @property
    def TOOLS_REPLACE_ITSELF(self) -> str:
        return _("A device cannot replace itself. Select another device.")

    @property
    def TOOLS_NOTHING_CHANGED(self) -> str:
        # {reason}: a sentence saying why the action was refused
        return _("Nothing was changed: {reason}")

    @property
    def TOOLS_REPLACE_RUN(self) -> str:
        return _("Replace Device")

    def TOOLS_REPLACE_DONE(self, count: int) -> str:
        return _.plural(
            "Replaced; re-mapped {count} group object",
            "Replaced; re-mapped {count} group objects",
            count,
        )

    @property
    def TOOLS_TAB_SHIFT(self) -> str:
        return _("Shift Addresses")

    @property
    def TOOLS_TAB_LABELS(self) -> str:
        return _("Labels")

    @property
    def TOOLS_TAB_TOPOLOGY(self) -> str:
        return _("Topology Check")

    @property
    def TOOLS_TAB_DIFF(self) -> str:
        return _("Project Diff")

    @property
    def TOOLS_DIFF_DESC(self) -> str:
        return _(
            "Compare the open project with another project file (.knxproj, .xknx or a "
            "backup): what was added, removed or changed in devices, group addresses, main "
            "and middle groups, rooms, functions, topology and trades. The other project is "
            "read-only; nothing is modified."
        )

    @property
    def TOOLS_DIFF_NOT_COMPARED(self) -> str:
        return _(
            "Not compared: IP settings, additional addresses, installation hints, plug-in "
            "data and “Written by Another Program”."
        )

    @property
    def TOOLS_DIFF_PICK(self) -> str:
        return _("Choose Project to Compare…")

    @property
    def TOOLS_DIFF_BACKUPS(self) -> str:
        return _("From Backups…")

    @property
    def TOOLS_DIFF_BACKUPS_TIP(self) -> str:
        return _("Compare with a backup of this project")

    @property
    def TOOLS_DIFF_PICK_TITLE(self) -> str:
        return _("Choose Project to Compare")

    @property
    def TOOLS_DIFF_FILTER(self) -> str:
        return _("KNX project (*.knxproj *.xknx *.zip)")

    @property
    def TOOLS_DIFF_COMPARED_WITH(self) -> str:
        return _("Compared with {name}:")

    @property
    def TOOLS_DIFF_IDENTICAL(self) -> str:
        return _(
            "No differences in devices, group addresses, main and middle groups, rooms, "
            "functions, topology and trades."
        )

    def TOOLS_DIFF_COUNT(self, count: int) -> str:
        return _.plural(
            "{count} difference",
            "{count} differences",
            count,
        )

    @property
    def DEVICE_CERTIFICATE_TITLE(self) -> str:
        return _("Add Device Certificate")

    @property
    def DEVICE_CERTIFICATE_TITLE_STORED(self) -> str:
        return _("Device Certificate")

    @property
    def DEVICE_CERTIFICATE_IN_USE(self) -> str:
        return _(
            "This device already uses its own key from this project. Its certificate is only "
            "needed again after a factory reset."
        )

    @property
    def DEVICE_CERTIFICATE_NEEDED(self) -> str:
        return _(
            "This device still uses its factory key: its first secure download needs its "
            "certificate."
        )

    @property
    def DEVICE_CERTIFICATE_STORED(self) -> str:
        return _("Stored Certificate: {serial}")

    @property
    def DEVICE_CERTIFICATE_ENTER(self) -> str:
        return _("Enter the FDSK from its label or certificate (36 characters):")

    @property
    def DEVICE_CERTIFICATE_REPLACE(self) -> str:
        return _("To replace it, enter the new FDSK (36 characters):")

    @property
    def DEVICE_CERTIFICATE_REMOVE_CONFIRM(self) -> str:
        return _(
            "Remove the stored certificate? After a factory reset, the device can then only "
            "be reached again with the code from its label."
        )

    @property
    def CONFIGURE_DEVICE_CERTIFICATE(self) -> str:
        return _("Device Certificate…")

    @property
    def DEVICE_CERTIFICATE_REQUIRED(self) -> str:
        return _("The device certificate (FDSK) is missing.")

    @property
    def DEVICE_CERTIFICATE_INVALID(self) -> str:
        return _("This is not a valid FDSK; please check it.")

    @property
    def DEVICE_CERTIFICATE_OTHER_DEVICE(self) -> str:
        return _("This certificate belongs to the device with serial number {serial}.")

    @property
    def SECURE_DOWNLOAD_PASSWORD_REQUIRED(self) -> str:
        return _("Set a project password first: it protects the device keys.")

    @property
    def TOOLS_DIFF_PASSWORD_PROMPT(self) -> str:
        return _("The other project is protected with a password. Enter it to compare:")

    @property
    def TOOLS_DIFF_COMPARE(self) -> str:
        return _("Compare")

    @property
    def TOOLS_DIFF_WRONG_PASSWORD(self) -> str:
        return _("Wrong password, please try again.")

    @property
    def TOOLS_DIFF_DEVICES(self) -> str:
        return _("Devices")

    @property
    def TOOLS_DIFF_GAS(self) -> str:
        return _("Group Addresses")

    @property
    def TOOLS_DIFF_PROJECT(self) -> str:
        return _("Project")

    @property
    def TOOLS_DIFF_GROUPS(self) -> str:
        return _("Main and Middle Groups")

    @property
    def TOOLS_DIFF_SPACES(self) -> str:
        return _("Buildings")

    @property
    def TOOLS_DIFF_FUNCTIONS(self) -> str:
        return _("Functions")

    @property
    def TOOLS_DIFF_TOPOLOGY(self) -> str:
        return _("Topology")

    @property
    def TOOLS_DIFF_TRADES(self) -> str:
        return _("Trades")

    # What an entry of the topology is.
    @property
    def TOOLS_DIFF_TOPOLOGY_TYPE(self) -> dict[str, str]:
        return {"area": _("Area"), "line": _("Line"), "segment": _("Segment")}

    @property
    def TOOLS_DIFF_OPEN_PROJECT(self) -> str:
        return _("Open Project")

    @property
    def TOOLS_DIFF_READING(self) -> str:
        return _("Reading the projects…")

    @property
    def TOOLS_DIFF_PROGRESS(self) -> str:
        return _("Comparing devices: {done} of {total}")

    @property
    def TOOLS_DIFF_KIND(self) -> dict[str, str]:
        return {
            "added": _("added"),
            "removed": _("removed"),
            "changed": _("changed"),
        }

    # A field that differs (keys match project_diff.FIELD_NAMES).
    @property
    def TOOLS_DIFF_FIELD(self) -> dict[str, str]:
        return {
            "address": _("Address"),
            "name": _("Name"),
            "product": _("Product"),
            "order": _("Order Number"),
            "application": _("Application"),
            "location": _("Location"),
            "dpt": _("DPT"),
            "description": _("Description"),
            "comment": _("Comment"),
            "security": _("Security"),
            "central": _("Central"),
            "unfiltered": _("Unfiltered"),
            "status": _("Status"),
            "serial": _("Serial Number"),
            "secure": _("Secure Commissioning"),
            "style": _("Group Address Style"),
            "type": _("Type"),
            "number": _("Number"),
            "usage": _("Use"),
            "line": _("Current Line"),
            "medium": _("Medium"),
            "domain_address": _("Domain Address"),
        }

    # The fields that are only reported to differ, without their values.
    @property
    def TOOLS_DIFF_DIFFERS(self) -> dict[str, str]:
        return {
            "comment_format": _("Comment formatted differently"),
            "key": _("Security key differs"),
            "settings": _(
                "Stored settings differ (not shown as a parameter or group object)"
            ),
        }

    @property
    def TOOLS_COPY_DESC(self) -> str:
        return _(
            "Copy devices, building parts, trades, areas, lines, segments, groups or group "
            "addresses several times with what is in them. Copied devices keep their "
            "parameters and link the same group addresses as the source, none, or new ones of "
            "their own; places, numbers and names follow the options below."
        )

    @property
    def TOOLS_SHIFT_DESC(self) -> str:
        return _(
            "Renumber devices by adding an offset to the device part of their individual "
            "addresses, e.g. to open gaps for new devices. Group addresses are untouched."
        )

    @property
    def TOOLS_LABELS_DESC(self) -> str:
        return _(
            "Pick the fields and an output: a CSV, printable label sheets (Avery), or a "
            "full-page legend. HTML output opens in your browser to print or save as PDF."
        )

    @property
    def TOOLS_TOPOLOGY_DESC(self) -> str:
        return _(
            "Read-only scan: lists devices with a missing, malformed or duplicate "
            "individual address."
        )

    @property
    def TOOLS_COPY_COUNT(self) -> str:
        return _("Copies")

    @property
    def TOOLS_COPY_RUN(self) -> str:
        return _("Copy")

    # -- Extended Copy options --------------------------------------------------------------

    @property
    def COPY_SOURCES(self) -> str:
        return _("Sources")

    @property
    def COPY_TARGET(self) -> str:
        return _("Target Line")

    @property
    def COPY_TARGET_OWN(self) -> str:
        return _("Line of each source device")

    @property
    def COPY_DEVICES(self) -> str:
        return _("Devices")

    @property
    def COPY_ASSOCIATIONS(self) -> str:
        return _("Associations")

    @property
    def COPY_MAIN_GROUPS(self) -> str:
        return _("Main Groups")

    @property
    def COPY_MIDDLE_GROUPS(self) -> str:
        return _("Middle Groups")

    @property
    def COPY_GROUPS(self) -> str:
        return _("Groups")

    @property
    def COPY_GROUP_ADDRESSES(self) -> str:
        return _("Group Addresses")

    @property
    def COPY_ADDRESS(self) -> str:
        return _("Address")

    @property
    def COPY_VALUE(self) -> str:
        return _("Value")

    @property
    def COPY_KEEP(self) -> str:
        return _("Keep")

    @property
    def COPY_CREATE(self) -> str:
        return _("Create")

    @property
    def COPY_LOSE(self) -> str:
        return _("Lose")

    @property
    def COPY_FIXED(self) -> str:
        return _("Fixed")

    @property
    def COPY_KEEP_CENTRAL(self) -> str:
        return _("Keep central")

    @property
    def COPY_KEEP_CENTRAL_HINT(self) -> str:
        return _(
            "Group addresses marked as central (such as time, date or a central off) stay "
            "shared: every copy links the same ones."
        )

    @property
    def COPY_ASSOCIATIONS_HINT(self) -> str:
        return _(
            "Keep: the copies link the same group addresses as the source. Create: each copy "
            "gets new group addresses of its own. Lose: the copies link nothing."
        )

    @property
    def COPY_REUSE_MAIN(self) -> str:
        return _("Reuse existing main groups")

    @property
    def COPY_REUSE_MIDDLE(self) -> str:
        return _("Reuse existing middle groups")

    @property
    def COPY_RENAMING(self) -> str:
        return _("Renaming")

    @property
    def COPY_RENAMING_DEVICES(self) -> str:
        return _("Renaming Name and Description")

    @property
    def COPY_NONE(self) -> str:
        return _("None")

    @property
    def COPY_REPLACE_TEXT(self) -> str:
        return _("Replace text")

    @property
    def COPY_REGEX(self) -> str:
        return _("Regular expression")

    @property
    def COPY_FIND(self) -> str:
        return _("Text to find")

    @property
    def COPY_REPLACE_WITH(self) -> str:
        return _("Replace with")

    @property
    def COPY_EXTENSION(self) -> str:
        return _("Extension")

    @property
    def COPY_PREFIX(self) -> str:
        return _("Prefix")

    @property
    def COPY_SUFFIX(self) -> str:
        return _("Suffix")

    @property
    def COPY_TEXT(self) -> str:
        return _("Text")

    @property
    def COPY_AUTOMATIC(self) -> str:
        return _("Automatic")

    @property
    def COPY_NUMBERING_ALPHABETICAL(self) -> str:
        return _("A, B, C, …")

    @property
    def COPY_NUMBERING_NUMERIC(self) -> str:
        return _("1, 2, 3, …")

    @property
    def COPY_NUMBERING_NUMERIC_DOT(self) -> str:
        return _("1., 2., 3., …")

    @property
    def COPY_START_VALUE(self) -> str:
        return _("Start Value")

    @property
    def COPY_RESTART_LINE(self) -> str:
        return _("Start over in every line")

    @property
    def COPY_RESTART_MAIN(self) -> str:
        return _("Start over in every main group")

    @property
    def COPY_RESTART_MIDDLE(self) -> str:
        return _("Start over in every middle group")

    @property
    def COPY_RESTART_RANGE(self) -> str:
        return _("Start over in every group range")

    @property
    def COPY_PREVIEW(self) -> str:
        return _("Preview")

    @property
    def COPY_COL_COPY(self) -> str:
        return _("Copy Number")

    @property
    def COPY_COL_SOURCE(self) -> str:
        return _("Source")

    @property
    def COPY_COL_NAME(self) -> str:
        return _("Name")

    @property
    def COPY_COL_STATUS(self) -> str:
        return _("Status")

    @property
    def COPY_STATE_FALLBACK(self) -> str:
        return _("First free address used")

    @property
    def COPY_STATE_LOST(self) -> str:
        return _("Not created")

    @property
    def COPY_STATE_NO_ADDRESS(self) -> str:
        return _("Without individual address")

    @property
    def COPY_STATE_REUSED(self) -> str:
        return _("Existing group used")

    @property
    def COPY_KEPT(self) -> str:
        return _("Linked by every copy: {addresses}")

    @property
    def COPY_LOST_ASSOCIATIONS(self) -> str:
        return _(
            "Some associations get lost, because not all new group addresses could be "
            "created."
        )

    @property
    def COPY_LOST_DEVICES(self) -> str:
        return _(
            "Some devices will get lost, because their group objects can not be associated "
            "with extended group addresses."
        )

    @property
    def COPY_LOST_PRODUCT_DATA(self) -> str:
        return _("Some devices will get lost, because their product data is missing.")

    @property
    def COPY_CONTINUE(self) -> str:
        return _("Do you want to continue?")

    @property
    def COPY_SOURCE_KIND(self) -> str:
        return _("Source Type")

    @property
    def COPY_KIND_DEVICES(self) -> str:
        return _("Devices")

    @property
    def COPY_KIND_BUILDING_PARTS(self) -> str:
        return _("Building parts")

    @property
    def COPY_KIND_TRADES(self) -> str:
        return _("Trades")

    @property
    def COPY_KIND_AREAS(self) -> str:
        return _("Areas")

    @property
    def COPY_KIND_LINES(self) -> str:
        return _("Lines")

    @property
    def COPY_KIND_SEGMENTS(self) -> str:
        return _("Segments")

    @property
    def COPY_KIND_MAIN_MIDDLE_GROUPS(self) -> str:
        return _("Main or middle groups")

    @property
    def COPY_KIND_MAIN_GROUPS(self) -> str:
        return _("Main groups")

    @property
    def COPY_KIND_GROUP_RANGES(self) -> str:
        return _("Group ranges")

    @property
    def COPY_KIND_GROUP_ADDRESSES(self) -> str:
        return _("Group addresses")

    @property
    def COPY_TARGET_BUILDING_PART(self) -> str:
        return _("Target Building Part")

    @property
    def COPY_TARGET_TRADE(self) -> str:
        return _("Target Trade")

    @property
    def COPY_TARGET_AREA(self) -> str:
        return _("Target Area")

    @property
    def COPY_TARGET_MAIN_GROUP(self) -> str:
        return _("Target Main Group")

    @property
    def COPY_TARGET_GROUP_RANGE(self) -> str:
        return _("Target Group Range")

    @property
    def COPY_TARGET_GROUP(self) -> str:
        return _("Target Group")

    @property
    def COPY_TARGET_OWN_AREA(self) -> str:
        return _("Area of each source line")

    @property
    def COPY_TARGET_OWN_LINE(self) -> str:
        return _("Line of each source segment")

    @property
    def COPY_TARGET_OWN_MAIN_GROUP(self) -> str:
        return _("Main group of each source middle group")

    @property
    def COPY_TARGET_OWN_GROUP(self) -> str:
        return _("Group of each source group address")

    @property
    def COPY_TARGET_TOP(self) -> str:
        return _("Top level")

    @property
    def COPY_AREAS(self) -> str:
        return _("Areas")

    @property
    def COPY_LINES(self) -> str:
        return _("Lines")

    @property
    def COPY_SEGMENTS(self) -> str:
        return _("Segments")

    @property
    def COPY_BUILDING_PARTS(self) -> str:
        return _("Building Parts")

    @property
    def COPY_FUNCTIONS(self) -> str:
        return _("Functions")

    @property
    def COPY_FUNCTION_GROUP_ADDRESSES(self) -> str:
        return _("Group Addresses of Functions")

    @property
    def COPY_TRADES(self) -> str:
        return _("Trades")

    @property
    def COPY_GROUP_RANGES(self) -> str:
        return _("Group Ranges")

    @property
    def COPY_PLACE_HINT(self) -> str:
        return _(
            "Keep: the copied devices go into the area, line or segment of their source. "
            "Create: each copy gets a new one."
        )

    @property
    def COPY_BUILDING_PARTS_HINT(self) -> str:
        return _(
            "Keep: the copied devices go into the building part of their source. Create: "
            "each copy gets a new copy of that building part. Lose: they go into none."
        )

    @property
    def COPY_TRADES_HINT(self) -> str:
        return _(
            "Keep: the copied devices go into the trade of their source. Lose: they go "
            "into none."
        )

    @property
    def COPY_FUNCTION_GROUP_ADDRESSES_HINT(self) -> str:
        return _(
            "Create: the copied functions link the new group addresses of their copy when "
            "associations are created, the source's when they are kept, and else new ones "
            "of their own. Lose: they link none."
        )

    @property
    def COPY_RESTART_AREA(self) -> str:
        return _("Start over in every area")

    @property
    def COPY_RESTART_BUILDING_PART(self) -> str:
        return _("Start over in every building part")

    @property
    def COPY_RESTART_FUNCTION(self) -> str:
        return _("Start over in every function")

    @property
    def COPY_LOST_SEGMENTS(self) -> str:
        return _(
            "Some segments get lost, because not all new segments could be created."
        )

    @property
    def COPY_LOST_LINES(self) -> str:
        return _("Some lines get lost, because not all new lines could be created.")

    @property
    def COPY_LOST_AREAS(self) -> str:
        return _("Some areas get lost, because not all new areas could be created.")

    @property
    def COPY_BAD_TARGET(self) -> str:
        return _("The copies cannot go to the chosen target.")

    @property
    def COPY_NO_SOURCES(self) -> str:
        return _("Nothing of this kind in this project.")

    @property
    def COPY_BAD_REGEX(self) -> str:
        return _("Invalid regular expression: {error}")

    def TOOLS_COPY_DONE(self, count: int) -> str:
        return _.plural(
            "Created {count} copy",
            "Created {count} copies",
            count,
        )

    @property
    def TOOLS_SHIFT_HINT(self) -> str:
        return _(
            "Shifts the device part of each individual address. "
            "Group addresses are not shifted."
        )

    @property
    def TOOLS_SHIFT_OFFSET(self) -> str:
        return _("Offset")

    @property
    def TOOLS_FILTER_HINT(self) -> str:
        return _("Filter devices…")

    @property
    def TOOLS_SELECT_ALL(self) -> str:
        return _("All")

    @property
    def TOOLS_SELECT_NONE(self) -> str:
        return _("None")

    @property
    def TOOLS_SELECTED_COUNT(self) -> str:
        return _("{sel} of {total} selected")

    @property
    def TOOLS_SHIFT_INVALID(self) -> str:
        return _("(out of range)")

    def TOOLS_SHIFT_COUNT(self, count: int) -> str:
        return _.plural(
            "{count} address will change",
            "{count} addresses will change",
            count,
        )

    @property
    def TOOLS_SHIFT_RUN(self) -> str:
        return _("Shift Addresses")

    def TOOLS_SHIFT_DONE(self, count: int) -> str:
        return _.plural(
            "Shifted {count} address",
            "Shifted {count} addresses",
            count,
        )

    @property
    def TOOLS_SHIFT_MODE_IA(self) -> str:
        return _("Individual Addresses")

    @property
    def TOOLS_SHIFT_MODE_GA(self) -> str:
        return _("Group Addresses")

    @property
    def TOOLS_SHIFT_NO_GAS(self) -> str:
        return _("This project has no group addresses.")

    @property
    def TOOLS_SHIFT_GA_TITLE(self) -> str:
        return _("Shift Group Addresses")

    @property
    def TOOLS_SHIFT_GA_DESC(self) -> str:
        return _(
            "Renumber group addresses by adding an offset to their raw value, e.g. to open "
            "gaps. Group object links move with each address. Nothing is written if any move "
            "would collide or leave the valid range."
        )

    @property
    def TOOLS_SHIFT_GA_HINT(self) -> str:
        return _(
            "The offset is added to the raw 16-bit value, so it may change the main/middle "
            "group as addresses cross a boundary."
        )

    @property
    def TOOLS_SHIFT_GA_RUN(self) -> str:
        return _("Shift Group Addresses")

    def TOOLS_SHIFT_GA_DONE(self, count: int) -> str:
        return _.plural(
            "Shifted {count} group address",
            "Shifted {count} group addresses",
            count,
        )

    @property
    def TOOLS_LABELS_EXPORT(self) -> str:
        return _("Export CSV…")

    @property
    def TOOLS_LABELS_DONE(self) -> str:
        return _("Exported to {path}")

    # Labels: field selection (keys match label_render.FIELD_IDS).
    @property
    def TOOLS_LABEL_FIELDS(self) -> dict[str, str]:
        return {
            "ia": _("Address"),
            "name": _("Name"),
            "location": _("Location"),
            "description": _("Description"),
            "order": _("Order Number"),
            "manufacturer": _("Manufacturer"),
            "product": _("Product"),
            "hardware": _("Hardware"),
            "serial": _("Serial Number"),
            "application": _("Application"),
            "gas": _("Group Addresses"),
        }

    @property
    def TOOLS_LABELS_FIELDS_TITLE(self) -> str:
        return _("Fields")

    @property
    def TOOLS_LABELS_OUTPUT(self) -> str:
        return _("Output")

    @property
    def TOOLS_LABELS_MODE_CSV(self) -> str:
        return _("CSV")

    @property
    def TOOLS_LABELS_MODE_SHEET(self) -> str:
        return _("Label Sheet")

    @property
    def TOOLS_LABELS_MODE_LEGEND(self) -> str:
        return _("Legend (Full Page)")

    @property
    def TOOLS_LABELS_SHEET(self) -> str:
        return _("Sheet")

    @property
    def TOOLS_LABELS_SHEET_CUSTOM(self) -> str:
        return _("Custom Grid")

    @property
    def TOOLS_LABELS_GRID_COLS(self) -> str:
        return _("Columns")

    @property
    def TOOLS_LABELS_GRID_ROWS(self) -> str:
        return _("Rows")

    @property
    def TOOLS_LABELS_GRID_LABEL_MM(self) -> str:
        return _("Label W x H (mm)")

    @property
    def TOOLS_LABELS_GRID_MARGIN_MM(self) -> str:
        return _("Margin Top/Left (mm)")

    @property
    def TOOLS_LABELS_GRID_GAP_MM(self) -> str:
        return _("Gap X/Y (mm)")

    @property
    def TOOLS_LABELS_EXPORT_HTML(self) -> str:
        return _("Export HTML…")

    @property
    def TOOLS_LABELS_NO_FIELDS(self) -> str:
        return _("Select at least one field.")

    @property
    def TOOLS_TOPOLOGY_OK(self) -> str:
        return _("No topology issues found.")

    def TOOLS_TOPOLOGY_COUNT(self, count: int) -> str:
        return _.plural(
            "{count} issue",
            "{count} issues",
            count,
        )

    @property
    def TOOLS_TOPOLOGY_NAV(self) -> str:
        return _("Click a finding to jump to the device.")

    def TOOLS_ERRORS(self, count: int) -> str:
        return _.plural(
            "{count} error",
            "{count} errors",
            count,
        )

    @property
    def SPACES_EMPTY(self) -> str:
        return _("No buildings/rooms in this project")

    @property
    def SPACES_SPACE_NAME(self) -> str:
        return _("Name")

    @property
    def SPACES_SPACE_CREATE(self) -> str:
        return _("Create")

    @property
    def SPACES_DELETE(self) -> str:
        return _("Delete")

    @property
    def SPACES_DELETE_TITLE(self) -> str:
        return _("Delete Space")

    @property
    def SPACES_MOVE_TO(self) -> str:
        return _("Move to")

    @property
    def SPACES_MOVE_ROOT(self) -> str:
        return _("(Top Level)")

    @property
    def SPACES_DELETE_CONFIRM(self) -> str:
        return _(
            "Delete this space and everything in it? Devices are only unassigned, not deleted."
        )

    @property
    def SPACES_ASSIGN_TITLE(self) -> str:
        return _("Assign a Device to This Space")

    @property
    def SPACES_ASSIGN_EMPTY(self) -> str:
        return _("No unassigned devices")

    @property
    def SPACES_UNASSIGN(self) -> str:
        # Takes a device out of its building part.
        return _("Unlink")

    @property
    def SPACES_UNASSIGNED_TITLE(self) -> str:
        return _("Without Space")

    @property
    def SPACES_TYPE_BUILDING(self) -> str:
        return _("Building")

    @property
    def SPACES_TYPE_BUILDINGPART(self) -> str:
        return _("Building Part")

    @property
    def SPACES_TYPE_FLOOR(self) -> str:
        return _("Floor")

    @property
    def SPACES_TYPE_ROOM(self) -> str:
        return _("Room")

    @property
    def SPACES_TYPE_CORRIDOR(self) -> str:
        return _("Corridor")

    @property
    def SPACES_TYPE_STAIRWAY(self) -> str:
        return _("Stairway")

    @property
    def SPACES_TYPE_DISTRIBUTION(self) -> str:
        # The DistributionBoard type.
        return _("Cabinet")

    @property
    def SPACES_ROOT_BUILDINGS(self) -> str:
        return _("Buildings")

    @property
    def SPACES_ROOT_TRADES(self) -> str:
        return _("Trades")

    @property
    def SPACES_ADD_MENU(self) -> str:
        return _("Add")

    @property
    def SPACES_ADD_BUILDINGS(self) -> str:
        return _("Add Buildings…")

    @property
    def SPACES_ADD_BUILDING_PARTS(self) -> str:
        return _("Building Parts…")

    @property
    def SPACES_ADD_FLOORS(self) -> str:
        return _("Floors…")

    @property
    def SPACES_ADD_STAIRWAYS(self) -> str:
        return _("Stairways…")

    @property
    def SPACES_ADD_ROOMS(self) -> str:
        return _("Rooms…")

    @property
    def SPACES_ADD_CORRIDORS(self) -> str:
        return _("Corridors…")

    @property
    def SPACES_ADD_CABINETS(self) -> str:
        return _("Cabinets…")

    @property
    def SPACES_ADD_DEVICES(self) -> str:
        return _("Devices…")

    @property
    def SPACES_ADD_EXISTING_DEVICES(self) -> str:
        # The "Add" submenu of a room or trade: devices of the project, not new ones.
        return _("Existing Devices…")

    @property
    def SPACES_ADD_FUNCTIONS(self) -> str:
        return _("Functions…")

    @property
    def SUGGEST_FUNCTIONS(self) -> str:
        # In the menu of "Buildings": opens the dialog of the same name.
        return _("Suggest Functions…")

    @property
    def SUGGEST_FUNCTIONS_TITLE(self) -> str:
        return _("Suggest Functions")

    @property
    def SUGGEST_FUNCTIONS_INTRO(self) -> str:
        return _(
            "Lights and blinds found in the group addresses linked to the actuators. A socket "
            "looks like a light here: change its type."
        )

    @property
    def SUGGEST_FUNCTIONS_NONE(self) -> str:
        return _("No light or blind was found that is not in a function yet.")

    @property
    def SUGGEST_FUNCTIONS_NO_ROOMS(self) -> str:
        return _("Add the rooms of the building first: every function is in one.")

    @property
    def SUGGEST_FUNCTIONS_SEARCHING(self) -> str:
        return _("Searching for lights and blinds…")

    @property
    def SUGGEST_FUNCTIONS_FAILED(self) -> str:
        return _("The search failed: {error}")

    @property
    def SUGGEST_FUNCTIONS_FILTER_HINT(self) -> str:
        return _("Filter suggestions…")

    @property
    def SUGGEST_FUNCTIONS_CREATE(self) -> str:
        # Column with a checkbox per suggestion, and the checkbox of the selected ones.
        return _("Create")

    @property
    def SUGGEST_FUNCTIONS_CHOOSE_ROOM(self) -> str:
        # In place of the room of a suggestion whose room is not known.
        return _("Choose a room")

    @property
    def SUGGEST_FUNCTIONS_CHOOSE_ROOM_OF(self) -> str:
        # The same when it is one of a few: their names, separated by commas.
        return _("Choose a room: {rooms}")

    @property
    def SUGGEST_FUNCTIONS_POSSIBLE_ROOMS(self) -> str:
        # Heading of the first entries in the drop-down of the room.
        return _("Possible Rooms")

    @property
    def SUGGEST_FUNCTIONS_WHOLE_BUILDING(self) -> str:
        # Heading of the entries after them.
        return _("Whole Building")

    @property
    def SUGGEST_FUNCTIONS_SELECTED(self) -> str:
        # Heading above the fields that change the selected suggestions, with their count beside
        # it.
        return _("Selected Suggestions")

    @property
    def SUGGEST_FUNCTIONS_SELECT_HINT(self) -> str:
        # {key}: Ctrl, on a Mac Cmd.
        return _(
            "Click a suggestion to change it. With {key} or Shift you select several and change "
            "them together."
        )

    @property
    def SUGGEST_FUNCTIONS_SELECT_HINT_TOUCH(self) -> str:
        return _(
            "Tap the suggestions you want to change. Several are changed together."
        )

    @property
    def SUGGEST_FUNCTIONS_DIFFERENT(self) -> str:
        # In a field, when the selected suggestions have different values.
        return _("(different)")

    @property
    def SUGGEST_FUNCTIONS_COUNT(self) -> str:
        return _("To be created: {count}/{total}")

    @property
    def SUGGEST_FUNCTIONS_WITHOUT_ROOM(self) -> str:
        return _("Without a room: {count}")

    @property
    def LIGHT_FROM_OBJECTS(self) -> str:
        # In the "Add" menu of a room: opens the dialog of the same name.
        return _("Light from Group Objects…")

    @property
    def LIGHT_FROM_OBJECTS_TITLE(self) -> str:
        return _("Light from Group Objects")

    @property
    def LIGHT_FROM_OBJECTS_INTRO(self) -> str:
        return _(
            "Choose the group objects of the actuator and the push buttons. What is created is shown "
            "below."
        )

    @property
    def LIGHT_FROM_OBJECTS_NO_GROUP(self) -> str:
        # Why the menu item is grayed out: the project has no main or middle group.
        return _("Add a group for the group addresses first.")

    @property
    def LIGHT_FROM_OBJECTS_GROUP(self) -> str:
        # The middle group new group addresses go into.
        return _("Group for New Addresses")

    @property
    def LIGHT_FROM_OBJECTS_STATE_NAME(self) -> str:
        # The name of the group address that tells whether the light is on.
        return _("Name of the State Address")

    @property
    def LIGHT_FROM_OBJECTS_STATE_OF(self) -> str:
        # The name that address gets when none is typed: {name} is that of the light.
        return _("{name} Status")

    @property
    def LIGHT_FROM_OBJECTS_FILTER_HINT(self) -> str:
        return _("Filter group objects…")

    @property
    def LIGHT_FROM_OBJECTS_CHOSEN(self) -> str:
        # Heading, with their count beside it.
        return _("Chosen Group Objects")

    @property
    def LIGHT_FROM_OBJECTS_NONE(self) -> str:
        return _("No group object is chosen yet.")

    @property
    def LIGHT_FROM_OBJECTS_USED_FOR(self) -> str:
        # Column: what the group object or group address is for, switching or the state.
        return _("Used For")

    @property
    def LIGHT_FROM_OBJECTS_REASON(self) -> str:
        # Column: why a group object is used for that.
        return _("Reason")

    @property
    def LIGHT_FROM_OBJECTS_CHOOSE(self) -> str:
        # In a drop-down in which the user has to choose.
        return _("(choose)")

    @property
    def LIGHT_FROM_OBJECTS_NEW(self) -> str:
        # A group address that is created.
        return _("New")

    @property
    def LIGHT_FROM_OBJECTS_REUSED(self) -> str:
        # A group address of the project that is used.
        return _("Already there")

    @property
    def LIGHT_FROM_OBJECTS_LINK_NEW(self) -> str:
        return _("{address} (new link)")

    @property
    def LIGHT_FROM_OBJECTS_LINK_KEPT(self) -> str:
        return _("{address} (already linked)")

    @property
    def LIGHT_FROM_OBJECTS_LINK_SENDS(self) -> str:
        # The group object sent on another group address until then.
        return _("{address} (sends on it from now on)")

    @property
    def LIGHT_FROM_OBJECTS_CHANGED(self) -> str:
        return _("The project has changed. Check what is created before you continue.")

    @property
    def LIGHT_FROM_OBJECTS_ROLES(self) -> dict[str, str]:
        # What a group object or group address of a light is for: switching it, or telling whether
        # it is on.
        return {"SwitchOnOff": _("Switching"), "InfoOnOff": _("State")}

    @property
    def LIGHT_FROM_OBJECTS_REASONS(self) -> dict[str, str]:
        # Why a group object is used for switching or for the state.
        return {
            "caller": _("Chosen by you"),
            "state_type": _("Data type of a state"),
            "actuator_command": _("Receives the command, on an actuator"),
            "actuator_state": _("Tells the state, on an actuator"),
            "sends_command": _("Sends the command, on a push button"),
            "shows_state": _("Shows the state, on a push button"),
        }

    @property
    def LIGHT_FROM_OBJECTS_POINTS(self) -> dict[str, str]:
        # What to know or to settle first. The group objects and group addresses it is about are
        # named behind it.
        return {
            "unclear_role": _(
                "Choose what it is used for: its flags and data type do not tell whether it is "
                "for switching or for the state."
            ),
            "wrong_type": _("Not a group object of one bit."),
            "no_direction": _("Its flags let it neither send nor receive."),
            "several_addresses": _("Several group addresses fit: choose one."),
            "in_function": _("The group address is in a function already."),
            "name_in_use": _("The project has a group address of this name already."),
            "no_free_address": _("The group has no free group address."),
            "sends_elsewhere": _(
                "It sends on another group address now, and would only listen to that one then."
            ),
            "linked_elsewhere": _("It stays linked with other group addresses too."),
            "central_address": _(
                "A central group address, or one that switches many: not used for this light."
            ),
            "other_type": _(
                "The data type of the group address does not fit: not used for this light."
            ),
            "same_address": _("Switching and state have the same group address."),
            "several_states": _(
                "More than one group object would tell the state on one group address."
            ),
            "shared_state": _(
                "Other group objects are linked with this group address too: check that it is "
                "the one for the state."
            ),
            "different_types": _(
                "Its data type differs from that of the group address."
            ),
            "no_switching": _("No group object for switching is chosen."),
            "nothing_switched": _(
                "No group object that is switched is chosen, such as that of an actuator."
            ),
            "no_command_sent": _(
                "No group object that sends the command is chosen, such as that of a push button."
            ),
            "no_state": _("No group object for the state is chosen."),
            "state_not_sent": _(
                "No group object that tells the state is chosen, such as that of an actuator."
            ),
        }

    @property
    def SPACES_TITLE_BUILDINGS(self) -> str:
        return _("Add Buildings")

    @property
    def SPACES_TITLE_BUILDING_PARTS(self) -> str:
        return _("Add Building Parts")

    @property
    def SPACES_TITLE_FLOORS(self) -> str:
        return _("Add Floors")

    @property
    def SPACES_TITLE_STAIRWAYS(self) -> str:
        return _("Add Stairways")

    @property
    def SPACES_TITLE_ROOMS(self) -> str:
        return _("Add Rooms")

    @property
    def SPACES_TITLE_CORRIDORS(self) -> str:
        return _("Add Corridors")

    @property
    def SPACES_TITLE_CABINETS(self) -> str:
        return _("Add Cabinets")

    @property
    def SPACES_COUNT(self) -> str:
        return _("Count")

    @property
    def SPACES_ADD_TO(self) -> str:
        # Below the title of an "Add" dialog: where the new ones go.
        return _('to "{name}"')

    @property
    def ADD_ROW(self) -> str:
        return _("Add Row")

    @property
    def ADD_REMOVE_ROW(self) -> str:
        return _("Remove this row")

    @property
    def ADD_GENERATE(self) -> str:
        return _("Generate Addresses")

    @property
    def SPACES_DEFAULT_BUILDING(self) -> str:
        return _("New building")

    @property
    def SPACES_DEFAULT_BUILDING_PART(self) -> str:
        return _("New building part")

    @property
    def SPACES_DEFAULT_FLOOR(self) -> str:
        return _("New floor")

    @property
    def SPACES_DEFAULT_STAIRWAY(self) -> str:
        return _("New stairway")

    @property
    def SPACES_DEFAULT_ROOM(self) -> str:
        return _("New room")

    @property
    def SPACES_DEFAULT_CORRIDOR(self) -> str:
        return _("New corridor")

    @property
    def SPACES_DEFAULT_CABINET(self) -> str:
        return _("New cabinet")

    @property
    def SPACE_ERROR_TYPE_NOT_HERE(self) -> str:
        return _("A building part of this type cannot be added here.")

    @property
    def SPACE_ERROR_CABINET_NOT_HERE(self) -> str:
        return _(
            "A building part of this type cannot be added here.\nCabinets can be added "
            "inside of rooms, corridors, or stairways only. If applicable the corridors have "
            "to be moved into the corresponding building parts."
        )

    @property
    def SPACE_ERROR_TARGET_IS_CHILD(self) -> str:
        return _("The target is a child building part.")

    @property
    def SPACE_ERROR_NO_DEVICES(self) -> str:
        return _(
            "Devices can only be added to stairways, rooms, corridors and cabinets."
        )

    @property
    def TRADES_ADD(self) -> str:
        return _("Add Trades…")

    @property
    def TRADES_ADD_TRADES(self) -> str:
        return _("Trades…")

    @property
    def TRADES_TITLE(self) -> str:
        return _("Add Trades")

    @property
    def TRADES_TITLE_SUBTRADES(self) -> str:
        return _("Add Subtrade")

    @property
    def TRADES_DEFAULT(self) -> str:
        return _("New trade")

    @property
    def TRADES_ADD_DEVICES_TITLE(self) -> str:
        return _("Add Devices")

    @property
    def TRADES_REMOVE_DEVICE(self) -> str:
        # Takes a device out of its trade.
        return _("Unlink")

    @property
    def SPACES_TITLE_FUNCTIONS(self) -> str:
        return _("Add Functions")

    @property
    def SPACES_DEFAULT_FUNCTION(self) -> str:
        # The name a new custom function gets when none is entered.
        return _("New function")

    @property
    def SPACES_FN_TYPE(self) -> str:
        return _("Type")

    @property
    def SPACES_FN_DELETE(self) -> str:
        return _("Delete")

    @property
    def SPACES_FN_LINK(self) -> str:
        return _("Link with…")

    @property
    def SPACES_FN_LINK_TITLE(self) -> str:
        return _("Link with Group Address")

    @property
    def SPACES_FN_GA_GROUP(self) -> str:
        # The group new group addresses of a function go into.
        return _("Group")

    @property
    def SPACES_FN_NO_GROUP(self) -> str:
        return _("There is no group to add group addresses to.")

    @property
    def SPACES_FN_TYPE_CUSTOM(self) -> str:
        return _("Custom")

    @property
    def SPACES_FN_TYPE_SWITCH(self) -> str:
        return _("Switchable Light")

    @property
    def SPACES_FN_TYPE_DIM(self) -> str:
        return _("Dimmable Light")

    @property
    def SPACES_FN_TYPE_SUN_PROTECTION(self) -> str:
        return _("Sun Protection")

    @property
    def SPACES_FN_TYPE_HEATING_SWITCHING(self) -> str:
        return _("Heating (Switching Variable)")

    @property
    def SPACES_FN_TYPE_HEATING_CONTINUOUS(self) -> str:
        return _("Heating (Continuous Variable)")

    @property
    def SPACES_FN_TYPE_SOCKET(self) -> str:
        return _("Switchable Socket")

    @property
    def PROJECT_INFO_EMPTY(self) -> str:
        return _("No project")

    @property
    def PROJECT_INFO_NAME(self) -> str:
        return _("Name")

    @property
    def PROJECT_INFO_FILE(self) -> str:
        return _("File")

    @property
    def PROJECT_INFO_INSTALLATION(self) -> str:
        return _("Installation")

    @property
    def PROJECT_INFO_GA_STYLE(self) -> str:
        return _("Group Address Style")

    @property
    def PROJECT_INFO_CODE_PAGE(self) -> str:
        return _("Codepage")

    @property
    def PROJECT_INFO_CODE_PAGE_HINT(self) -> str:
        return _("Choose in which language the project texts are entered")

    @property
    def CODE_PAGE_SYSTEM(self) -> str:
        return _("System language")

    @property
    def CODE_PAGE_ISO_8859_1(self) -> str:
        return _("Western European (ISO 8859-1)")

    @property
    def CODE_PAGE_ISO_8859_2(self) -> str:
        return _("Central European (ISO 8859-2)")

    @property
    def CODE_PAGE_ISO_8859_3(self) -> str:
        return _("South European (ISO 8859-3)")

    @property
    def CODE_PAGE_ISO_8859_4(self) -> str:
        return _("North European (ISO 8859-4)")

    @property
    def CODE_PAGE_ISO_8859_5(self) -> str:
        return _("Cyrillic (ISO 8859-5)")

    @property
    def CODE_PAGE_ISO_8859_6(self) -> str:
        return _("Arabic (ISO 8859-6)")

    @property
    def CODE_PAGE_ISO_8859_7(self) -> str:
        return _("Greek (ISO 8859-7)")

    @property
    def CODE_PAGE_ISO_8859_8(self) -> str:
        return _("Hebrew (ISO 8859-8)")

    @property
    def CODE_PAGE_ISO_8859_9(self) -> str:
        return _("Turkish (ISO 8859-9)")

    @property
    def CODE_PAGE_ISO_8859_10(self) -> str:
        return _("Nordic (ISO 8859-10)")

    @property
    def CODE_PAGE_ISO_8859_13(self) -> str:
        return _("Baltic Rim (ISO 8859-13)")

    @property
    def CODE_PAGE_ISO_8859_15(self) -> str:
        return _("Western European (ISO 8859-15)")

    @property
    def PROJECT_INFO_CREATED_BY(self) -> str:
        return _("Created by")

    @property
    def PROJECT_INFO_TOOL_VERSION(self) -> str:
        return _("Tool Version")

    @property
    def PROJECT_INFO_SCHEMA_VERSION(self) -> str:
        return _("Schema Version")

    @property
    def PROJECT_INFO_LAST_MODIFIED(self) -> str:
        return _("Last Modified")

    @property
    def PROJECT_INFO_GUID(self) -> str:
        return _("GUID")

    @property
    def PROJECT_INFO_ID(self) -> str:
        return _("Project ID")

    @property
    def PROJECT_INFO_ORIGINAL_ID(self) -> str:
        return _("Original Project ID")

    @property
    def PROJECT_INFO_MASTER_DATA(self) -> str:
        return _("Master Data (Signed)")

    @property
    def PROJECT_INFO_VALIDATION(self) -> str:
        return _("Validation File")

    @property
    def PROJECT_INFO_CERTIFICATE(self) -> str:
        return _("Project Certificate")

    @property
    def PROJECT_INFO_ARTIFACT_NONE(self) -> str:
        return _("none")

    def PROJECT_INFO_ARTIFACT_PRESENT(self, size: int) -> str:
        return _.plural(
            "present ({size} byte)",
            "present ({size} bytes)",
            size,
        )

    @property
    def PROJECT_INFO_PASSWORD(self) -> str:
        return _("Password")

    @property
    def PROJECT_INFO_PROTECTED(self) -> str:
        return _("Protected")

    @property
    def PROJECT_INFO_NOT_PROTECTED(self) -> str:
        return _("Not protected")

    @property
    def PROJECT_SET_PASSWORD(self) -> str:
        return _("Set Password")

    @property
    def PROJECT_CHANGE_PASSWORD(self) -> str:
        return _("Change Password")

    @property
    def PROJECT_REMOVE_PASSWORD(self) -> str:
        return _("Remove Password")

    @property
    def PROJECT_PASSWORD_TITLE(self) -> str:
        return _("Project Password")

    @property
    def PROJECT_PASSWORD_PROMPT(self) -> str:
        return _(
            "The project and its exports are protected with this password; opening or importing "
            "them asks for it. A password change cannot be undone."
        )

    @property
    def PROJECT_PASSWORD_REPEAT(self) -> str:
        return _("Repeat Password")

    @property
    def PROJECT_PASSWORD_MISMATCH(self) -> str:
        return _("The passwords do not match.")

    @property
    def PROJECT_PASSWORD_REQUIRED(self) -> str:
        return _(
            "A project with KNX Secure devices needs a password: it protects their keys in the "
            "project and in its exports."
        )

    @property
    def PROJECT_PASSWORD_REQUIRED_BY_HISTORY(self) -> str:
        return _(
            "The history of this project still holds keys of KNX Secure devices. Without a "
            "password they would be readable in the project file."
        )

    @property
    def PROJECT_LOG_EMPTY(self) -> str:
        return _("No project log entries")

    @property
    def PROJECT_LOG_COL_DATE(self) -> str:
        return _("Date")

    @property
    def PROJECT_LOG_COL_USER(self) -> str:
        return _("User")

    @property
    def PROJECT_LOG_COL_COMMENT(self) -> str:
        return _("Comment")

    @property
    def PROJECT_LOG_FILTER_HINT(self) -> str:
        return _("Filter log")

    @property
    def PROJECT_LOG_DECRYPT(self) -> str:
        return _("Decrypt Comments")

    @property
    def PROJECT_LOG_EXTRACT(self) -> str:
        return _("Extract from Knx.Ets.Common.dll…")

    @property
    def PROJECT_LOG_DECRYPT_HINT(self) -> str:
        return _(
            "ETS encrypts the log comments. Extract the decryption key from your own ETS "
            "installation's Knx.Ets.Common.dll to read them; nothing is sent anywhere."
        )

    @property
    def PROJECT_LOG_UPLOAD_HINT(self) -> str:
        # Shown in the browser UI, where the assembly is uploaded to the server on its own.
        return _(
            "In the browser, choose Knx.Ets.Common.dll together with log4net.dll from the same "
            "folder."
        )

    @property
    def PROJECT_LOG_NEEDS_LOG4NET(self) -> str:
        return _(
            "Knx.Ets.Common.dll needs log4net.dll from its folder: choose both files together."
        )

    @property
    def PROJECT_LOG_ENCRYPTED(self) -> str:
        return _("Comments are encrypted")

    @property
    def PROJECT_LOG_ENCRYPTED_COMMENT(self) -> str:
        return _("Encrypted")

    @property
    def PROJECT_LOG_EXTRACTING(self) -> str:
        return _("Extracting key…")

    @property
    def PROJECT_LOG_EXTRACT_DONE(self) -> str:
        return _("Key extracted; comments decrypted")

    @property
    def PROJECT_LOG_NO_BACKEND(self) -> str:
        return _(
            "No .NET runtime found (install the .NET SDK, or run on Windows with ETS)."
        )

    @property
    def PROJECT_LOG_DLL_FILTER(self) -> str:
        return _("KNX Common Assembly")

    @property
    def PROJECT_LOG_ALL_FILES(self) -> str:
        return _("All Files")

    @property
    def PROJECT_LOG_CREDIT(self) -> str:
        return _("Based on OpenKNXproducer")

    @property
    def CONFIGURE_ORDER_NUMBER(self) -> str:
        return _("Order Number")

    @property
    def CONFIGURE_DESCRIPTION(self) -> str:
        return _("Description")

    @property
    def GA_COMMENT(self) -> str:
        return _("Comment")

    @property
    def EDITOR_TAB_PARAMETERS(self) -> str:
        return _("Parameters ({count})")

    @property
    def EDITOR_TAB_GROUP_OBJECTS(self) -> str:
        return _("Group Objects ({count})")

    @property
    def EDITOR_TAB_MODULES(self) -> str:
        return _("Channels ({count})")

    @property
    def EDITOR_TAB_DALI(self) -> str:
        return _("DALI (Bus)")

    @property
    def EDITOR_TAB_SIEMENS_DALI(self) -> str:
        return _("DALI (Siemens)")

    @property
    def EDITOR_TAB_GIRA_DALI(self) -> str:
        return _("DALI (Gira)")

    @property
    def EDITOR_TAB_PLUGIN_PARAMS(self) -> str:
        return _("Plugin Config")

    @property
    def PLUGIN_CONFIG_COMPARISON(self) -> str:
        return _("Configuration Comparison")

    @property
    def GENERIC_PLUGIN_NOTE(self) -> str:
        return _(
            "Compare settings with another device or the stored image from the last download."
        )

    @property
    def GENERIC_PLUGIN_NONE(self) -> str:
        return _(
            "No Generic Plug-in description or stored settings were found for this device."
        )

    @property
    def GENERIC_PLUGIN_SUMMARY(self) -> str:
        return _(
            "Matching: {match} · Not matching: {mismatch} · Not checked: {unchecked}"
        )

    @property
    def GENERIC_PLUGIN_LAST_DOWNLOAD(self) -> str:
        return _("Last download: {date}")

    @property
    def GENERIC_PLUGIN_NO_IMAGE(self) -> str:
        return _("No memory image is stored, so the values are not checked.")

    @property
    def GENERIC_PLUGIN_LAYOUT_UNKNOWN(self) -> str:
        return _(
            "The memory image does not fit the layout of the description, so the values are "
            "not checked."
        )

    @property
    def GENERIC_PLUGIN_OTHER_APPLICATION(self) -> str:
        return _("The stored settings name another application ({stored}).")

    @property
    def GENERIC_PLUGIN_ONLY_MISMATCHES(self) -> str:
        return _("Only values that differ from the memory image")

    @property
    def GENERIC_PLUGIN_COL_MEMORY(self) -> str:
        return _("Memory Image")

    @property
    def GENERIC_PLUGIN_MATCH(self) -> str:
        return _("Matches")

    @property
    def GENERIC_PLUGIN_MISMATCH(self) -> str:
        return _("Image holds {value}")

    @property
    def GENERIC_PLUGIN_NOT_IN_MEMORY(self) -> str:
        return _("Not in memory")

    @property
    def GENERIC_PLUGIN_UNCHECKED(self) -> str:
        return _("Not checked")

    @property
    def GENERIC_PLUGIN_GENERAL(self) -> str:
        return _("General")

    @property
    def GENERIC_PLUGIN_SCALED(self) -> str:
        return _("{value} (scaled, raw {raw})")

    @property
    def GENERIC_PLUGIN_SHOW_UNFITTED(self) -> str:
        return _("Show settings for modules not fitted")

    @property
    def GENERIC_PLUGIN_UNFITTED_PAGE(self) -> str:
        return _("{title} (module not fitted)")

    @property
    def GENERIC_PLUGIN_NOT_FITTED(self) -> str:
        return _("Module not fitted")

    @property
    def GENERIC_PLUGIN_UNFITTED_COUNT(self) -> str:
        return _("Settings of modules not fitted: {count}")

    @property
    def GENERIC_PLUGIN_COMPARE_WITH(self) -> str:
        return _("Compare With")

    @property
    def GENERIC_PLUGIN_COMPARE_NONE(self) -> str:
        return _("No comparison")

    @property
    def GENERIC_PLUGIN_COMPARE_DIFFERENCES(self) -> str:
        return _("Settings that differ from {device}: {count}")

    @property
    def GENERIC_PLUGIN_ONLY_DIFFERENCES(self) -> str:
        return _("Only differences")

    @property
    def GENERIC_PLUGIN_COL_OTHER(self) -> str:
        return _("Value on {device}")

    @property
    def GENERIC_PLUGIN_NOT_SHOWN(self) -> str:
        return _("Not shown")

    @property
    def PLUGIN_PARAMS_NO_MAPPING(self) -> str:
        return _(
            "No plugin mapping is available for this device yet. The vendor plugin's "
            "parameters stay unreachable from here."
        )

    @property
    def PLUGIN_PARAMS_EMPTY(self) -> str:
        return _("The application has no static parameters.")

    @property
    def PLUGIN_PARAMS_READONLY_NOTE(self) -> str:
        return _(
            "Read-only view. The hierarchy is a best-effort reconstruction from parameter name "
            "prefixes; names and groupings may be rough. Writing values is not available yet."
        )

    @property
    def PLUGIN_PARAMS_EDIT_NOTE(self) -> str:
        return _(
            "Editable fallback for parameters whose manufacturer plugin is not available here. "
            "The hierarchy is reconstructed from parameter name prefixes; labels and groupings "
            "may be rough. Edits are written to the project and transferred by a normal download."
        )

    @property
    def PLUGIN_PARAMS_FILTER_EMPTY(self) -> str:
        return _("No parameter matches the filter.")

    @property
    def PLUGIN_ACTION_FILE_TOO_LARGE(self) -> str:
        return _("The file is too large.")

    @property
    def PLUGIN_PARAMS_EXPAND_ALL(self) -> str:
        return _("Expand All")

    @property
    def PLUGIN_PARAMS_COLLAPSE_ALL(self) -> str:
        return _("Collapse All")

    @property
    def PLUGIN_PARAMS_COL_NAME(self) -> str:
        return _("Parameter")

    @property
    def PLUGIN_PARAMS_COL_VALUE(self) -> str:
        return _("Value")

    @property
    def PLUGIN_PARAMS_COL_DEFAULT(self) -> str:
        return _("Default")

    @property
    def PLUGIN_PARAMS_PROGRAM_DCA(self) -> str:
        return _("Program DCA State")

    @property
    def PLUGIN_PARAMS_PROGRAM_DCA_HINT(self) -> str:
        return _("Sends the DALI device settings to the gateway as property values.")

    @property
    def PLUGIN_PARAMS_SETUP_HINT(self) -> str:
        return _(
            "This display has no configuration yet. Choose its type and set it up, or load an "
            "LVS project."
        )

    @property
    def PLUGIN_PARAMS_SETUP_TYPE(self) -> str:
        return _("Display Type")

    @property
    def PLUGIN_PARAMS_SETUP_BUTTON(self) -> str:
        return _("Set Up Display")

    @property
    def PLUGIN_PARAMS_LOAD_PRJ(self) -> str:
        return _("Load LVS Project (.prj)…")

    @property
    def PLUGIN_PARAMS_EXPORT_PRJ(self) -> str:
        return _("Export LVS Project (.prj)…")

    @property
    def PLUGIN_PARAMS_PRJ_FILTER(self) -> str:
        return _("LVS project (*.prj)")

    def PLUGIN_PARAMS_PRJ_DONE(self, count: int) -> str:
        return _.plural(
            "Imported the display configuration into {count} device.",
            "Imported the display configuration into {count} devices.",
            count,
        )

    @property
    def PLUGIN_PARAMS_PRJ_FAILED(self) -> str:
        return _("The LVS project could not be imported: {error}")

    @property
    def PLUGIN_PARAMS_PRJ_EXPORTED(self) -> str:
        return _("Exported the display configuration.")

    @property
    def PLUGIN_PARAMS_PRJ_EXPORT_FAILED(self) -> str:
        return _("The LVS project could not be exported: {error}")

    @property
    def PLUGIN_PARAMS_ADD_TO(self) -> str:
        return _("Add to {section}:")

    @property
    def PLUGIN_PARAMS_TYPE(self) -> str:
        return _("Type")

    @property
    def PLUGIN_PARAMS_NAME(self) -> str:
        return _("Name")

    @property
    def PLUGIN_PARAMS_ADD(self) -> str:
        return _("Add")

    @property
    def PLUGIN_PARAMS_NO_ENTRIES(self) -> str:
        return _("No entries.")

    @property
    def PLUGIN_PARAMS_COL_ENTRY(self) -> str:
        return _("Entry")

    @property
    def PLUGIN_PARAMS_COL_DETAILS(self) -> str:
        return _("Details")

    @property
    def PLUGIN_PARAMS_REMOVE(self) -> str:
        return _("Remove")

    @property
    def SIEMENS_DALI_CONNECT_FIRST(self) -> str:
        return _("Connect to a KNX interface to read the Siemens DALI bus.")

    @property
    def SIEMENS_DALI_SCAN_BUS(self) -> str:
        return _("Read DALI Bus")

    @property
    def SIEMENS_DALI_SCANNING(self) -> str:
        return _("Reading the DALI bus from object {object_index}…")

    @property
    def SIEMENS_DALI_NO_SCAN(self) -> str:
        return _("Press 'Read DALI Bus' to list the ECGs on the gateway.")

    @property
    def SIEMENS_DALI2_NO_SCAN(self) -> str:
        return _("Press 'Read from Device' or 'Scan Bus' to list the DALI devices.")

    @property
    def SIEMENS_DALI2_OUTDATED(self) -> str:
        return _("The DALI devices may have other addresses now. Read them again.")

    @property
    def SIEMENS_DALI2_CONFIRM_SCAN(self) -> str:
        return _(
            "The scan may give short addresses to DALI devices that have none. This cannot be undone. Scan the bus?"
        )

    @property
    def SIEMENS_DALI2_CONFIRM_ADDRESS(self) -> str:
        return _(
            "The DALI device with the short address {old} gets the short address {new}. The bus is scanned before and after, which may give short addresses to devices that have none. This cannot be undone. Change the address?"
        )

    def SIEMENS_DALI_PRESENT_COUNT(self, count: int) -> str:
        return _.plural(
            "{count} ECG present on line {line}",
            "{count} ECGs present on line {line}",
            count,
        )

    @property
    def SIEMENS_DALI_COL_SLOT(self) -> str:
        return _("Slot")

    @property
    def SIEMENS_DALI_COL_SHORT_ADDRESS(self) -> str:
        return _("Short Address")

    @property
    def SIEMENS_DALI_COL_TYPE(self) -> str:
        return _("Type")

    @property
    def SIEMENS_DALI_COL_RANDOM(self) -> str:
        return _("Random Address")

    @property
    def SIEMENS_DALI_COL_MIN_DIM(self) -> str:
        return _("Min Dim")

    @property
    def SIEMENS_DALI_COL_COLOUR(self) -> str:
        return _("Colour Temp (K)")

    @property
    def GIRA_DALI_CONNECT_FIRST(self) -> str:
        return _("Connect to a KNX interface to communicate with the DALI gateway.")

    @property
    def GIRA_DALI_SYNC_TO_PROJECT(self) -> str:
        return _("Sync to Project")

    @property
    def GIRA_DALI_SYNC_LABEL(self) -> str:
        return _("Sync Gira DALI configuration to project")

    @property
    def GIRA_DALI_READ_LIVE_STATE(self) -> str:
        return _("Read Live State")

    @property
    def GIRA_DALI_IN_SYNC(self) -> str:
        return _("Bus and project are in sync.")

    @property
    def GIRA_DALI_DIFFERS(self) -> str:
        return _("Bus differs from project.")

    @property
    def GIRA_DALI_NO_BUS_SCAN(self) -> str:
        return _("Press 'Read DALI Bus' to compare against the saved project.")

    @property
    def GIRA_DALI_BUS_PROJECT_ID(self) -> str:
        return _("Bus Project ID")

    @property
    def GIRA_DALI_SAVED_PROJECT_ID(self) -> str:
        return _("Saved Project ID")

    @property
    def GIRA_DALI_CONTROL_DEVICES(self) -> str:
        return _("Control Devices")

    @property
    def GIRA_DALI_STATUS_MATCH(self) -> str:
        return _("Synced")

    @property
    def GIRA_DALI_STATUS_ONLY_BUS(self) -> str:
        return _("Only on bus")

    @property
    def GIRA_DALI_STATUS_ONLY_PROJECT(self) -> str:
        return _("Only in project")

    @property
    def GIRA_DALI_STATUS_CHANGED(self) -> str:
        return _("Changed")

    @property
    def GIRA_DALI_LAMP_ON(self) -> str:
        return _("On")

    @property
    def GIRA_DALI_FAULT_GEAR(self) -> str:
        return _("Gear fault")

    @property
    def GIRA_DALI_FAULT_LAMP(self) -> str:
        return _("Lamp fault")

    @property
    def GIRA_DALI_FAULT_MISSING(self) -> str:
        return _("Missing")

    @property
    def GIRA_DALI_IDENTIFY(self) -> str:
        return _("Identify")

    @property
    def GIRA_DALI_LEARN_SCENE(self) -> str:
        return _("Learn Scene")

    @property
    def GIRA_DALI_PROJECT_EDIT(self) -> str:
        return _("Edit Project Configuration")

    @property
    def GIRA_DALI_EDIT_LABEL(self) -> str:
        return _("Edit Gira DALI configuration")

    @property
    def GIRA_DALI_MOVE_OR_SWAP(self) -> str:
        return _("Move or Swap Short Address")

    @property
    def GIRA_DALI_TARGET_SA(self) -> str:
        return _("Target Short Address")

    @property
    def GIRA_DALI_COMMISSIONING(self) -> str:
        return _("Commissioning")

    @property
    def GIRA_DALI_SEARCH_NEW(self) -> str:
        return _("Search New ECGs")

    @property
    def GIRA_DALI_SEARCH_FULL(self) -> str:
        return _("Full Search ECGs…")

    @property
    def GIRA_DALI_PROGRAM_SHORT_ADDRESSES(self) -> str:
        return _("Program Short Addresses…")

    @property
    def GIRA_DALI_DELETE_GROUPS(self) -> str:
        return _("Delete Group Assignments…")

    @property
    def GIRA_DALI_RESET_EVGS(self) -> str:
        return _("Reset ECGs…")

    @property
    def GIRA_DALI_SEARCH_SENSORS_NEW(self) -> str:
        return _("Search New Control Devices")

    @property
    def GIRA_DALI_SEARCH_SENSORS_FULL(self) -> str:
        return _("Full Search Control Devices…")

    @property
    def GIRA_DALI_RESET_SENSORS(self) -> str:
        return _("Reset Control Devices…")

    @property
    def GIRA_DALI_CONFIRM_SEARCH_FULL(self) -> str:
        return _(
            "Re-discover all ECGs on this DALI line? Existing unreferenced addresses may be reassigned."
        )

    @property
    def GIRA_DALI_CONFIRM_PROGRAM_GROUPS(self) -> str:
        return _("Write the project group assignments to the DALI gateway?")

    @property
    def GIRA_DALI_CONFIRM_PROGRAM_ADDRESSES(self) -> str:
        return _(
            "Write the project short addresses and group assignments to the DALI gateway?"
        )

    @property
    def GIRA_GATEWAY_CONFIRM_ADDRESSES(self) -> str:
        return _("Write the project short addresses to the DALI gateway?")

    @property
    def GIRA_DALI_CONFIRM_DELETE_GROUPS(self) -> str:
        return _("Delete all group assignments on this DALI line?")

    @property
    def GIRA_DALI_CONFIRM_RESET_EVGS(self) -> str:
        return _(
            "Factory reset all ECGs on this DALI line? All short addresses and group assignments will be lost."
        )

    @property
    def GIRA_DALI_CONFIRM_SEARCH_SENSORS_FULL(self) -> str:
        return _("Re-discover all DALI-2 control devices on this line?")

    @property
    def GIRA_DALI_CONFIRM_RESET_SENSORS(self) -> str:
        return _("Factory reset all DALI-2 control devices on this line?")

    @property
    def GIRA_DALI_CONFIRM_SEARCH_NEW(self) -> str:
        return _(
            "The gateway's Project ID differs from the saved project. Search for new ECGs anyway?"
        )

    @property
    def GIRA_DALI_CENTRAL_MODE(self) -> str:
        return _(
            "Central addressing mode is active. Group and single-device assignments are locked."
        )

    @property
    def GIRA_DALI_GATEWAY_BUSY(self) -> str:
        return _("Gateway commissioning is currently busy.")

    @property
    def GIRA_DALI_MAY_BE_LOCKED(self) -> str:
        return _(
            "The DALI line may still be locked. Once the gateway can be reached, run the command again: it releases the lock when it ends."
        )

    @property
    def GIRA_DALI_SEARCH_WITHOUT_NUMBERS(self) -> str:
        return _(
            "The search has ended, but the gateway did not tell how many devices it found. The scan shows what is there."
        )

    @property
    def GIRA_DALI_PROJECT_ID_MISMATCH(self) -> str:
        return _(
            "Bus Project ID differs from the saved project. Confirm before overwriting."
        )

    @property
    def GIRA_DALI_DOWNLOAD_NEEDED(self) -> str:
        return _(
            "Project parameters changed. Download the application to apply changes to the gateway."
        )

    @property
    def GIRA_DALI_ALLOW_MULTI_GROUP(self) -> str:
        return _("Allow multiple group assignments")

    @property
    def GIRA_DALI_ASSIGN(self) -> str:
        return _("Assign")

    @property
    def GIRA_DALI_UNASSIGN(self) -> str:
        return _("Unassign")

    @property
    def GIRA_DALI_AUTO_BLINK(self) -> str:
        return _("Auto-blink selected ECG")

    @property
    def GIRA_DALI_AUTO_IDENTIFY(self) -> str:
        return _("Auto-identify selected control device")

    @property
    def GIRA_DALI_EMERGENCY_IDENT(self) -> str:
        return _("Emergency Ident")

    @property
    def GIRA_DALI_DIM_UP(self) -> str:
        return _("Dim Up")

    @property
    def GIRA_DALI_DIM_DOWN(self) -> str:
        return _("Dim Down")

    @property
    def GIRA_DALI_COMPAT_MODE(self) -> str:
        return _("Compatibility mode")

    @property
    def GIRA_DALI_ADAPT_BRIGHTNESS(self) -> str:
        return _("Adapt brightness")

    @property
    def GIRA_DALI_FLAG_LIMIT_ERROR(self) -> str:
        return _("Limit error")

    @property
    def GIRA_DALI_FLAG_FADE_RUNNING(self) -> str:
        return _("Fading")

    @property
    def GIRA_DALI_FLAG_RESET_STATE(self) -> str:
        return _("Reset state")

    @property
    def GIRA_DALI_FLAG_POWER_CYCLE(self) -> str:
        return _("Power cycle")

    @property
    def GIRA_DALI_SHORT_ADDRESS(self) -> str:
        return _("SA {sa}")

    @property
    def GIRA_DALI_TYPE_FALLBACK(self) -> str:
        return _("Type {code}")

    @property
    def GIRA_DALI_DEVICE_TYPES(self) -> dict[int, str]:
        return {
            0: _("Fluorescent"),
            1: _("Emergency"),
            2: _("Discharge"),
            3: _("Halogen"),
            4: _("Dimmer"),
            5: _("0-10V"),
            6: _("LED"),
            7: _("Switch"),
            8: _("Colour"),
            9: _("Sequencer"),
        }

    @property
    def GIRA_DALI_SINGLE_DEVICE_TYPES(self) -> dict[int, str]:
        return {
            0: _("DT0 Fluorescent"),
            1: _("DT2 Discharge"),
            2: _("DT3 Halogen"),
            3: _("DT4 Incandescent"),
            4: _("DT6 LED"),
            5: _("DT7 Switch"),
            6: _("DT8 Tc"),
            7: _("DT8 RGB"),
            8: _("DT8 RGBW"),
            254: _("Universal"),
        }

    @property
    def GIRA_DALI_INSTANCE_TYPES(self) -> dict[int, str]:
        return {
            0: _("Manufacturer"),
            1: _("Push-button"),
            2: _("Absolute input"),
            3: _("Presence"),
            4: _("Light sensor"),
        }

    @property
    def GIRA_DALI_ERR_GROUP_RANGE(self) -> str:
        return _("Group must be in 1..{max_group}.")

    @property
    def GIRA_DALI_ERR_ECG_IN_SINGLE_DEVICE(self) -> str:
        return _("ECG {sa} is already assigned to a single-device channel.")

    @property
    def GIRA_DALI_ERR_ECG_MULTI_GROUP(self) -> str:
        return _(
            "ECG {sa} is already in group {groups}. "
            "Enable multiple group assignments to add it to another group."
        )

    @property
    def GIRA_DALI_ERR_HIGH_GROUP_LIMIT(self) -> str:
        return _("Group {group} supports at most {max_ecgs} ECGs.")

    @property
    def GIRA_DALI_ERR_NO_DT8_TW(self) -> str:
        return _(
            "ECG {sa} ({device_type}) does not support DT8 colour temperature (TW)."
        )

    @property
    def GIRA_DALI_ERR_NO_DT8_TC(self) -> str:
        return _(
            "ECG {sa} ({device_type}) does not support DT8 colour temperature (Tc)."
        )

    @property
    def GIRA_DALI_ERR_NO_DT8_RGB(self) -> str:
        return _("ECG {sa} ({device_type}) does not support DT8 RGB colour.")

    @property
    def GIRA_DALI_ERR_NO_DT8_RGBW(self) -> str:
        return _("ECG {sa} ({device_type}) does not support DT8 RGBW colour.")

    @property
    def GIRA_DALI_ERR_ECG_IN_GROUPS(self) -> str:
        return _(
            "ECG {sa} is assigned to group {groups}; "
            "unassign it from groups before assigning as a single device."
        )

    @property
    def GIRA_DALI_ERR_SINGLE_TYPE_MISMATCH(self) -> str:
        return _(
            "ECG {sa} ({device_type}) does not match configured type {expected_type}."
        )

    @property
    def GIRA_DALI_ERR_SINGLE_DEVICE_NOT_CONFIGURED(self) -> str:
        return _("Single device {device_no} is not configured on line {line}.")

    @property
    def GIRA_DALI_ERR_SINGLE_DEVICE_IN_USE(self) -> str:
        return _("ECG {sa} is already assigned to single device {device_no}.")

    @property
    def GIRA_DALI_ERR_ECG_NAME_TOO_LONG(self) -> str:
        return _("ECG name exceeds maximum length of {max_bytes} bytes.")

    @property
    def GIRA_DALI_ERR_SENSOR_NAME_TOO_LONG(self) -> str:
        return _("Sensor name exceeds maximum length of {max_bytes} bytes.")

    @property
    def GIRA_DALI_ERR_INVALID_GROUP_NUMBER(self) -> str:
        return _("Invalid DALI group number: {token}.")

    @property
    def GIRA_DALI_ERR_GROUP_NUMBER_RANGE(self) -> str:
        return _("DALI group number must be in 1..{max_group}, got {group}.")

    @property
    def GIRA_DALI_ERR_NO_ECG_NAME_PARAM(self) -> str:
        return _(
            "Device application has no ECG name parameter for line {line} short address {sa}."
        )

    @property
    def GIRA_DALI_ERR_NO_SENSOR_NAME_PARAM(self) -> str:
        return _(
            "Device application has no sensor name parameter for line {line} short address {sa}."
        )

    @property
    def GIRA_DALI_ERR_NO_IBN_PARAMS(self) -> str:
        return _("Device application has no readable Gira IBN parameters.")

    @property
    def GIRA_DALI_ERR_SHORT_ADDRESS_RANGE(self) -> str:
        return _("Short address must be in 0..{max_sa}, got {sa}.")

    @property
    def GIRA_DALI_ERR_DEVICE_NO_RANGE(self) -> str:
        return _("Single device number must be in 1..{max_device}, got {device_no}.")

    @property
    def GA_NO_PROJECT(self) -> str:
        return _("No project")

    @property
    def GA_ASSIGNED_OBJECTS(self) -> str:
        return _("Assigned Objects")

    @property
    def GA_COL_DEVICE(self) -> str:
        return _("Device")

    @property
    def GA_COL_OBJECT(self) -> str:
        return _("Object")

    @property
    def GA_COL_SENDING(self) -> str:
        return _("S")

    @property
    def GA_COL_SENDING_TOOLTIP(self) -> str:
        return _(
            "S = Sending. This object sends its value to the group address; "
            "the others only receive it."
        )

    @property
    def GA_LINK_SHOW_OBJECT(self) -> str:
        return _("Show Group Object")

    @property
    def GA_LINK_REMOVE(self) -> str:
        return _("Remove Link")

    @property
    def GA_LINKS_REMOVE(self) -> str:
        return _("Remove Links…")

    @property
    def GA_LINKS_REMOVE_TITLE(self) -> str:
        return _("Remove Links")

    def GA_LINKS_REMOVE_CONFIRM(self, count: int) -> str:
        return _.plural(
            "Remove the {count} selected link with a group object? This can be undone.",
            "Remove the {count} selected links with group objects? This can be undone.",
            count,
        )

    def GA_NONE_REMOVED(self, count: int) -> str:
        return _.plural(
            "Nothing was removed, as {count} link cannot be removed:",
            "Nothing was removed, as {count} links cannot be removed:",
            count,
        )

    def HISTORY_EV_REMOVE_LINKS(self, count: int) -> str:
        return _.plural(
            "Remove {count} link of a group object",
            "Remove {count} links of group objects",
            count,
        )

    @property
    def GA_ONLY_WITHOUT_LINK(self) -> str:
        # A switch: only the group addresses no group object is linked with are listed.
        return _("Only without a link")

    @property
    def GA_ALL_LINKED(self) -> str:
        return _("Every group address is linked with a group object.")

    @property
    def GA_WITHOUT_LINK_HINT(self) -> str:
        return _(
            "The editor only knows what is in the project. Another program, for example a "
            "visualization, may still use one of these addresses."
        )

    @property
    def GA_USED_ELSEWHERE(self) -> str:
        # A mark: no group object uses the group address, but something else does.
        return _("Used elsewhere")

    @property
    def GA_USE_TUNNEL(self) -> str:
        return _("Tunnel or USB port of {device}")

    @property
    def GA_USE_FUNCTION(self) -> str:
        return _("Building function {name}")

    def GA_DELETE_SEVERAL_USED(self, count: int) -> str:
        return _.plural(
            "{count} of them is used elsewhere, for example by Home Assistant, a tunnel or a "
            "building function.",
            "{count} of them are used elsewhere, for example by Home Assistant, a tunnel or a "
            "building function.",
            count,
        )

    @property
    def GA_OBJECT_OPEN_TOOLTIP(self) -> str:
        return _("Click to open this device in the editor")

    @property
    def CONFIGURE_NO_DEVICES(self) -> str:
        return _("No devices")

    @property
    def CONFIGURE_LOADING_APPLICATION(self) -> str:
        return _("Loading application program…")

    @property
    def CONFIGURE_NO_APPLICATION(self) -> str:
        return _("This product has no application program.")

    @property
    def CONFIGURE_NAME(self) -> str:
        return _("Name")

    @property
    def CONFIGURE_INDIVIDUAL_ADDRESS(self) -> str:
        return _("Individual Address")

    @property
    def BTN_PROGRAM_DEVICE(self) -> str:
        return _("Program Device")

    @property
    def BTN_EVAL_DEVICE(self) -> str:
        return _("Test Programming")

    @property
    def PROGRAM_UNLOAD_TITLE(self) -> str:
        return _("Unload Application Program")

    @property
    def PROGRAM_UNLOAD_TEXT(self) -> str:
        return _(
            "This unloads the application program of the device at {address}. The device "
            "stops working until its application program is downloaded again."
        )

    @property
    def PROGRAM_UNLOAD_ALL_TEXT(self) -> str:
        return _(
            "This unloads the application program of the device at {address} and then resets "
            "its individual address to {unloaded}; for that, its programming button has to be "
            "pressed. The device stops working until it is commissioned again."
        )

    @property
    def PROGRAM_UNLOAD_COUPLER_TEXT(self) -> str:
        return _(
            "This device is a coupler: group telegrams may no longer pass between the lines "
            "until it is programmed again."
        )

    @property
    def BTN_OVERWRITE_ADDRESS(self) -> str:
        return _("Overwrite Address")

    @property
    def PROGRAM_PLUGIN_TITLE(self) -> str:
        return _("Manufacturer's Plugin Not Available")

    @property
    def PROGRAM_SERIAL_USED_TITLE(self) -> str:
        return _("Serial Number Already Used")

    @property
    def CONFIGURE_DOWNLOAD_SCOPE(self) -> str:
        return _("Download")

    @property
    def SCOPE_FULL(self) -> str:
        return _("Full")

    @property
    def SCOPE_APPLICATION(self) -> str:
        return _("Application Program")

    @property
    def SCOPE_UNLOAD(self) -> str:
        return _("Unload")

    @property
    def SCOPE_UNLOAD_ALL(self) -> str:
        return _("Unload Application and Address")

    @property
    def SCOPE_PARTIAL(self) -> str:
        return _("Partial")

    @property
    def DOWNLOAD_PENDING(self) -> str:
        return _("Download pending: {parts}")

    @property
    def DOWNLOAD_PART_LABELS(self) -> dict[str, str]:
        return {
            "individual_address": _("Individual Address"),
            "application_program": _("Application Program"),
            "parameters": _("Parameters"),
            "group_communication": _("Group Addresses"),
            "medium_config": _("Medium Configuration"),
        }

    @property
    def SCOPE_PARAMETERS(self) -> str:
        return _("Partial: Parameters")

    @property
    def SCOPE_GROUP_COMMUNICATION(self) -> str:
        return _("Partial: Group Communication")

    @property
    def SCOPE_INDIVIDUAL_ADDRESS(self) -> str:
        return _("Individual Address")

    @property
    def SCOPE_OVERWRITE_INDIVIDUAL_ADDRESS(self) -> str:
        return _("Overwrite Individual Address")

    @property
    def PROGRAM_ADDRESS_TEXT(self) -> str:
        return _(
            "This writes the individual address {address} to the device whose programming "
            "button is pressed. Continue?"
        )

    @property
    def PROGRAM_OVERWRITE_TEXT(self) -> str:
        return _(
            "This overwrites the individual address of the device at its current address "
            "with {address}. Its programming button does not need to be pressed."
        )

    @property
    def OVERWRITE_CURRENT_ADDRESS(self) -> str:
        return _("Current Individual Address")

    @property
    def OVERWRITE_ADDRESS_INVALID(self) -> str:
        return _("Enter the device's current individual address, e.g. 1.1.5.")

    @property
    def OVERWRITE_ADDRESS_SAME(self) -> str:
        return _("The device already has the individual address {address}.")

    @property
    def SCOPE_INDIVIDUAL_ADDRESS_SERIAL(self) -> str:
        return _("Individual Address via Serial Number")

    @property
    def PROGRAM_ADDRESS_SERIAL_TEXT(self) -> str:
        return _(
            "This writes the individual address {address} to the device with the serial "
            "number {serial}. Its programming button does not need to be pressed."
        )

    @property
    def PROGRAM_USE_SERIAL_NUMBER(self) -> str:
        return _("Use Serial Number")

    @property
    def SERIAL_NUMBER_ALREADY_USED(self) -> str:
        return _("The serial number is already associated with device {device}.")

    @property
    def CONFIGURE_SERIAL_NUMBER(self) -> str:
        return _("Serial Number")

    @property
    def CONFIGURE_LAST_MODIFIED(self) -> str:
        return _("Last Modified")

    @property
    def CONFIGURE_LAST_DOWNLOADED(self) -> str:
        return _("Last Downloaded")

    @property
    def SERIAL_NUMBER_INVALID(self) -> str:
        return _(
            "Enter the serial number as 12 hexadecimal digits, e.g. 0083:7AA2039C."
        )

    @property
    def CONFIGURE_MANUFACTURER(self) -> str:
        return _("Manufacturer")

    @property
    def CONFIGURE_MANUFACTURER_INFO(self) -> str:
        return _("Manufacturer Info")

    @property
    def CONFIGURE_APPLICATION(self) -> str:
        return _("Application")

    @property
    def CONFIGURE_APP_VERSION(self) -> str:
        return _("Application Version")

    @property
    def BTN_READ_DEVICE_INFO(self) -> str:
        return _("Read from Device")

    @property
    def BTN_RESTART_DEVICE(self) -> str:
        return _("Restart")

    @property
    def BTN_PROGRAMMING_MODE(self) -> str:
        return _("Programming Mode")

    @property
    def BTN_PROGRAMMING_LED_ON(self) -> str:
        return _("Switch Programming Mode On")

    @property
    def BTN_PROGRAMMING_LED_OFF(self) -> str:
        return _("Switch Programming Mode Off")

    @property
    def PROGRAMMING_LED_IS_ON(self) -> str:
        return _(
            "The device is in programming mode, its programming LED is on. This ends in {time}."
        )

    @property
    def PROGRAMMING_LED_UNCONFIRMED(self) -> str:
        return _(
            "{device} did not confirm that its programming LED is off. If it is still on, the "
            "device may take the next individual address that is assigned. Check the LED on the "
            "device."
        )

    @property
    def PROGRAMMING_LED_STILL_ON(self) -> str:
        return _(
            "The programming LED of {device} is on and could not be switched off. The device "
            "would take the address meant for another one. Press its programming button, then "
            "try again."
        )

    @property
    def PROGRAMMING_LED_CHECK_FIRST(self) -> str:
        return _(
            "{device} did not confirm that its programming LED is off, and may take the address "
            "meant for another device. Check the LED on the device, then try again."
        )

    @property
    def PROGRAMMING_LED_UNKNOWN_TYPE(self) -> str:
        return _(
            "The programming LED of {address} can't be switched from here: the editor does not "
            "know how for this type of device ({mask}). Press the programming button on the "
            "device instead."
        )

    @property
    def BTN_RESET_DEVICE(self) -> str:
        return _("Reset…")

    @property
    def RESET_POPUP_TITLE(self) -> str:
        return _("Master Reset")

    @property
    def RESET_WARNING(self) -> str:
        return _(
            "Destructive: the device is reset over the bus and must be commissioned again. "
            "In KNX Secure mode this deactivates device security."
        )

    @property
    def RESET_TYPE(self) -> str:
        return _("Reset Type")

    @property
    def RESET_CONFIRM(self) -> str:
        return _("I understand this resets the device")

    @property
    def RESET_EXECUTE(self) -> str:
        return _("Reset Device")

    @property
    def RESET_FACTORY(self) -> str:
        return _("Factory Reset")

    @property
    def RESET_FACTORY_KEEP_IA(self) -> str:
        return _("Factory Reset (Keep Address)")

    @property
    def RESET_IA(self) -> str:
        return _("Reset Individual Address")

    @property
    def RESET_AP(self) -> str:
        return _("Delete Application Program")

    @property
    def RESET_PARAM(self) -> str:
        return _("Reset Parameters")

    @property
    def RESET_LINKS(self) -> str:
        return _("Reset Group Address Links")

    @property
    def RESET_CONFIRMED_RESTART(self) -> str:
        return _("Confirmed Restart")

    @property
    def RESET_NOT_CONFIRMED(self) -> str:
        return _(
            "The reset was sent, but the device did not confirm it. Some devices ignore "
            "this command, others restart without confirming it, so check the device."
        )

    @property
    def RESTART_NOT_CONFIRMED(self) -> str:
        return _(
            "The restart was sent, but the device did not confirm it. Some devices ignore "
            "this command, others restart without confirming it, so check the device. "
            "If it did not restart, use “{button}”."
        )

    @property
    def RESTART_NOT_KNOWN(self) -> str:
        return _(
            "The restart was sent, but the connection was disturbed. Check whether the device "
            "restarted, and restart it again if it did not."
        )

    @property
    def DONE_RESTART_NOT_KNOWN(self) -> str:
        return _(
            "The operation is complete, but the connection was disturbed when the device was "
            "restarted. Check whether the device restarted. If it did not, use “{button}”."
        )

    @property
    def DONE_RESTART_NOT_TAKEN(self) -> str:
        return _(
            "The operation is complete, but the device did not take the restart and is still "
            "running as before. Use “{button}”. If that does not help, disconnect the device "
            "from the bus for a moment."
        )

    @property
    def RESET_REFUSED(self) -> str:
        return _("The device refused the reset (error code {code}).")

    @property
    def RESET_REFUSED_ACCESS(self) -> str:
        return _("The device refused the reset: access denied.")

    @property
    def RESET_REFUSED_TYPE(self) -> str:
        return _("The device refused the reset: it does not support this reset type.")

    @property
    def READOUT_NEEDS_ADDRESS(self) -> str:
        return _("Set an individual address and connect to the bus first")

    @property
    def PROGRAM_COMPARE_MATCHES(self) -> str:
        return _("The reported value matches {devices} in this project.")

    @property
    def READOUT_MASK(self) -> str:
        return _("Mask Version")

    @property
    def READOUT_SERIAL(self) -> str:
        return _("Serial Number")

    @property
    def READOUT_ORDER(self) -> str:
        return _("Order Info")

    @property
    def READOUT_HARDWARE(self) -> str:
        return _("Hardware Type")

    @property
    def READOUT_STATUS(self) -> str:
        return _("Status")

    @property
    def READOUT_STATUS_OK(self) -> str:
        return _("no fault reported")

    @property
    def READOUT_VERSION_MISMATCH(self) -> str:
        return _("differs from project V{version} — program to apply")

    @property
    def READOUT_DIFFERS_FROM_PROJECT(self) -> str:
        return _("differs from the project: {value}")

    @property
    def READOUT_REPLACED_IN_PROJECT(self) -> str:
        return _("now in the project instead of {value}")

    @property
    def CONFIGURE_SCHEMA_VERSION(self) -> str:
        return _("Schema Version")

    @property
    def CONFIGURE_PRODUCT(self) -> str:
        return _("Product")

    @property
    def CONFIGURE_PRODUCT_REF(self) -> str:
        return _("Product Ref")

    @property
    def CONFIGURE_PROGRAM_REF(self) -> str:
        return _("Program Ref")

    @property
    def CONFIGURE_IP_CONFIG(self) -> str:
        return _("IP Configuration")

    @property
    def CONFIGURE_IP_AUTOMATIC(self) -> str:
        return _("Obtain an IP address automatically")

    @property
    def CONFIGURE_IP_STATIC(self) -> str:
        return _("Use a static IP address")

    @property
    def CONFIGURE_IP_ASSIGNED(self) -> str:
        return _("Assigned IP Address")

    @property
    def CONFIGURE_IP_UNKNOWN(self) -> str:
        return _("Unknown")

    @property
    def CONFIGURE_IP_INVALID(self) -> str:
        return _("An invalid IP address was specified.")

    # Why a value of the IP settings is never right; Health names the device before it.
    @property
    def IP_MULTICAST(self) -> str:
        return _("{address} is a multicast address, not a device address")

    @property
    def IP_LOOPBACK(self) -> str:
        return _("{address} is a loopback address, not a device address")

    @property
    def IP_BROADCAST(self) -> str:
        return _("{address} is a broadcast address, not a device address")

    @property
    def IP_UNSPECIFIED(self) -> str:
        return _("{address} is not a device address")

    @property
    def IP_INVALID_MASK(self) -> str:
        return _("{mask} is not a valid subnet mask")

    @property
    def CONFIGURE_IP_ADDRESS(self) -> str:
        return _("IP Address")

    @property
    def CONFIGURE_IP_SUBNET(self) -> str:
        return _("Subnet Mask")

    @property
    def CONFIGURE_IP_GATEWAY(self) -> str:
        return _("Default Gateway")

    @property
    def CONFIGURE_IP_MAC(self) -> str:
        return _("MAC Address")

    @property
    def CONFIGURE_OPEN_MANUAL(self) -> str:
        return _("Download PDF Manual")

    @property
    def CONFIGURE_OPEN_MANUAL_BUSY(self) -> str:
        return _("Searching Manual…")

    @property
    def CONFIGURE_OPEN_MANUAL_HINT(self) -> str:
        return _(
            "Find this device's manual (via the KNX device database, else a manufacturer search) "
            "and open it in your browser. Best effort - opens the KNX device search if no direct "
            "document is found."
        )

    @property
    def CONFIGURE_UPDATE_BUTTON(self) -> str:
        return _("Update to V{version}")

    @property
    def CHANGE_APPLICATION(self) -> str:
        return _("Change Application Program")

    @property
    def UPDATE_APPLICATION_VERSION(self) -> str:
        return _("Update Application Program Version")

    @property
    def BTN_UPDATE(self) -> str:
        return _("Update")

    @property
    def PASTING(self) -> str:
        return _("Pasting…")

    @property
    def COPYING(self) -> str:
        return _("Copying…")

    @property
    def DUPLICATING_DEVICE(self) -> str:
        return _("Duplicating the device…")

    @property
    def UPDATING_APPLICATION(self) -> str:
        return _("Updating the application program…")

    @property
    def CHANGING_APPLICATION(self) -> str:
        return _("Changing the application program…")

    @property
    def CHANGE_APP_CONFIRM(self) -> str:
        # A list of what is lost follows, e.g. "Parameters (12)", "Group Address Links (3)".
        return _(
            "Change '{name}' to {program}? The device starts with the defaults of that "
            "application program and loses what is listed below. This can be undone."
        )

    @property
    def CHANGE_APP_LOSS_OBJECTS(self) -> str:
        return _("Settings of Group Objects ({count})")

    @property
    def CHANGE_APP_LOSS_CHANNELS(self) -> str:
        return _("Names of Channels ({count})")

    @property
    def CHANGE_APP_FAILED(self) -> str:
        return _("Changing the application program failed")

    @property
    def UPDATE_APP_FAILED(self) -> str:
        return _("Updating the application program failed")

    @property
    def CONFIGURE_COPIED(self) -> str:
        return _("Copied")

    @property
    def CONFIGURE_COPY_HINT(self) -> str:
        return _("Click to copy")

    @property
    def CONFIGURE_PARAM_FILTER_HINT(self) -> str:
        return _("Filter parameters…")

    def CONFIGURE_APPLY_ALL(self, count: int) -> str:
        return _.plural(
            "Apply Changes to {count} Identical Device",
            "Apply Changes to All {count} Identical Devices",
            count,
        )

    @property
    def CONFIGURE_APPLY_ALL_CHANNELS(self) -> str:
        return _("Apply Changes to All Channels")

    def CHANNEL_EDIT_RESULT(self, applied: int, left_out: list[str]) -> str:
        """What "Apply Changes to All Channels" did: in how many other channels the value was
        set, and the names of those that keep theirs."""
        lines: list[str] = []
        if applied:
            lines.append(
                _.plural(
                    "Also changed in {count} other channel",
                    "Also changed in {count} other channels",
                    applied,
                ).format(count=applied)
            )
        if left_out:
            lines.append(
                _.plural(
                    "Not changed in {count} channel: {channels}",
                    "Not changed in {count} channels: {channels}",
                    len(left_out),
                ).format(count=len(left_out), channels=", ".join(left_out))
            )
        return "\n".join(lines) or _("No matching parameter found in other channels")

    def DEVICES_LEFT_OUT(self, devices: list[str]) -> str:
        """The devices that did not take the value of an edit of several devices (the first of
        a long list)."""
        shown, more = devices[:10], len(devices) - 10
        text = _.plural(
            "Not changed in {count} device: {devices}",
            "Not changed in {count} devices: {devices}",
            len(devices),
        ).format(count=len(devices), devices=", ".join(shown))
        if more <= 0:
            return text
        return f"{text}\n{self.PARAMETER_REMOVED_LINKS_MORE.format(count=more)}"

    def CONFIGURE_MULTI_EDIT(self, count: int) -> str:
        return _.plural(
            "Editing {count} device — edits apply to all, diverging values show "
            "<differs>",
            "Editing {count} devices — edits apply to all, diverging values show "
            "<differs>",
            count,
        )

    @property
    def CONFIGURE_HARDWARE(self) -> str:
        return _("Hardware")

    @property
    def CONFIGURE_FIRMWARE(self) -> str:
        return _("Firmware")

    @property
    def CONFIGURE_PARAMETERS(self) -> str:
        return _("Parameters ({count})")

    @property
    def CONFIGURE_COM_FLAGS(self) -> str:
        return _("Com Flags ({count})")

    @property
    def CONFIGURE_LOAD_PROCEDURES(self) -> str:
        return _("Load Procedures ({count})")

    @property
    def BTN_PREVIEW_MEMORY(self) -> str:
        return _("Preview Memory")

    @property
    def PREVIEW_MEMORY_HINT(self) -> str:
        return _("Show the memory a download writes, segment by segment")

    @property
    def CONFIGURE_MEMORY_PREVIEW(self) -> str:
        return _("Memory Preview")

    @property
    def MEMORY_LOAD_REF_TITLE(self) -> str:
        return _("Load Reference File")

    @property
    def MEMORY_SAVE_DUMP_TITLE(self) -> str:
        return _("Save Memory Dump")

    @property
    def MEMORY_SAVE(self) -> str:
        return _("Save…")

    @property
    def MEMORY_READ(self) -> str:
        return _("Read from Device Memory")

    @property
    def MEMORY_COMPARE_LIVE(self) -> str:
        return _("Compared with device memory read in this session.")

    @property
    def MEMORY_COMPARE_HINT(self) -> str:
        return _("Compare device memory without changing the saved configuration.")

    @property
    def MEMORY_LAYOUT_CHANGED(self) -> str:
        return _("Memory layout changed during the read. Read again to compare.")

    @property
    def MEMORY_SHOW_DEVICE(self) -> str:
        return _("Show device memory")

    @property
    def MEMORY_READ_HINT(self) -> str:
        return _(
            "Read this segment from the device and compare it with the image. Writes nothing."
        )

    @property
    def MEMORY_DIFF(self) -> str:
        return _("Diff…")

    @property
    def MEMORY_CLEAR_DIFF(self) -> str:
        return _("Clear Diff")

    @property
    def MEMORY_FILE_FILTER(self) -> str:
        return _("Memory Dumps (*.bin)")

    @property
    def MEMORY_ALL_FILES(self) -> str:
        return _("All Files")

    def MEMORY_BYTES(self, count: int) -> str:
        return _.plural(
            "{count} byte",
            "{count} bytes",
            count,
        )

    @property
    def MEMORY_NO_SEGMENTS(self) -> str:
        return _("No memory segments.")

    @property
    def MEMORY_ENCODE_FAILED(self) -> str:
        return _("Cannot encode memory image: {error}")

    @property
    def MEMORY_FILE_FAILED(self) -> str:
        return _("The file could not be read or written: {error}")

    @property
    def PREFLIGHT_RESULT_TITLE(self) -> str:
        return _("Programming Test Result")

    @property
    def PREFLIGHT_FAILED(self) -> str:
        return _("Evaluation failed")

    @property
    def PREFLIGHT_NO_CHANGES_MADE(self) -> str:
        return _(
            "Read-only test: compares what a download would write with what is on the "
            "device. Nothing is written to the device."
        )

    @property
    def PREFLIGHT_NOT_DOWNLOADED(self) -> str:
        return _(
            "Cannot run: the project was changed since it was opened, and something "
            "is still to be downloaded for this device. Download it, undo the changes "
            "of this session, or reopen the project."
        )

    @property
    def PREFLIGHT_EDIT_NOT_LISTED(self) -> str:
        return _(
            "Cannot run: a change since the project was opened can concern this "
            "device, although it is not marked as to be downloaded. Run a full "
            "download, undo the changes of this session, or reopen the project."
        )

    @property
    def PREFLIGHT_NO_CONNECTION(self) -> str:
        # {menu}: the label of the Gateway menu
        return _(
            "Cannot run: no KNX connection. Connect to a gateway ({menu} menu) "
            "and make sure the device is reachable at its individual address."
        )

    @property
    def PREFLIGHT_MATCH(self) -> str:
        return _("Match: all compared memory bytes and properties match the device.")

    @property
    def PREFLIGHT_NOTHING_COMPARED(self) -> str:
        return _(
            "Nothing was compared, so the test cannot tell whether the device matches."
        )

    @property
    def PREFLIGHT_INCOMPLETE(self) -> str:
        return _(
            "Not everything could be compared. What was compared shows no configured "
            "difference."
        )

    @property
    def PREFLIGHT_OUTDATED(self) -> str:
        return _(
            "The project or the device was changed since this test started. Run the test "
            "again for a current result."
        )

    @property
    def PREFLIGHT_STATUS_NOT_READ(self) -> str:
        return _("Not fully read")

    @property
    def PREFLIGHT_STATUS_NOT_COMPARED(self) -> str:
        return _("Not compared")

    @property
    def PREFLIGHT_FUNCTION_LABEL(self) -> str:
        return _("Object {object} function property {property}")

    @property
    def PREFLIGHT_FUNCTION_TOOLTIP(self) -> str:
        return _(
            "The download calls this function of the device. The test does not call it, "
            "as that can change the device."
        )

    @property
    def PREFLIGHT_NOT_LOADED(self) -> str:
        # The parts with their load states follow in the next lines.
        return _(
            "Not loaded: the device does not run this configuration, even if its "
            "memory matches. A full download loads these parts:"
        )

    @property
    def PREFLIGHT_WOULD_CHANGE(self) -> str:
        # {bytes}: PREFLIGHT_BYTES_DIFFER, {locations}: PREFLIGHT_LOCATIONS.
        return _("Mismatch: {bytes} from the device in {locations}.")

    def PREFLIGHT_BYTES_DIFFER(self, count: int) -> str:
        return _.plural("{count} byte differs", "{count} bytes differ", count)

    def PREFLIGHT_LOCATIONS(self, count: int) -> str:
        return _.plural("{count} location", "{count} locations", count)

    @property
    def PREFLIGHT_SUMMARY_COUNTS(self) -> str:
        return _("{matched} matched, {changed} would change")

    @property
    def PREFLIGHT_POWERTOOL_NOTE(self) -> str:
        return _("Unused reserved memory and PID 27 length/CRC are not compared.")

    @property
    def POWERTOOL_LED(self) -> str:
        return _("LED")

    @property
    def POWERTOOL_UPPER(self) -> str:
        return _("Upper / Rocker")

    @property
    def POWERTOOL_LOWER(self) -> str:
        return _("Lower")

    @property
    def PREFLIGHT_ETS6_NOTE(self) -> str:
        return _(
            "Only meaningful for a device last programmed with ETS 6: one programmed "
            "with ETS 5 stores its data in another layout and shows large false "
            "differences."
        )

    @property
    def PREFLIGHT_ETS5_HINT(self) -> str:
        return _(
            "If whole tables differ, the device was possibly last programmed with ETS "
            "5 (another layout). If only values differ, it holds another "
            "configuration."
        )

    @property
    def PREFLIGHT_COL_LOCATION(self) -> str:
        return _("Location")

    @property
    def PREFLIGHT_COL_SIZE(self) -> str:
        return _("Size")

    @property
    def PREFLIGHT_COL_STATUS(self) -> str:
        return _("Status")

    @property
    def PREFLIGHT_COL_CHANGED(self) -> str:
        return _("Changed")

    @property
    def PREFLIGHT_STATUS_MATCH(self) -> str:
        return _("Match")

    @property
    def PREFLIGHT_STATUS_CHANGE(self) -> str:
        return _("Would change")

    @property
    def PREFLIGHT_STATUS_RUNTIME(self) -> str:
        return _("Device-managed")

    @property
    def PREFLIGHT_RUNTIME_TOOLTIP(self) -> str:
        return _(
            "System byte the device sets itself at runtime (e.g. a download "
            "detection byte reset by the application after a download). A "
            "difference here is expected and does not indicate a bad download."
        )

    def PREFLIGHT_RUNTIME_NOTE(self, bytes: int) -> str:
        return _.plural(
            "Plus {bytes} device-managed runtime byte (expected, benign)",
            "Plus {bytes} device-managed runtime bytes (expected, benign)",
            bytes,
        )

    @property
    def PREFLIGHT_ONLY_BENIGN(self) -> str:
        return _(
            "No configured differences: the device already carries this "
            "configuration. The differences below are benign (see notes)."
        )

    @property
    def PREFLIGHT_STATUS_DEFAULT(self) -> str:
        return _("Sets default")

    @property
    def PREFLIGHT_DEFAULT_TOOLTIP(self) -> str:
        return _(
            "This byte is written for a neighbouring parameter; the differing bit is "
            "not driven by any active parameter and is only reset to the application "
            "default. The device holds an older value (e.g. from a previous "
            "configuration or mode) that programming will normalise. Benign."
        )

    @property
    def PREFLIGHT_FIXED_TOOLTIP(self) -> str:
        return _(
            "The load procedure writes this fixed value for every application; no "
            "parameter sets it. The device's application may keep its own value here "
            "(e.g. from its parameters in memory), so a difference does not mean that "
            "the device needs programming."
        )

    def PREFLIGHT_DEFAULT_NOTE(self, bytes: int) -> str:
        return _.plural(
            "Plus {bytes} byte reset to the application default (the device holds an "
            "older value; benign, will be normalised on programming)",
            "Plus {bytes} bytes reset to the application default (the device holds an "
            "older value; benign, will be normalised on programming)",
            bytes,
        )

    @property
    def PREFLIGHT_EXPORT(self) -> str:
        return _("Export…")

    @property
    def PREFLIGHT_TEXT_FILES(self) -> str:
        return _("Text Files")

    @property
    def PREFLIGHT_ALL_FILES(self) -> str:
        return _("All Files")

    @property
    def PREFLIGHT_EXPORT_TITLE(self) -> str:
        return _("Export Programming Test Result")

    @property
    def PREFLIGHT_MEM_LABEL(self) -> str:
        return _("Memory {address}")

    @property
    def PREFLIGHT_USER_MEM_LABEL(self) -> str:
        return _("User memory {address}")

    @property
    def PREFLIGHT_FILTER_TABLE_LABEL(self) -> str:
        return _("Filter table {address}")

    @property
    def PREFLIGHT_PROP_LABEL(self) -> str:
        return _("Object {object} property {property}")

    # The differences of a programming test by setting, link and group object.
    @property
    def PREFLIGHT_TAB_DIFFERENCES(self) -> str:
        return _("Differences ({count})")

    @property
    def PREFLIGHT_TAB_MEMORY(self) -> str:
        return _("Memory ({count})")

    @property
    def PREFLIGHT_COL_SETTING(self) -> str:
        return _("Setting")

    @property
    def PREFLIGHT_COL_DEVICE(self) -> str:
        return _("In the Device")

    @property
    def PREFLIGHT_COL_PROJECT(self) -> str:
        return _("In the Project")

    # {name}: a parameter the parameter view does not show.
    @property
    def PREFLIGHT_HIDDEN_SETTING(self) -> str:
        return _("{name} (not shown in the parameters)")

    @property
    def PREFLIGHT_ON(self) -> str:
        return _("On")

    @property
    def PREFLIGHT_OFF(self) -> str:
        return _("Off")

    # {bytes}: what the device holds, in hex (0x1f).
    @property
    def PREFLIGHT_NO_VALUE(self) -> str:
        return _("{bytes} (not a valid value)")

    # What the device holds there, which it did not return.
    @property
    def PREFLIGHT_NOT_READ(self) -> str:
        return _("Not read")

    # {bytes}: the part of the setting the download writes, as the device holds it, in hex.
    @property
    def PREFLIGHT_PARTLY(self) -> str:
        return _("{bytes} (only part of the value)")

    @property
    def PREFLIGHT_SHARED_TOOLTIP(self) -> str:
        return _(
            "Other settings use the same place in the device's memory. If the device is set up "
            "differently, the value shown belongs to one of them."
        )

    @property
    def PREFLIGHT_OBJECT(self) -> str:
        return _("Group object {number}: {name}")

    @property
    def PREFLIGHT_OBJECT_NUMBER(self) -> str:
        return _("Group object {number}")

    # {object}: PREFLIGHT_OBJECT or PREFLIGHT_OBJECT_NUMBER.
    @property
    def PREFLIGHT_OBJECT_FLAGS(self) -> str:
        return _("{object} (flags, priority, length)")

    # A group address of the device's table no group object is linked to.
    @property
    def PREFLIGHT_ADDRESS(self) -> str:
        return _("Group address {address}")

    @property
    def PREFLIGHT_ONLY_DEVICE(self) -> str:
        return _("Only in the device")

    @property
    def PREFLIGHT_ONLY_PROJECT(self) -> str:
        return _("Only in the project")

    # How a linked group object uses the group address.
    @property
    def PREFLIGHT_LINK_SENDING(self) -> str:
        return _("Sends on it")

    @property
    def PREFLIGHT_LINK_RECEIVING(self) -> str:
        return _("Only receives")

    # {location}: PREFLIGHT_MEM_LABEL or another place.
    @property
    def PREFLIGHT_UNASSIGNED(self) -> str:
        return _("Not assigned to a setting: {location}")

    @property
    def DEVICE_FILTER_HINT(self) -> str:
        return _("Filter devices (name, address)…")

    @property
    def TOPOLOGY_FILTER_HINT(self) -> str:
        return _("Filter devices by address, name or description…")

    @property
    def DEVICE_EMPTY_HINT(self) -> str:
        # {menu}: the label of the File menu
        return _(
            "No devices. Open or import a project ({menu} menu), "
            "or right-click here to add an area."
        )

    @property
    def GA_FILTER_HINT(self) -> str:
        return _("Filter group addresses (address, name)…")

    @property
    def GA_TREE_FILTER_HINT(self) -> str:
        return _("Filter group addresses by address, name or description…")

    @property
    def SPACES_FILTER_HINT(self) -> str:
        return _("Filter rooms, devices, functions, descriptions…")

    @property
    def BACKBONE_LINE_NAME(self) -> str:
        # The name a backbone line without one is shown with ("IP backbone line").
        return _("{medium} backbone line")

    @property
    def MAIN_LINE_NAME(self) -> str:
        # The name a main line without one is shown with ("TP main line").
        return _("{medium} main line")

    @property
    def LINE_NAME(self) -> str:
        # The name a line (not a main line) without one is shown with ("TP line").
        return _("{medium} line")

    @property
    def DEVICE_UNASSIGNED(self) -> str:
        return _("Unassigned ({count})")

    @property
    def TOPOLOGY_ADD_AREAS_ITEM(self) -> str:
        # The menu of the topology's empty space.
        return _("Add Areas…")

    @property
    def TOPOLOGY_ADD_AREAS(self) -> str:
        # An item of the "Add" submenu of the topology.
        return _("Areas…")

    @property
    def TOPOLOGY_ADD_LINES(self) -> str:
        return _("Lines…")

    @property
    def TOPOLOGY_ADD_SEGMENTS(self) -> str:
        return _("Segments…")

    @property
    def TOPOLOGY_TITLE_AREAS(self) -> str:
        return _("Add Areas")

    @property
    def TOPOLOGY_TITLE_LINES(self) -> str:
        return _("Add Lines")

    @property
    def TOPOLOGY_TITLE_SEGMENTS(self) -> str:
        return _("Add Segments")

    @property
    def ADD_LIMIT_REACHED(self) -> str:
        return _("The limit to add was reached.")

    @property
    def ADD_NO_LINE_MEDIUM(self) -> str:
        return _(
            "Cannot add any line to the area {area} because of topology constraints. "
            "Please check the medium type of the backbone and main lines."
        )

    def HISTORY_EV_ADDED_AREAS(self, count: int) -> str:
        return _.plural(
            "Added {count} area to '{target}'.",
            "Added {count} areas to '{target}'.",
            count,
        )

    def HISTORY_EV_ADDED_LINES(self, count: int) -> str:
        return _.plural(
            "Added {count} line to '{target}'.",
            "Added {count} lines to '{target}'.",
            count,
        )

    def HISTORY_EV_ADDED_SEGMENTS(self, count: int) -> str:
        return _.plural(
            "Added {count} segment to '{target}'.",
            "Added {count} segments to '{target}'.",
            count,
        )

    def HISTORY_EV_ADDED_BUILDING_PARTS(self, count: int) -> str:
        return _.plural(
            "Added {count} building part to '{target}'.",
            "Added {count} building parts to '{target}'.",
            count,
        )

    def HISTORY_EV_ADDED_TRADES(self, count: int) -> str:
        return _.plural(
            "Added {count} trade to '{target}'.",
            "Added {count} trades to '{target}'.",
            count,
        )

    def HISTORY_EV_ADDED_FUNCTIONS(self, count: int) -> str:
        return _.plural(
            "Added {count} function to '{target}'.",
            "Added {count} functions to '{target}'.",
            count,
        )

    def HISTORY_EV_ADDED_GROUP_RANGES(self, count: int) -> str:
        return _.plural(
            "Added {count} group range to '{target}'.",
            "Added {count} group ranges to '{target}'.",
            count,
        )

    def HISTORY_EV_ADDED_MAIN_GROUPS(self, count: int) -> str:
        return _.plural(
            "Added {count} main group to '{target}'.",
            "Added {count} main groups to '{target}'.",
            count,
        )

    def HISTORY_EV_ADDED_MIDDLE_GROUPS(self, count: int) -> str:
        return _.plural(
            "Added {count} middle group to '{target}'.",
            "Added {count} middle groups to '{target}'.",
            count,
        )

    def HISTORY_EV_ADDED_GROUP_ADDRESSES(self, count: int) -> str:
        return _.plural(
            "Added {count} group address to '{target}'.",
            "Added {count} group addresses to '{target}'.",
            count,
        )

    @property
    def CONTEXT_DELETE(self) -> str:
        return _("Delete")

    @property
    def CONTEXT_COPY_DEVICE_ADDRESS(self) -> str:
        # A device's menu: its individual address to the clipboard.
        return _("Copy Individual Address")

    @property
    def CONTEXT_COPY_GROUP_ADDRESS(self) -> str:
        # A group address's menu: its address (e.g. "1/2/3") to the clipboard.
        return _("Copy Group Address")

    @property
    def CONTEXT_COPY_NAME(self) -> str:
        # Any tree row's menu: the element's own name to the clipboard.
        return _("Copy Name")

    @property
    def CONTEXT_COPY_PATH(self) -> str:
        # Any tree row's menu: the element's full path (names joined with "/") to the clipboard.
        return _("Copy Path")

    @property
    def CONTEXT_DUPLICATE(self) -> str:
        return _("Duplicate")

    @property
    def CONTEXT_COPY_CONFIG(self) -> str:
        return _("Copy Configuration")

    @property
    def CONTEXT_COMPARE_DEVICE(self) -> str:
        return _("Compare with…")

    @property
    def CONTEXT_SHOW_IN_BUS_DIAGRAM(self) -> str:
        return _("Show in Bus Diagram")

    @property
    def COMPARE_TITLE(self) -> str:
        return _("Compare Devices")

    @property
    def COMPARE_NEED_TWO(self) -> str:
        return _("Open a project with at least two devices to compare.")

    @property
    def COMPARE_SELECT_DEVICE(self) -> str:
        return _("Select a device")

    @property
    def COMPARE_CHOOSE_TWO(self) -> str:
        return _("Select the two devices to compare.")

    @property
    def COMPARE_LOADING(self) -> str:
        return _("Loading application programs… {done}/{total}")

    @property
    def COMPARE_ONLY_DIFF(self) -> str:
        return _("Only differences")

    @property
    def COMPARE_COPY(self) -> str:
        return _("Copy")

    @property
    def COMPARE_FILTER_HINT(self) -> str:
        return _("Filter devices by address, name or description…")

    def COMPARE_SUMMARY(self, count: int) -> str:
        return _.plural(
            "{count} difference",
            "{count} differences",
            count,
        )

    @property
    def COMPARE_SECTION_HEADER(self) -> str:
        return _("Device")

    @property
    def COMPARE_SECTION_PARAMETERS(self) -> str:
        return _("Parameters")

    @property
    def COMPARE_SECTION_COM_OBJECTS(self) -> str:
        return _("Group Objects")

    @property
    def COMPARE_NO_DIFFERENCES(self) -> str:
        return _("No differences")

    @property
    def COMPARE_COL_FIELD(self) -> str:
        return _("Field")

    @property
    def COMPARE_COL_A(self) -> str:
        return _("Device A")

    @property
    def COMPARE_COL_B(self) -> str:
        return _("Device B")

    @property
    def CONTEXT_PASTE_CONFIG(self) -> str:
        return _("Paste Configuration")

    @property
    def CONFIG_DIALOG_TITLE(self) -> str:
        return _("Copy Configuration")

    @property
    def CONFIG_PASTE_INTO(self) -> str:
        return _("Paste configuration onto '{name}':")

    def CONFIG_PASTE_INTO_MULTI(self, count: int) -> str:
        return _.plural(
            "Paste configuration onto {count} selected device:",
            "Paste configuration onto {count} selected devices:",
            count,
        )

    @property
    def CONFIG_DUPLICATE_OF(self) -> str:
        return _("Duplicate '{name}':")

    @property
    def CONFIG_INCLUDE_PARAMS(self) -> str:
        return _("Parameters")

    @property
    def CONFIG_INCLUDE_OBJECTS(self) -> str:
        return _("Group object settings")

    @property
    def CONFIG_INCLUDE_FLAGS(self) -> str:
        return _("Group object flags")

    @property
    def CONFIG_INCLUDE_LINKS(self) -> str:
        return _("Group Address Links")

    @property
    def CONFIG_NO_LINKS_OTHER_PROJECT(self) -> str:
        # Below the disabled "Group Address Links" of a paste.
        return _(
            "The configuration was copied in another project, or before this project was opened "
            "again: its group address links cannot be pasted."
        )

    @property
    def COPY_LOST_PLUGIN_DATA(self) -> str:
        # {name}: the technical name of the data in the project, e.g. BLOB_PARA
        return _("Plugin data {name}")

    @property
    def COPY_LOST_DALI_DEVICES(self) -> str:
        # What a copy of a DALI gateway does not get: the ballasts and sensors on its DALI line.
        return _("Found DALI devices and their assignments")

    @property
    def COPY_NOT_COPIED(self) -> str:
        # {items}: what a copy of a device does not have, with the name of the device
        return _("Not copied: {items}")

    @property
    def COPY_NEW_IP(self) -> str:
        # {items}: the fixed IP addresses copies got, each with the name of the device
        return _(
            "New fixed IP: {items}. Only checked within the project, not in the network."
        )

    @property
    def CONFIG_PASTE_BTN(self) -> str:
        return _("Paste")

    @property
    def CONFIG_DUPLICATE_BTN(self) -> str:
        return _("Duplicate")

    @property
    def DEVICE_DELETE_TITLE(self) -> str:
        return _("Delete Device")

    @property
    def DEVICE_DELETE_TITLE_SEVERAL(self) -> str:
        return _("Delete Devices")

    @property
    def DEVICE_DELETE_CONFIRM(self) -> str:
        return _(
            "Delete '{name}'? Its group objects and group-address links are removed and its "
            "individual address is freed. This can be undone."
        )

    def DEVICE_DELETE_CONFIRM_SEVERAL(self, count: int) -> str:
        return _.plural(
            "Delete the {count} selected device? Its group objects and group-address "
            "links are removed and its individual address is freed. This can be undone.",
            "Delete the {count} selected devices? Their group objects and "
            "group-address links are removed and their individual addresses are freed. "
            "This can be undone.",
            count,
        )

    @property
    def TOPOLOGY_DELETE_CONFIRM(self) -> str:
        return _("Delete '{name}' and every device in it? This can be undone.")

    def DELETE_LOADED_KEYS(self, count: int) -> str:
        return _.plural(
            "This also deletes the KNX Secure key of {count} device that was downloaded "
            "securely. Without its key, the device can only be used again after a reset by "
            "hand. Keep a copy of the project, or unload or reset the device first.",
            "This also deletes the KNX Secure keys of {count} devices that were downloaded "
            "securely. Without its key, a device can only be used again after a reset by "
            "hand. Keep a copy of the project, or unload or reset these devices first.",
            count,
        )

    def HISTORY_EV_REMOVE_DEVICES(self, count: int) -> str:
        return _.plural(
            "Remove {count} device",
            "Remove {count} devices",
            count,
        )

    @property
    def BTN_ADD(self) -> str:
        return _("Add")

    @property
    def BTN_OK(self) -> str:
        return _("OK")

    @property
    def BTN_SAVE(self) -> str:
        return _("Save")

    @property
    def BTN_LOAD(self) -> str:
        return _("Load")

    @property
    def COPY_LOG(self) -> str:
        return _("Copy Log")

    @property
    def BTN_CANCEL(self) -> str:
        return _("Cancel")

    @property
    def GA_ADD_MAIN_GROUPS(self) -> str:
        return _("Add Main Groups…")

    @property
    def GA_ADD_MIDDLE_GROUPS(self) -> str:
        return _("Add Middle Groups…")

    def HISTORY_EV_MOVE_GROUP_ADDRESSES(self, count: int) -> str:
        return _.plural(
            "Move {count} group address",
            "Move {count} group addresses",
            count,
        )

    def HISTORY_EV_REMOVE_GROUP_ADDRESSES(self, count: int) -> str:
        return _.plural(
            "Remove {count} group address",
            "Remove {count} group addresses",
            count,
        )

    def HISTORY_EV_SET_GROUP_ADDRESSES_DPT(self, count: int) -> str:
        return _.plural(
            "Set the data type of {count} group address",
            "Set the data type of {count} group addresses",
            count,
        )

    def GA_NONE_MOVED(self, count: int) -> str:
        return _.plural(
            "Nothing was moved, as {count} group address cannot be moved there:",
            "Nothing was moved, as {count} group addresses cannot be moved there:",
            count,
        )

    def GA_SEVERAL(self, count: int) -> str:
        return _.plural(
            "{count} group address",
            "{count} group addresses",
            count,
        )

    def GA_SELECTED(self, count: int) -> str:
        return _.plural(
            "{count} group address selected",
            "{count} group addresses selected",
            count,
        )

    @property
    def GA_ADD_TO_SELECTION(self) -> str:
        return _("Add to Selection")

    @property
    def GA_REMOVE_FROM_SELECTION(self) -> str:
        return _("Remove from Selection")

    @property
    def GA_SELECT_UP_TO_HERE(self) -> str:
        return _("Select Up to Here")

    @property
    def GA_SET_DATA_TYPE(self) -> str:
        return _("Set Data Type…")

    @property
    def GA_SET_DATA_TYPE_TITLE(self) -> str:
        return _("Set Data Type")

    @property
    def GA_DELETE_SEVERAL(self) -> str:
        return _("Delete Group Addresses")

    def GA_DELETE_SEVERAL_CONFIRM(self, count: int) -> str:
        return _.plural(
            "Delete the {count} selected group address? This can be undone.",
            "Delete the {count} selected group addresses? This can be undone.",
            count,
        )

    def GA_DELETE_SEVERAL_LINKS(self, count: int) -> str:
        return _.plural(
            "{count} link with a group object is removed too.",
            "{count} links with group objects are removed too.",
            count,
        )

    @property
    def GA_DELETE_SEVERAL_NO_LINKS(self) -> str:
        return _("None of them is linked with a group object.")

    @property
    def GA_ADD_GROUP_ADDRESSES(self) -> str:
        return _("Add Group Addresses…")

    @property
    def GA_TITLE_MAIN_GROUPS(self) -> str:
        return _("Add Main Groups")

    @property
    def GA_TITLE_MIDDLE_GROUPS(self) -> str:
        return _("Add Middle Groups")

    @property
    def GA_TITLE_GROUP_ADDRESSES(self) -> str:
        return _("Add Group Addresses")

    @property
    def GA_DEFAULT_MAIN_GROUP(self) -> str:
        # The name a new main group gets when none is entered.
        return _("New main group")

    @property
    def GA_DEFAULT_MIDDLE_GROUP(self) -> str:
        return _("New middle group")

    @property
    def GA_DEFAULT_GROUP_ADDRESS(self) -> str:
        return _("New group address")

    @property
    def GA_AUTO_MAIN_GROUP(self) -> str:
        # The name of a main group made for a new group address in it; {main} is its number.
        return _("Main group {main}")

    @property
    def GA_AUTO_MIDDLE_GROUP(self) -> str:
        # The name of a middle group made for a new group address in it ("Middle group 1/2").
        return _("Middle group {main}/{middle}")

    @property
    def GA_AUTO_GROUP_RANGE(self) -> str:
        # The Free style's folder made for a new group address.
        return _("Group addresses")

    @property
    def PROJECT_DEFAULT_NAME(self) -> str:
        # The name of a new project when none is entered.
        return _("New project")

    @property
    def GA_ADD_GROUP_RANGES(self) -> str:
        # Free style: groups of any span.
        return _("Add Group Ranges…")

    @property
    def GA_TITLE_GROUP_RANGES(self) -> str:
        return _("Add Group Ranges")

    @property
    def GA_DEFAULT_GROUP_RANGE(self) -> str:
        return _("New group range")

    @property
    def ADD_CAPACITY(self) -> str:
        # How many addresses a new group range spans.
        return _("Capacity")

    @property
    def GA_FOLDER_DELETE(self) -> str:
        return _("Delete Folder")

    @property
    def GA_FOLDER_DELETE_CONFIRM(self) -> str:
        return _(
            "Delete this folder and every group address in it? This can be undone."
        )

    @property
    def GA_RENUMBER_FAILED(self) -> str:
        return _("Invalid address or already in use.")

    def GA_DROP_NOT_LINKED(self, count: int) -> str:
        return _.plural(
            "{count} link was not made:", "{count} links were not made:", count
        )

    def GA_CREATE_NOT_LINKED(self, count: int) -> str:
        return _.plural(
            "{count} object got no group address:",
            "{count} objects got no group address:",
            count,
        )

    @property
    def GA_CREATE_NONE_FREE(self) -> str:
        return _("There is no free group address left.")

    @property
    def GA_CREATE_NOT_IN_PROJECT(self) -> str:
        return _("The project has no such group object.")

    @property
    def GA_SECURITY(self) -> str:
        return _("Security")

    @property
    def GA_SECURITY_AUTO(self) -> str:
        return _("Automatic")

    @property
    def SECURITY_FORCED_ON(self) -> str:
        # The same as a choice of the Security drop-down.
        return _("Forced on")

    @property
    def SECURITY_FORCED_OFF(self) -> str:
        return _("Forced off")

    @property
    def SECURITY_FORCED_BY(self) -> str:
        return _("Overridden by '{name}': {mode}")

    @property
    def GA_CENTRAL(self) -> str:
        return _("Central")

    @property
    def GA_WRITTEN_BY_ANOTHER_PROGRAM(self) -> str:
        return _("Written by Another Program")

    @property
    def GA_WRITTEN_BY_ANOTHER_PROGRAM_HINT(self) -> str:
        return _(
            "Another program (a visualisation, Home Assistant) writes this group address: "
            "Health counts it as having a value source. Kept in the project only, not exported."
        )

    @property
    def GROUP_WRITTEN_BY_ANOTHER_PROGRAM_HINT(self) -> str:
        return _(
            "Another program (a visualisation, Home Assistant) writes the group addresses of "
            "this group, also those added later: Health counts them as having a value source. "
            "Kept in the project only, not exported."
        )

    @property
    def WRITTEN_BY_ANOTHER_PROGRAM_FROM(self) -> str:
        return _("Marked on the group '{name}'")

    @property
    def GROUP_SECURE_ON_REFUSED(self) -> str:
        return _(
            "Not every device linked to a group address of this group is commissioned"
            " securely, so it cannot be secured."
        )

    @property
    def GA_SECURE_LINK_REFUSED(self) -> str:
        return _(
            "A secured group address can only be linked to devices that are commissioned"
            " securely."
        )

    @property
    def GA_SECURE_TUNNEL_REFUSED(self) -> str:
        return _(
            "A secured group address can only be assigned to a secured tunnel of a device that"
            " is commissioned securely."
        )

    @property
    def GA_SECURE_ON_REFUSED(self) -> str:
        return _(
            "Not every device linked to this group address is commissioned securely, so it"
            " cannot be secured."
        )

    @property
    def GA_DATA_TYPE(self) -> str:
        return _("Data Type")

    @property
    def GA_ADDRESS(self) -> str:
        return _("Address")

    @property
    def STATUS_PROJECT(self) -> str:
        return _("Project: {name}")

    @property
    def STATUS_UNSAVED(self) -> str:
        return _("(unsaved)")

    @property
    def HISTORY_NO_HISTORY(self) -> str:
        return _("No history")

    @property
    def HISTORY_REVERT(self) -> str:
        return _("Restore")

    @property
    def HISTORY_RESTORE_HINT(self) -> str:
        return _("Select another step in the list to bring the project back to it")

    @property
    def HISTORY_MCP(self) -> str:
        return _("[MCP] {label}")

    @property
    def HISTORY_CURRENT(self) -> str:
        return _("Current state of the project")

    @property
    def HISTORY_DEVICE_ADD(self) -> str:
        return _("Add device: {name}")

    @property
    def HISTORY_DEVICE_REMOVE(self) -> str:
        return _("Remove device: {name}")

    @property
    def HISTORY_ADDRESS_CHANGE(self) -> str:
        return _("Address: {old} -> {new}")

    @property
    def HISTORY_NAME_CHANGE(self) -> str:
        return _("Name: {old} -> {new}")

    @property
    def HISTORY_PARAM_CHANGE(self) -> str:
        return _("Parameter: {old} -> {new}")

    @property
    def HISTORY_DPT_CHANGE(self) -> str:
        return _("DPT: {old} -> {new}")

    @property
    def HISTORY_FLAG_CHANGE(self) -> str:
        return _("Flag: {flag} -> {state}")

    @property
    def HISTORY_GA_CREATE(self) -> str:
        return _("Group address {address} created")

    @property
    def HISTORY_GA_REMOVE(self) -> str:
        return _("Group address {address} removed")

    @property
    def HISTORY_GA_RENAME(self) -> str:
        return _("Group address: {old} -> {new}")

    @property
    def HISTORY_CO_LINKED(self) -> str:
        return _("Group object linked to group address")

    @property
    def HISTORY_CO_UNLINKED(self) -> str:
        return _("Group object unlinked from group address")

    @property
    def HISTORY_AREA_CREATE(self) -> str:
        return _("Area {number} created")

    @property
    def HISTORY_AREA_REMOVE(self) -> str:
        return _("Area {number} removed")

    @property
    def HISTORY_AREA_RENAME(self) -> str:
        return _("Area: {old} -> {new}")

    @property
    def HISTORY_LINE_CREATE(self) -> str:
        return _("Line {number} created")

    @property
    def HISTORY_LINE_REMOVE(self) -> str:
        return _("Line {number} removed")

    @property
    def HISTORY_LINE_RENAME(self) -> str:
        return _("Line: {old} -> {new}")

    @property
    def BUTTON_NEEDS_ADDRESS_LOADED(self) -> str:
        return _(
            "This action can only be performed when the individual address of the device is already downloaded."
        )

    @property
    def BUTTON_EXECUTED(self) -> str:
        return _("Button {0} executed. ")

    @property
    def BUTTON_DEVICE_BUSY(self) -> str:
        return _("A parameter script is queued or running for this device.")

    @property
    def BUTTON_NO_VALID_ADDRESS(self) -> str:
        return _("The Device has no valid address or is not linked to an area or line.")

    @property
    def SCRIPT_OPERATION(self) -> str:
        return _("Parameter Script")

    @property
    def SCRIPT_RUNNING(self) -> str:
        return _("Executing Script")

    @property
    def SCRIPT_NOT_RESPONDING(self) -> str:
        return _("Script not responding")

    @property
    def SCRIPT_FORCE_STOP(self) -> str:
        return _("Force Stop")

    @property
    def SCRIPT_ABORTED(self) -> str:
        return _("The script was stopped.")

    @property
    def SCRIPT_CANCELING(self) -> str:
        return _("Canceling…")

    @property
    def SCRIPT_NOT_CONNECTED(self) -> str:
        return _("No connection to the bus.")

    @property
    def VALIDATION_FAILED(self) -> str:
        return _("Parameter value cannot be set, because validation failed.")

    @property
    def PANEL_OPERATIONS(self) -> str:
        return _("Operations")

    @property
    def OPERATIONS_ACTIVE(self) -> str:
        return _("Active")

    @property
    def OPERATIONS_HISTORY(self) -> str:
        return _("History")

    @property
    def OPERATIONS_CANCEL_ALL(self) -> str:
        return _("Cancel All")

    @property
    def OPERATIONS_CLEAR_HISTORY(self) -> str:
        return _("Clear History")

    @property
    def OPERATIONS_NONE(self) -> str:
        return _("No operations.")

    @property
    def OPERATION_DOWNLOAD(self) -> str:
        return _("Download")

    @property
    def DEVICE_INFO(self) -> str:
        return _("Device Info")

    @property
    def DEVICE_INFO_GROUPS(self) -> str:
        return _("Device Info (With Group Communication)")

    @property
    def OPERATION_READING(self) -> str:
        return _("Reading")

    @property
    def OPERATION_RUNNING(self) -> str:
        return _("Running")

    @property
    def OPERATION_RECOVER(self) -> str:
        return _("Recover Project from Bus")

    @property
    def OPERATION_PROGRAMMING_MODE(self) -> str:
        return _("Devices in Programming Mode")

    @property
    def DEVICE_INFO_GENERAL(self) -> str:
        return _("General")

    @property
    def DEVICE_INFO_APPLICATION(self) -> str:
        return _("Application Program")

    @property
    def DEVICE_INFO_GROUP_COMMUNICATION(self) -> str:
        return _("Group Communication")

    @property
    def DEVICE_INFO_MASK(self) -> str:
        return _("Mask Version")

    @property
    def DEVICE_INFO_ADDRESS(self) -> str:
        return _("Individual Address")

    @property
    def DEVICE_INFO_MANUFACTURER(self) -> str:
        return _("Device Manufacturer")

    @property
    def DEVICE_INFO_ORDER(self) -> str:
        return _("Order Number")

    @property
    def DEVICE_INFO_SERIAL(self) -> str:
        return _("Serial Number")

    @property
    def DEVICE_INFO_HARDWARE(self) -> str:
        return _("Hardware Type")

    @property
    def DEVICE_INFO_FIRMWARE(self) -> str:
        return _("Firmware Version")

    @property
    def DEVICE_INFO_PROGMODE(self) -> str:
        return _("Programming Mode")

    @property
    def DEVICE_INFO_LOAD_STATE(self) -> str:
        return _("Load State")

    @property
    def DEVICE_INFO_ADDRESS_TABLE(self) -> str:
        return _("Address Table Load State")

    @property
    def DEVICE_INFO_ASSOCIATION_TABLE(self) -> str:
        return _("Association Table Load State")

    @property
    def DEVICE_INFO_GROUP_OBJECT_TABLE(self) -> str:
        return _("Group Object Table Load State")

    @property
    def DEVICE_INFO_FILTER_TABLE(self) -> str:
        return _("Filter Table Load State")

    @property
    def DEVICE_INFO_TABLES_FAILED(self) -> str:
        return _("Reading the tables failed: {error}")

    @property
    def DEVICE_INFO_ON(self) -> str:
        return _("On")

    @property
    def DEVICE_INFO_OFF(self) -> str:
        return _("Off")

    @property
    def LOAD_STATE_UNLOADED(self) -> str:
        return _("Unloaded")

    @property
    def LOAD_STATE_LOADED(self) -> str:
        return _("Loaded")

    @property
    def LOAD_STATE_LOADING(self) -> str:
        return _("Loading")

    @property
    def LOAD_STATE_ERROR(self) -> str:
        return _("Error")

    @property
    def LOAD_STATE_UNLOADING(self) -> str:
        return _("Unloading")

    @property
    def LOAD_STATE_LOAD_COMPLETING(self) -> str:
        return _("Load Completing")

    @property
    def BTN_YES(self) -> str:
        return _("Yes")

    @property
    def BTN_NO(self) -> str:
        return _("No")

    @property
    def READ_INCLUDE_GROUP_COMMUNICATION(self) -> str:
        return _("Also read the group communication?")

    @property
    def DEVICE_INFO_APPLICATION_UNKNOWN(self) -> str:
        return _(
            "The application on the device is not in the catalog, so its tables cannot be located"
        )

    @property
    def PLUGIN_DOWNLOAD_REQUIRED(self) -> str:
        return _(
            "This device can only be programmed with the manufacturer's plugin, which is not available here."
        )

    @property
    def PLUGIN_PARAMETERS_TITLE(self) -> str:
        return _("Parameters in the Manufacturer's Plugin")

    @property
    def PLUGIN_PARAMETERS_TEXT(self) -> str:
        return _(
            "The manufacturer sets this device's parameters in its own plugin dialog, which XKNX "
            "Editor cannot run, so they cannot be changed here. A download writes their current "
            "values unchanged; the group objects can be linked as usual."
        )

    @property
    def PLUGIN_PARAMETERS_EDIT_ANYWAY(self) -> str:
        return _("Edit parameters anyway")

    @property
    def PLUGIN_USER_INTERFACE(self) -> str:
        return _(
            "The manufacturer configures this device with its own plugin dialog; settings made there are not shown here."
        )

    @property
    def PLUGIN_DOWNLOAD(self) -> str:
        return _(
            "The manufacturer programs this device with its own plugin; the standard download is used here."
        )

    @property
    def PLUGIN_DOWNLOAD_OVERWRITES(self) -> str:
        return _(
            "The standard download would overwrite the configuration this device keeps only in the "
            "manufacturer's plugin (its settings have no place in the device's memory), so the device "
            "would lose them. Program it with the manufacturer's plugin instead."
        )

    @property
    def PLUGIN_DOWNLOAD_INCOMPLETE(self) -> str:
        return _(
            "The manufacturer programs this device with its own plugin, which may write more to it "
            "than the standard download. The standard download is enough only if the device has "
            "already been programmed with the plugin and has not been unloaded since."
        )

    @property
    def PLUGIN_DATA_HANDLER(self) -> str:
        return _(
            "The manufacturer keeps part of this device's data with its own plugin, which is not available here."
        )

    @property
    def PLUGIN_NOTICES_HEADING(self) -> str:
        return _("The manufacturer plugin is not available here:")

    @property
    def PLUGIN_NATIVE_PLUGIN_CONFIG(self) -> str:
        return _(
            "XKNX Editor can't run the manufacturer plugin, but its functions are available "
            "here in the {tab} tab."
        )

    @property
    def PLUGIN_ITEM_DOWNLOAD_REQUIRED(self) -> str:
        return _("Only it can program the device.")

    @property
    def PLUGIN_ITEM_USER_INTERFACE(self) -> str:
        return _("Settings made in its dialog are not shown.")

    @property
    def PLUGIN_ITEM_DOWNLOAD(self) -> str:
        return _("The standard download is used instead.")

    @property
    def PLUGIN_ITEM_DATA_HANDLER(self) -> str:
        return _("Part of the device data is not available.")

    @property
    def PLUGIN_EXTERNAL_SOFTWARE(self) -> str:
        return _(
            "This device is also configured with separate software from the manufacturer."
        )

    @property
    def PLUGIN_CONFIGURATION_APP(self) -> str:
        return _(
            "This device includes a manufacturer configuration app (“{name}”) that XKNX "
            "Editor can't run. The device's standard parameters can still be programmed, "
            "but not the extra functionality that app provides."
        )

    @property
    def PLUGIN_CONFIGURATION_APP_PORTED(self) -> str:
        return _(
            "This device includes a manufacturer configuration app (“{name}”) that can't "
            "be run directly in XKNX Editor — but it has been ported, so its most important "
            "functions are usable here (see the DALI tab)."
        )

    @property
    def PLUGIN_CONFIGURATION_APP_PLUGIN_CONFIG(self) -> str:
        return _(
            "This device includes a manufacturer configuration app (“{name}”) that can't be "
            "run directly in XKNX Editor, but its functions are available here in the {tab} "
            "tab."
        )

    @property
    def PLUGIN_DOWNLOAD_WARNING(self) -> str:
        return _(
            "The manufacturer allows programming this device only with its plugin, which is not available here. Programming it without the plugin may leave the device misconfigured or in an error state."
        )

    @property
    def PLUGIN_DOWNLOAD_CONFIRM(self) -> str:
        return _("Program Without the Manufacturer's Plugin Anyway")

    @property
    def OPERATION_DOWNLOADING(self) -> str:
        return _("Downloading")

    @property
    def OPERATION_CONNECTING(self) -> str:
        return _("Connecting")

    @property
    def OPERATION_PRESS_PROGRAMMING_BUTTON(self) -> str:
        return _("Please press the programming button")

    @property
    def OPERATION_CONFIRM(self) -> str:
        return _("Waiting for confirmation")

    @property
    def SERIAL_NUMBER_DIFFERENT(self) -> str:
        return _(
            "The device in programming mode has the serial number {found}, the project has "
            "{stored} for this device."
        )

    @property
    def SERIAL_NUMBER_QUESTION(self) -> str:
        return _(
            "Do you want to take over its serial number? The download then starts again with it "
            "and asks for its device certificate if the project does not have it."
        )

    @property
    def SERIAL_NUMBER_DIFFERENT_AT_ADDRESS(self) -> str:
        return _(
            "The device at the address {address} has the serial number {found}, the project "
            "has {stored} for this device."
        )

    @property
    def SERIAL_NUMBER_QUESTION_AT_ADDRESS(self) -> str:
        return _(
            "Do you want to take over its serial number and load this device? The download "
            "then starts again and overwrites it. With No, nothing is written."
        )

    @property
    def SERIAL_NUMBER_TAKEN_OVER(self) -> str:
        return _(
            "Serial number {serial} taken over: the download starts again with it."
        )

    @property
    def FULL_DOWNLOAD_DIFFERENT(self) -> str:
        return _(
            "The application program currently loaded in the device is different from "
            "the projected application program"
        )

    @property
    def FULL_DOWNLOAD_QUESTION(self) -> str:
        return _(
            "Do you want to overwrite the application program (this may take several "
            "minutes)?"
        )

    @property
    def DIFFERENT_PROGRAM_LOADED(self) -> str:
        return _(
            "The application program currently loaded in the device does not comply "
            "with the projected application program. You may try a full instead of a "
            "partial download."
        )

    @property
    def MASTER_DATA_REQUIRED(self) -> str:
        return _(
            "This device needs the KNX master data, which could not be downloaded yet. "
            "Start the operation again once the editor has an internet connection."
        )

    @property
    def INCOMPATIBLE_MASK_VERSION(self) -> str:
        return _("Incompatible mask version: {found} instead of {expected}")

    @property
    def OTHER_DEVICE_TYPE_HINT(self) -> str:
        return _(
            "The device that answered is of another type than the one in the project. Its "
            "application was not changed. Check that it is the right device and that no "
            "other device uses its address."
        )

    @property
    def DEVICE_NOT_RESPONDING(self) -> str:
        return _("The device did not respond.")

    @property
    def DEVICE_BUSY(self) -> str:
        return _(
            "The device at {address} refused the connection. Another program may be "
            "connected to it. Try again in a moment."
        )

    @property
    def ADDRESS_NOT_ANSWERING(self) -> str:
        return _(
            "A device at {address} acknowledges, but does not answer, so the address is "
            "not free. Check which device it is and restart it, or use another address. "
            "Then try again."
        )

    @property
    def ADDRESS_USED_BY_OTHER_DEVICE(self) -> str:
        return _(
            "A device already uses the address {address}, but it cannot be programmed. "
            "Check which device it is."
        )

    @property
    def INTERFACE_NOT_CONFIRMING(self) -> str:
        return _("The interface did not confirm sending in time.")

    @property
    def CONNECTION_LOST(self) -> str:
        return _("The connection to the interface was lost. Restore it and try again.")

    @property
    def SECURE_SYSTEM_BROADCAST_BLOCKED(self) -> str:
        # {coupler}: the individual address of the coupler on the way to the device
        return _(
            "The domain address of this secure device could not be loaded because the coupler "
            "{coupler} does not support security."
        )

    @property
    def COMMUNICATION_PATH_NOT_OPENED(self) -> str:
        # {coupler}: the individual address of a coupler on the way to the device
        return _(
            "The communication path through the coupler {coupler} could not be opened. "
            "Check the coupler and its security settings."
        )

    @property
    def NO_DEVICE_IN_PROGRAMMING_MODE(self) -> str:
        return _(
            "No device is in programming mode. Press the programming button of the device, "
            "then start the operation again."
        )

    @property
    def SEVERAL_IN_PROGRAMMING_MODE(self) -> str:
        return _(
            "More than one device is in programming mode. End the programming mode of the "
            "others, then start the operation again."
        )

    @property
    def OTHER_IN_PROGRAMMING_MODE(self) -> str:
        return _(
            "The device in programming mode has the address {found}, not {expected}. End "
            "its programming mode, then start the operation again."
        )

    @property
    def PROGRAMMING_MODE_LEFT_ON(self) -> str:
        return _(
            "The device at {address} may still be in programming mode. If its programming "
            "LED is on, press its programming button. Otherwise it may take the next "
            "address that is downloaded."
        )

    @property
    def SERIAL_NUMBER_NOT_FOUND(self) -> str:
        return _(
            "No device with the serial number {serial} answers. Check the serial number in "
            "the project, and that the device is powered and can be reached from this "
            "interface (line, coupler)."
        )

    @property
    def SERIAL_NUMBER_NOT_READABLE(self) -> str:
        return _(
            "The serial number of the device at {address} could not be read, but the device"
            " gets its new address by it. Check that it is the right device, then start the"
            " operation again."
        )

    @property
    def ADDRESS_NOT_TAKEN(self) -> str:
        return _(
            "The device with the serial number {serial} did not confirm the address "
            "{address}. Check that it is powered and can be reached, then start the "
            "operation again."
        )

    @property
    def SERIAL_NUMBER_DIFFERS(self) -> str:
        return _(
            "The device has the serial number {found}, the project has {stored} for it. "
            "Check that it is the right device, or correct the serial number in the "
            "project."
        )

    @property
    def SERIAL_NUMBER_NOT_COMPARED(self) -> str:
        return _(
            "The device in programming mode did not tell its serial number, so it may not "
            "be the device with the serial number {stored}. Check that it is the right "
            "device, then start the operation again."
        )

    @property
    def ADDRESS_TAKEN(self) -> str:
        return _(
            "Another device already uses the address {address}. Give one of the two another"
            " address, then start the operation again."
        )

    @property
    def KEYS_NOT_ACCEPTED(self) -> str:
        return _(
            "The device answered none of the keys known for it. Check that it is the right "
            "device, and that its device certificate in the project or the loaded keyring "
            "belongs to it."
        )

    @property
    def BACKBONE_KEY_NOT_WRITTEN(self) -> str:
        return _(
            "The key of the secured IP backbone is only given to a secured device. Add the "
            "device certificate of this device to the project, then download it completely."
        )

    @property
    def ADDRESS_NOT_CONFIRMED(self) -> str:
        return _(
            "The address {address} was written, but no device can be reached there. Check "
            "which address the device has now, then start the operation again."
        )

    @property
    def NO_ANSWER_AFTER_RESTART(self) -> str:
        return _(
            "The device got the address {address}, but did not answer any more after its "
            "restart. Nothing of its application was written. Start the download again once"
            " the device is running."
        )

    @property
    def RESTART_NOT_TAKEN(self) -> str:
        return _(
            "The device at {address} did not take the restart and is still running as "
            "before. Start the operation again. If it fails again, disconnect the device "
            "from the bus for a moment."
        )

    @property
    def DEVICE_STOPPED_ANSWERING(self) -> str:
        return _(
            "The device at {address} stopped responding. Start the operation again."
        )

    @property
    def CONNECTION_DISTURBED(self) -> str:
        return _(
            "The connection to the device was disturbed. Start the operation again. If it "
            "fails again, check the bus and the interface."
        )

    @property
    def CONNECTION_ENDED(self) -> str:
        return _(
            "The device ended the connection. Another program may be connected to it. Try "
            "again in a moment."
        )

    @property
    def TELEGRAM_NOT_SENT(self) -> str:
        return _(
            "A telegram could not be sent. Check the connection to the interface, and that "
            "the interface is connected to the bus."
        )

    @property
    def DEVICE_TELEGRAMS_TOO_SHORT(self) -> str:
        return _(
            "The device only takes short telegrams, but this operation needs longer ones "
            "(possible: {usable}, needed: {required}). Check that the application fits the "
            "device."
        )

    @property
    def CONNECTION_TELEGRAMS_TOO_SHORT(self) -> str:
        return _(
            "The connection only carries short telegrams, but this operation needs longer "
            "ones (possible: {usable}, needed: {required}). Use an interface and couplers "
            "that pass long telegrams."
        )

    @property
    def UNEXPECTED_ANSWER(self) -> str:
        return _(
            "The device gave an unexpected answer. Start the operation again. If it fails "
            "again, restart the device and check that the application fits it."
        )

    @property
    def VALUE_DIFFERS(self) -> str:
        return _(
            "The device reports {read}, the application expects {expected} (object "
            "{object}, property {property}). Check that the application fits the device."
        )

    @property
    def CONTENT_DIFFERS(self) -> str:
        return _(
            "The device does not hold the data that is expected. Download it completely. If"
            " that fails, check that the application fits the device."
        )

    @property
    def ACCESS_REFUSED(self) -> str:
        return _(
            "The device refused access to a part of its data. Check that the application "
            "fits the device."
        )

    @property
    def MEMORY_NOT_ANSWERED(self) -> str:
        return _(
            "The device did not answer while its memory was read or written. Start the "
            "operation again."
        )

    @property
    def LOAD_STEP_FAILED(self) -> str:
        return _(
            "The device did not carry out a step of the operation. Restart it, then start "
            "the operation again. If it fails again, check that the application fits the "
            "device."
        )

    @property
    def TOO_MANY_ENTRIES(self) -> str:
        return _(
            "The project has more group addresses, links or KNX Secure keys for this device"
            " than it can hold. Remove some of them, then start the operation again."
        )

    @property
    def TOOL_KEY_NOT_TAKEN(self) -> str:
        return _(
            "The device did not take its new Tool Key and still uses the one before. "
            "Download it again."
        )

    @property
    def PRODUCT_MESSAGE(self) -> str:
        return _('Message of the manufacturer: "{text}".')

    @property
    def NO_RESPONSE_SECURE_HINT(self) -> str:
        return _(
            "It may also be secured with KNX Secure: then it only answers with its key. If "
            "so, add its device certificate to the project, or load the keyring that has "
            "its Tool Key."
        )

    @property
    def SLOW_CONNECTION_HINT(self) -> str:
        return _(
            "A slow connection, such as a remote tunnel or a VPN, needs longer waits: "
            "raise the Confirmation Timeout in Settings > Connection."
        )

    @property
    def NO_RESPONSE_HINT(self) -> str:
        return _(
            "Check that the device is powered and can be reached from this interface "
            "(line, coupler)."
        )

    @property
    def NO_RESPONSE_NEW_DEVICE_HINT(self) -> str:
        return _(
            "For a new device, put exactly one device into programming mode. Otherwise "
            "check that the device is powered and can be reached from this interface "
            "(line, coupler)."
        )

    @property
    def PARTIAL_UNLOAD_FAILED(self) -> str:
        return _(
            "The unload failed after it had begun to write the device, so the device may be "
            "partially unloaded. Unload it again, or program it to use it. Cause: {cause}"
        )

    @property
    def UNLOAD_CANCELED_PARTIALLY_UNLOADED(self) -> str:
        return _(
            "The unload was canceled after it had begun to write the device, so the device "
            "may be partially unloaded. Unload it again, or program it to use it."
        )

    @property
    def PARTIAL_DOWNLOAD_FAILED(self) -> str:
        return _(
            "The download failed after it had begun to write the device, so the device "
            "may be partially loaded. Program it again to restore a working state. "
            "Cause: {cause}"
        )

    @property
    def OPERATION_WAITING(self) -> str:
        return _("Waiting")

    @property
    def OPERATION_FINISHED(self) -> str:
        return _("Finished")

    @property
    def OPERATION_NOT_CONFIRMED(self) -> str:
        return _("Not confirmed")

    @property
    def OPERATION_CANCELED(self) -> str:
        return _("Canceled")

    @property
    def OPERATION_CANCELED_BY_USER(self) -> str:
        return _("Cancelled by user.")

    @property
    def DOWNLOAD_CANCELED_PARTIALLY_LOADED(self) -> str:
        return _(
            "The download was canceled after it had begun to write the device, so the device "
            "may be partially loaded. Program it again to restore a working state."
        )

    @property
    def OPERATION_STARTED_BY_MCP(self) -> str:
        return _("Started by an MCP client.")

    @property
    def DEVICE_NAME_CHANGED(self) -> str:
        return _(
            "The device name was changed elsewhere while you were editing. Your change was not saved."
        )

    @property
    def DEVICE_DESCRIPTION_CHANGED(self) -> str:
        return _(
            "The device description was changed elsewhere while you were editing. Your change was not saved."
        )

    @property
    def DEVICE_CHANGED(self) -> str:
        return _("Device changed while the operation was queued")

    @property
    def REFUSED_LINE_FULL(self) -> str:
        return _(
            "The device was not moved, because the line has no free individual address."
        )

    @property
    def REFUSED_SEGMENT_GONE(self) -> str:
        return _("The device was not moved, because the segment no longer exists.")

    @property
    def PLUGIN_CONFIG_MISSING(self) -> str:
        return _("The project has no plug-in settings for {device}.")

    @property
    def PLUGIN_CONFIG_NOT_CHANGED(self) -> str:
        return _(
            "The change does not fit the plug-in settings stored for {device}. Nothing was changed."
        )

    @property
    def PLUGIN_CHANGE_REFUSED(self) -> str:
        return _("The change was not accepted: {error}")

    @property
    def PLUGIN_SETTINGS_UNREADABLE(self) -> str:
        return _("The plug-in settings of {device} cannot be read and are not shown.")

    @property
    def SIEMENS_VALUE_INVALID(self) -> str:
        return _("This value is not allowed here. Nothing was changed.")

    @property
    def SIEMENS_LIST_FULL(self) -> str:
        return _("The list is full. Remove an entry first.")

    @property
    def SIEMENS_LINE_CURRENT(self) -> str:
        return _(
            "The devices on this DALI line would need more than 190 mA. Remove one first."
        )

    @property
    def SIEMENS_LINE_ADDRESSES(self) -> str:
        return _(
            "The sensors on this DALI line would need more than 64 addresses. Remove one first."
        )

    @property
    def GA_START_ADDRESS_INVALID(self) -> str:
        return _(
            "{address} is no valid group address. The next free addresses were used instead."
        )

    @property
    def PRODUCT_HELP_UNAVAILABLE(self) -> str:
        return _(
            "The help and pictures of {device} cannot be read from its product file. Import the product again."
        )

    @property
    def BUG_REPORT_NOT_OPENED(self) -> str:
        return _("The form for the bug report could not be opened in a browser.")

    @property
    def DOWNLOAD_NOT_RECORDED(self) -> str:
        return _(
            "The download succeeded, but the project or device changed. The download status was not saved."
        )

    @property
    def DOWNLOAD_RECORDING_PENDING(self) -> str:
        return _(
            "The device was programmed. Saving the result to the project is still pending. "
            "Do not retry. Another call writes to the bus again."
        )

    @property
    def OPERATION_FAILED(self) -> str:
        return _("failed")

    @property
    def OPERATION_NO_DETAILS(self) -> str:
        return _("No details available")

    @property
    def OPERATION_CONNECTION(self) -> str:
        return _("Connection: {connection}")

    @property
    def OPERATION_START(self) -> str:
        return _("Start: {time}")

    @property
    def OPERATION_END(self) -> str:
        return _("End: {time}")

    @property
    def PROBLEM_REPORT(self) -> str:
        return _("Report Problem…")

    @property
    def PROBLEM_REPORT_TITLE(self) -> str:
        return _("Report Problem")

    @property
    def PROBLEM_REPORT_LOG_COPIED(self) -> str:
        return _(
            'The log of this operation is on the clipboard. Paste it into the "Log" field of the bug report form.'
        )

    @property
    def PROBLEM_REPORT_NO_LOG(self) -> str:
        return _("The log has no entries for this operation. Nothing was copied.")

    @property
    def PROBLEM_REPORT_PUBLIC(self) -> str:
        return _(
            "The report will be public. Check it and the log for private details first. Nothing is sent automatically."
        )

    @property
    def PROBLEM_REPORT_OPEN(self) -> str:
        return _("Open Bug Report Form")

    @property
    def DEVICE_PRODUCT_DATA_MISSING(self) -> str:
        return _(
            "The product data of this device is missing - its application program is not in the catalog. Import its product to edit the device."
        )

    @property
    def CONFIGURE_RAIL(self) -> str:
        return _("DIN Rail Mounting")

    @property
    def CONFIGURE_BUS_CURRENT(self) -> str:
        return _("Bus Current")

    @property
    def BUS_CURRENT_ESTIMATED(self) -> str:
        # After a bus current that is (or includes) an estimate: "10 mA (estimated)".
        return _("(estimated)")

    @property
    def DEVICE_COUNT(self) -> str:
        return _("Number of Devices")

    @property
    def GA_READ_VALUE(self) -> str:
        return _("Read Value")

    @property
    def GA_READ_VALUES(self) -> str:
        return _("Read Values")

    @property
    def GA_WRITE_VALUE(self) -> str:
        return _("Write Value…")

    @property
    def GA_WRITE_VALUE_TITLE(self) -> str:
        return _("Write Value")

    @property
    def GA_WRITE_ADDRESS(self) -> str:
        return _("Group Address")

    @property
    def GA_WRITE_DPT(self) -> str:
        return _("Data Type")

    @property
    def GA_WRITE_VALUE_LABEL(self) -> str:
        return _("Value")

    @property
    def GA_WRITE_NO_DPT(self) -> str:
        return _("Set the data type of the group address to write a value.")

    @property
    def GA_WRITE_BUTTON(self) -> str:
        return _("Write")

    @property
    def GA_NOT_CONNECTED(self) -> str:
        return _("Not connected to the bus.")

    @property
    def GA_EXPORT_MENU(self) -> str:
        return _("Export Group Addresses…")

    @property
    def GA_IMPORT_MENU(self) -> str:
        return _("Import Group Addresses…")

    @property
    def GA_IMPORT_TITLE(self) -> str:
        return _("Import Group Addresses")

    @property
    def GA_IMPORT_FILTER(self) -> str:
        return _("Group Address Files (XML, CSV)")

    @property
    def GA_IMPORT_ALL_FILES(self) -> str:
        return _("All Files")

    def GA_IMPORT_ADDED(self, count: int) -> str:
        return _.plural(
            "{count} group address added", "{count} group addresses added", count
        )

    def GA_IMPORT_UPDATED(self, count: int) -> str:
        return _.plural("{count} updated", "{count} updated", count)

    def GA_IMPORT_SKIPPED(self, count: int) -> str:
        return _.plural(
            "{count} group address could not be placed in a group.",
            "{count} group addresses could not be placed in a group.",
            count,
        )

    def GA_IMPORT_INVALID(self, count: int) -> str:
        return _.plural(
            "{count} entry left out, as its address is not valid: {addresses}",
            "{count} entries left out, as their addresses are not valid: {addresses}",
            count,
        )

    @property
    def GA_IMPORT_REPEATED(self) -> str:
        return _(
            "More than once in the file (later entries overwrite earlier ones): {addresses}"
        )

    # The columns of a table that the import has no use for.
    @property
    def GA_IMPORT_LEFT_OUT_COLUMNS(self) -> str:
        return _("Columns of the file that were not taken over: {columns}")

    @property
    def GA_IMPORT_UNKNOWN_TYPES(self) -> str:
        return _("Not taken over, as they are no data types: {data_types}")

    # {name} etc. are the headings of the columns.
    @property
    def GA_IMPORT_NO_ADDRESSES(self) -> str:
        return _(
            "No group addresses were found in it. When its first line has the headings "
            '"{name}" and "{address}", and if you like "{description}" and "{data_type}", '
            "the columns can be in any order."
        )

    # {value} is the text of a cell, {columns} the headings in their order.
    @property
    def GA_IMPORT_MISFIT(self) -> str:
        return _(
            '"{value}" is in the place of the column "{column}". The file needs these '
            "columns in this order: {columns}."
        )

    # The columns of a table with group addresses; also words an import looks for.
    @property
    def GA_CSV_NAME(self) -> str:
        return _("Name")

    @property
    def GA_CSV_DESCRIPTION(self) -> str:
        return _("Description")

    @property
    def GA_UNFILTERED(self) -> str:
        return _("Unfiltered")

    @property
    def GA_IMPORT_MORE(self) -> str:
        return _("+ {count} more")

    @property
    def GA_IMPORT_FAILED(self) -> str:
        return _("The file could not be imported: {error}")

    @property
    def GA_IMPORT_STYLE_MISMATCH(self) -> str:
        return _(
            "The file uses {file} group addresses, but the project uses {project} group addresses."
        )

    @property
    def GA_STYLE_THREE_LEVEL(self) -> str:
        return _("3-level")

    @property
    def GA_STYLE_TWO_LEVEL(self) -> str:
        return _("2-level")

    @property
    def GA_STYLE_FREE(self) -> str:
        return _("free")

    @property
    def GA_EXPORT_BUTTON(self) -> str:
        return _("Export")

    @property
    def GA_IMPORT_BUTTON(self) -> str:
        return _("Import")

    @property
    def FILTER_TABLE_MENU(self) -> str:
        # A coupler's menu: show the group addresses it routes.
        return _("Show Filter Table…")

    @property
    def FILTER_TABLE_TITLE(self) -> str:
        return _("Filter Table")

    @property
    def FILTER_TABLE_GROUP_ADDRESSES(self) -> str:
        # Section label above the routed-address table, with the count beside it.
        return _("Group Addresses")

    @property
    def FILTER_TABLE_NAME(self) -> str:
        return _("Name")

    @property
    def FILTER_TABLE_EMPTY(self) -> str:
        return _("This coupler routes no group addresses.")

    @property
    def FILTER_TABLE_EXPORT(self) -> str:
        return _("Export…")

    @property
    def FILTER_TABLE_PENDING(self) -> str:
        # Tooltip of the download marker on a coupler whose filter table is out of date.
        return _("The filter table needs downloading.")

    @property
    def DEVICE_CERTIFICATE_PLAIN(self) -> str:
        return _("Plain")

    @property
    def SECURE_COMMISSIONING_OFF_TITLE(self) -> str:
        return _("Deactivate Secure Commissioning")

    @property
    def SECURE_COMMISSIONING_OFF_UNSECURED(self) -> str:
        return _("These group addresses will then communicate in the clear:")

    @property
    def SECURE_COMMISSIONING_OFF_REMOVED(self) -> str:
        return _(
            "The device's group objects will be removed from these secured group addresses:"
        )

    @property
    def SECURE_COMMISSIONING_OFF_ASSIGNMENTS(self) -> str:
        return _(
            "These secured group addresses will be removed from the device's tunnels:"
        )

    @property
    def SECURE_TUNNELLING_OFF_TITLE(self) -> str:
        return _("Deactivate Secure Tunneling")

    @property
    def SECURE_COMMISSIONING_OFF_CONFIRM(self) -> str:
        return _("Deactivate")

    @property
    def CONFIGURE_SECURE_COMMISSIONING(self) -> str:
        return _("Secure Commissioning")

    @property
    def CONFIGURE_ADD_CERTIFICATE(self) -> str:
        return _("Add Device Certificate…")

    @property
    def SECURE_COMMISSIONING_ON(self) -> str:
        return _("Activated")

    @property
    def SECURE_COMMISSIONING_OFF(self) -> str:
        return _("Deactivated")

    def GA_NO_LONGER_SECURED(self, count: int) -> str:
        return _.plural(
            "{count} group address now communicates in the clear:",
            "{count} group addresses now communicate in the clear:",
            count,
        )

    @property
    def GA_SECURE_REQUIRED(self) -> str:
        return _(
            "A group object that requires secure communication would end up on a group"
            " address in the clear."
        )

    @property
    def DEVICE_CERTIFICATE_LATER(self) -> str:
        return _("Later")

    @property
    def DEVICE_CERTIFICATE_DONT_ASK(self) -> str:
        return _("Don't Ask When Adding Devices")

    @property
    def CONFIGURE_IP_SECURE(self) -> str:
        return _("KNX IP Secure")

    @property
    def CONFIGURE_IP_SECURE_SHOW(self) -> str:
        return _("Show Passwords")

    @property
    def CONFIGURE_IP_SECURE_TUNNELLING(self) -> str:
        return _("Secure Tunneling")

    @property
    def CONFIGURE_IP_SECURE_PASSWORD(self) -> str:
        return _("Commissioning Password")

    @property
    def CONFIGURE_IP_SECURE_AUTHENTICATION(self) -> str:
        return _("Authentication Code")

    @property
    def CONFIGURE_IP_SECURE_INTERFACE(self) -> str:
        return _("Interface")

    @property
    def CONFIGURE_IP_SECURE_USER(self) -> str:
        return _("User")

    @property
    def CONFIGURE_IP_SECURE_INTERFACE_PASSWORD(self) -> str:
        return _("Password")

    @property
    def CONFIGURE_IP_SECURE_ROUTING(self) -> str:
        return _("Routing")

    @property
    def CONFIGURE_IP_SECURE_TUNNEL(self) -> str:
        return _("Tunnel {address}")

    @property
    def CONFIGURE_IP_SECURE_COPY(self) -> str:
        return _("Copy")

    @property
    def IP_SECURE_PASSWORD_INVALID(self) -> str:
        return _("A password needs 1 to 20 Latin-1 characters.")

    @property
    def BTN_CLOSE(self) -> str:
        return _("Close")

    @property
    def PROJECT_INFO_CERTIFICATES(self) -> str:
        return _("Device Certificates")

    @property
    def PROJECT_CERTIFICATES_MANAGE(self) -> str:
        return _("Manage…")

    @property
    def PROJECT_CERTIFICATES_TITLE(self) -> str:
        return _("Device Certificates")

    @property
    def PROJECT_CERTIFICATES_EMPTY(self) -> str:
        return _("The project has no device certificates.")

    @property
    def PROJECT_CERTIFICATES_SERIAL(self) -> str:
        return _("Serial Number")

    @property
    def PROJECT_CERTIFICATES_DEVICE(self) -> str:
        return _("Device")

    @property
    def PROJECT_CERTIFICATES_REMOVE(self) -> str:
        return _("Remove")

    @property
    def PROJECT_CERTIFICATES_ADD(self) -> str:
        return _("Add Device Certificate…")

    @property
    def GA_SECURE_TABLES_FULL(self) -> str:
        return _("The security tables of {device} cannot hold this link.")

    @property
    def SECURE_TABLES_NO_ROOM(self) -> str:
        return _("The security tables of {device} have no room for this change.")

    @property
    def SECURE_TABLES_TOO_SMALL(self) -> str:
        return _("KNX Secure tables too small for the next download:")

    @property
    def SECURE_TABLES_KEYS_NEEDED(self) -> str:
        return _("{device}: places for group keys: {places}, needed: {needed}")

    @property
    def SECURE_TABLES_SENDERS_NEEDED(self) -> str:
        return _("{device}: places for senders: {places}, needed: {needed}")

    @property
    def SECURE_TABLES_COPY_NO_ROOM(self) -> str:
        return _(
            "The copy “{device}” needs larger security tables than its application allows."
        )

    @property
    def CONFIGURE_ROUTING_BLOCKING(self) -> str:
        return _("Point-to-Point and Broadcast")

    @property
    def ROUTING_BLOCKING_AUTO(self) -> str:
        return _("Automatic")

    @property
    def ROUTING_BLOCKING_ON(self) -> str:
        return _("Blocked")

    @property
    def ROUTING_BLOCKING_OFF(self) -> str:
        return _("Routed")

    @property
    def DALI_CONNECT_HINT(self) -> str:
        return _("Connect to a KNX interface to commission the DALI bus.")

    @property
    def DALI_READ_ONLY(self) -> str:
        return _(
            "XKNX Editor only reads this gateway so far. Use ETS to change its DALI "
            "configuration."
        )

    @property
    def DALI_READ_TEMPLATES(self) -> str:
        return _("Read Time Control")

    @property
    def DALI_TASK_TEMPLATES(self) -> str:
        return _("reading the time control")

    @property
    def DALI_TEMPLATE_NUMBER(self) -> str:
        return _("Template {number}")

    @property
    def DALI_TEMPLATE_SAME(self) -> str:
        return _("Same as in the project")

    @property
    def DALI_TEMPLATE_DIFFERS(self) -> str:
        return _("Differs from the project")

    @property
    def DALI_TEMPLATES_NOT_COMPARED(self) -> str:
        return _(
            "The project has no saved time control of this channel to compare with."
        )

    @property
    def DALI_TEMPLATE_IN_PROJECT(self) -> str:
        return _("In the project: {settings}")

    @property
    def DALI_COL_WEEKDAYS(self) -> str:
        return _("Weekdays")

    @property
    def DALI_COMMAND_ORIGIN(self) -> dict[str, str]:
        return {
            "both": _("In both"),
            "gateway": _("Only in the gateway"),
            "project": _("Only in the project"),
        }

    @property
    def DALI_PROJECT_NOT_UPDATED(self) -> str:
        return _(
            "DALI commissioning writes the gateway on the bus but does not update "
            "the project parameters; re-export the .knxproj after a DCA-side edit."
        )

    @property
    def DALI_PERSIST_LABEL(self) -> str:
        return _("DALI commissioning")

    @property
    def DALI_CHANNEL(self) -> str:
        return _("DALI Channel")

    @property
    def DALI_CHANNEL_N(self) -> str:
        return _("Channel {n}")

    @property
    def DALI_SCAN(self) -> str:
        return _("Scan Bus")

    @property
    def DALI_ALL_ON(self) -> str:
        return _("All ECGs On")

    @property
    def DALI_ALL_OFF(self) -> str:
        return _("All Off")

    @property
    def DALI_SWITCH_ON(self) -> str:
        return _("Switch On")

    @property
    def DALI_SWITCH_OFF(self) -> str:
        return _("Switch Off")

    @property
    def DALI_NEW_INSTALLATION(self) -> str:
        return _("New Installation…")

    @property
    def DALI_POST_INSTALLATION(self) -> str:
        return _("Post Installation…")

    @property
    def DALI_RUNNING(self) -> str:
        return _("Running: {task}")

    @property
    def DALI_TASK_SCAN(self) -> str:
        return _("scanning the bus")

    @property
    def DALI_TASK_BROADCAST(self) -> str:
        return _("switching all ECGs")

    @property
    def DALI_TASK_BLINK(self) -> str:
        return _("blinking")

    @property
    def DALI_TASK_BLINK_STOP(self) -> str:
        return _("stopping the blinking")

    @property
    def DALI_TASK_NEW(self) -> str:
        return _("new installation")

    @property
    def DALI_TASK_POST(self) -> str:
        return _("post installation")

    @property
    def DALI_TASK_GROUPS(self) -> str:
        return _("programming the groups")

    @property
    def DALI_TASK_SCENES(self) -> str:
        return _("programming the scenes")

    @property
    def DALI_FOUND(self) -> str:
        return _("{count} found")

    @property
    def DALI_SCAN_HINT(self) -> str:
        return _("Use 'Scan Bus' to read the DALI bus.")

    @property
    def DALI_FIRMWARE(self) -> str:
        return _("Firmware {version}")

    @property
    def DALI_CONFIRM_TITLE(self) -> str:
        return _("Confirm DALI Programming")

    @property
    def DALI_CONTINUE(self) -> str:
        return _("Continue")

    @property
    def DALI_CANCEL(self) -> str:
        return _("Cancel")

    @property
    def DALI_CONFIRM_NEW(self) -> str:
        return _(
            "New installation scans the DALI bus again and REASSIGNS the short\naddress of every ballast. This cannot be undone. Continue?"
        )

    @property
    def DALI_CONFIRM_POST(self) -> str:
        return _(
            "Post installation scans the bus for new ballasts and updates their addressing.\nThis changes the device. Continue?"
        )

    @property
    def DALI_CONFIRM_GROUPS(self) -> str:
        return _(
            "Write the group assignment to the DALI bus. This applies the groups to the\ngateway and its ballasts. Continue?"
        )

    @property
    def DALI_CONFIRM_SCENES(self) -> str:
        return _("Write the scene values to the DALI bus. Continue?")

    def DALI_ECGS_PRESENT(self, count: int) -> str:
        return _.plural(
            "{count} ECG present",
            "{count} ECGs present",
            count,
        )

    @property
    def DALI_COL_GROUP(self) -> str:
        return _("Group")

    @property
    def DALI_COL_TYPE(self) -> str:
        return _("Type")

    @property
    def DALI_COL_LONG_ADDRESS(self) -> str:
        return _("Long Address")

    @property
    def DALI_COL_ALARM(self) -> str:
        return _("Alarm")

    @property
    def DALI_BLINK(self) -> str:
        return _("Blink")

    @property
    def DALI_STOP(self) -> str:
        return _("Stop")

    @property
    def DALI_PROGRAM_GROUPS(self) -> str:
        return _("Program Groups…")

    @property
    def DALI_SCENES(self) -> str:
        return _("Scenes")

    @property
    def DALI_SCENES_HINT(self) -> str:
        return _("Assign the ECGs to groups above to define scenes.")

    @property
    def DALI_SCENE_LEVELS_HINT(self) -> str:
        return _(
            "Only ticked levels are programmed. The gateway keeps all others as they are."
        )

    @property
    def DALI_SCENE_LEVELS_HIDDEN(self) -> str:
        return _("Levels of groups without a lamp are not programmed: {groups}")

    @property
    def DALI_GROUP_EDITS_LOST(self) -> str:
        return _(
            "The scan found another lamp or none at these numbers. Their group changes were dropped: {changes}"
        )

    @property
    def DALI_SCAN_OUTDATED(self) -> str:
        return _(
            "The lamps may have new addresses now. Scan the bus before you program the groups."
        )

    @property
    def DALI_SCENE(self) -> str:
        return _("Scene")

    @property
    def DALI_SCENE_NUMBER(self) -> str:
        return _("Scene {number}")

    @property
    def DALI_GROUP_NUMBER(self) -> str:
        return _("Group {number}")

    @property
    def DALI_PROGRAM_SCENES(self) -> str:
        return _("Program Scenes…")

    @property
    def DALI_GROUP_SINGLE(self) -> str:
        return _("Single")

    @property
    def DALI_GROUP_UNASSIGNED(self) -> str:
        return _("Unassigned")

    def LOAD_PROCEDURE(self, count: int) -> str:
        return _.plural(
            "Procedure {number}  ({count} step)",
            "Procedure {number}  ({count} steps)",
            count,
        )

    @property
    def LOAD_COL_KIND(self) -> str:
        return _("Kind")

    @property
    def LOAD_COL_APPLIES_TO(self) -> str:
        return _("Applies To")

    @property
    def LOAD_COL_DETAILS(self) -> str:
        return _("Details")

    @property
    def PREFLIGHT_SCOPE(self) -> str:
        return _("Scope: {scope}")

    @property
    def SPACE_NUMBER(self) -> str:
        return _("Number")

    @property
    def SPACE_USE(self) -> str:
        return _("Use")

    @property
    def CURRENT_LINE(self) -> str:
        return _("Current Line")

    @property
    def CURRENT_LINE_NONE(self) -> str:
        return _("None")

    @property
    def CURRENT_LINE_INHERITED(self) -> str:
        return _("{line} (inherits from {space})")

    @property
    def STATUS(self) -> str:
        return _("Status")

    @property
    def STATUS_UNDEFINED(self) -> str:
        return _("Unknown")

    @property
    def STATUS_EDITING(self) -> str:
        return _("Editing")

    @property
    def STATUS_FINISHED_DESIGN(self) -> str:
        return _("Finished design")

    @property
    def STATUS_FINISHED_COMMISSIONING(self) -> str:
        return _("Finished commissioning")

    @property
    def STATUS_TESTED(self) -> str:
        return _("Tested")

    @property
    def STATUS_ACCEPTED(self) -> str:
        return _("Accepted")

    @property
    def STATUS_LOCKED(self) -> str:
        return _("Locked")

    @property
    def CONFIGURE_ADDITIONAL_ADDRESSES(self) -> str:
        return _("Additional Individual Addresses")

    @property
    def CONFIGURE_ADDITIONAL_ADDRESS(self) -> str:
        return _("Additional Individual Address")

    @property
    def BTN_ASSIGN_ADDITIONAL_ADDRESSES(self) -> str:
        return _("Assign Missing Addresses")

    @property
    def ADDITIONAL_ADDRESSES_NOT_ENOUGH(self) -> str:
        return _(
            "The line does not provide enough addresses for all necessary additional addresses."
        )

    @property
    def ADDITIONAL_ADDRESS_INVALID(self) -> str:
        return _(
            "Enter a device number from 1 to 255 or a full individual address in the device's line."
        )

    @property
    def ADDITIONAL_ADDRESS_OTHER_LINE(self) -> str:
        return _("An additional address must be in the device's line {line}.")

    @property
    def ADDITIONAL_ADDRESS_IN_USE(self) -> str:
        return _("The individual address {address} is already used in this line.")

    @property
    def ADDITIONAL_ADDRESS_NO_LINE(self) -> str:
        return _("The device is on no line: put it on a line first.")

    @property
    def HISTORY_ADDITIONAL_ADDRESS_CHANGED(self) -> str:
        return _("Changed additional address of device '{0}' from '{1}' to '{2}'.")

    @property
    def HISTORY_IP_ADDRESS_CHANGED(self) -> str:
        return _("Change assigned IP address of '{0}' to '{1}'.")

    @property
    def HISTORY_IP_CONFIG_CHANGED(self) -> str:
        return _("IP configuration of device '{0}' changed.")

    @property
    def HISTORY_ADDITIONAL_ADDRESS_NAMES(self) -> str:
        return _("Change additional address names")

    @property
    def HISTORY_ADDITIONAL_ADDRESS_DESCRIPTIONS(self) -> str:
        return _("Change additional address descriptions")

    @property
    def HISTORY_ASSIGN_ADDITIONAL_ADDRESSES(self) -> str:
        return _("Assign additional addresses")

    @property
    def HISTORY_ADDITIONAL_ADDRESSES(self) -> str:
        return _("Change additional addresses")

    # The group addresses assigned to the tunnels of an IP interface (and its USB port).
    @property
    def TUNNEL_GAS_SECTION(self) -> str:
        return _("Assigned Group Addresses")

    @property
    def TUNNEL_GAS_HINT(self) -> str:
        return _(
            "The group addresses used by programs connected through this device, such as Home"
            " Assistant. The couplers let them through."
        )

    @property
    def TUNNEL_GAS_NOT_IN_USE(self) -> str:
        return _(
            "Without an individual address the tunnel is not in use, and its group addresses do"
            " not count for the filter tables."
        )

    @property
    def TUNNEL_GAS_NONE(self) -> str:
        return _("No group addresses assigned")

    @property
    def TUNNEL_GAS_ASSIGN(self) -> str:
        return _("Assign Group Addresses…")

    @property
    def TUNNEL_GAS_TITLE(self) -> str:
        return _("Assign Group Addresses")

    @property
    def TUNNEL_GAS_SNAPSHOT(self) -> str:
        return _(
            "A main or middle group assigns the group addresses it has now, not the ones created"
            " in it later."
        )

    @property
    def TUNNEL_GAS_SUGGEST(self) -> str:
        return _("Suggest from Home Assistant…")

    @property
    def TUNNEL_GAS_SUGGEST_TITLE(self) -> str:
        return _("Suggest Group Addresses from Home Assistant")

    @property
    def TUNNEL_GAS_SUGGEST_HINT(self) -> str:
        return _(
            "Home Assistant uses these group addresses, and they are not assigned to this tunnel"
            " yet. Assign them to the tunnel Home Assistant is connected through."
        )

    @property
    def TUNNEL_GAS_NOTHING_MISSING(self) -> str:
        return _(
            "Every group address of the project that Home Assistant uses is assigned to this"
            " tunnel."
        )

    def TUNNEL_GAS_NOT_IN_PROJECT(self, count: int) -> str:
        return _.plural(
            "Home Assistant also uses {count} group address the project does not have. The Home"
            " Assistant menu can add it.",
            "Home Assistant also uses {count} group addresses the project does not have. The Home"
            " Assistant menu can add them.",
            count,
        )

    @property
    def TUNNEL_GAS_COUPLERS(self) -> str:
        return _("Group Addresses the Couplers Let Through")

    @property
    def TUNNEL_GAS_NO_COUPLERS(self) -> str:
        return _(
            "No coupler with a filter table was found. Couplers without product data are not"
            " counted."
        )

    @property
    def TUNNEL_GAS_COUPLER(self) -> str:
        return _("Coupler")

    @property
    def TUNNEL_GAS_BEFORE(self) -> str:
        return _("Before")

    @property
    def TUNNEL_GAS_AFTER(self) -> str:
        return _("After")

    @property
    def TUNNEL_GAS_APPLY(self) -> str:
        return _("Apply")

    @property
    def TUNNEL_GAS_REMOVE(self) -> str:
        return _("Remove")

    @property
    def TUNNEL_GAS_USB(self) -> str:
        return "USB"

    @property
    def TUNNEL_GAS_INTERNAL(self) -> str:
        # A bus interface inside the device itself (its own visualisation).
        return _("Internal")

    @property
    def ADDITIONAL_ADDRESS_INDEX(self) -> str:
        return "#"

    @property
    def HISTORY_EV_ADD_DEVICE(self) -> str:
        return _("Add device {name}")

    @property
    def HISTORY_EV_STORE_PLUGIN_DATA(self) -> str:
        return _("Store plugin data {name}")

    @property
    def HISTORY_EV_REMOVE_PLUGIN_DATA(self) -> str:
        return _("Remove plugin data {name}")

    @property
    def HISTORY_EV_SET_PARAMETER(self) -> str:
        return _("Set {ref} = {value}")

    @property
    def HISTORY_EV_CHANGE(self) -> str:
        return _("Change")

    @property
    def HISTORY_EV_CREATE_AREA(self) -> str:
        return _("Create area {address}")

    @property
    def HISTORY_EV_CREATE_LINE(self) -> str:
        return _("Create line {address}")

    @property
    def HISTORY_EV_ADD_SEGMENT(self) -> str:
        return _("Add segment")

    @property
    def HISTORY_EV_SET_IP_ROUTING(self) -> str:
        return _("Set IP routing of the backbone")

    @property
    def HISTORY_EV_SET_BUS_CONNECTION(self) -> str:
        return _("Set bus connection of the backbone")

    @property
    def HISTORY_EV_RENAME_SEGMENT(self) -> str:
        return _("Rename segment to {name}")

    @property
    def HISTORY_EV_SET_MEDIUM(self) -> str:
        return _("Set medium to {medium}")

    @property
    def HISTORY_EV_SET_DOMAIN_ADDRESS(self) -> str:
        return _("Set domain address")

    @property
    def HISTORY_EV_CREATE_GA(self) -> str:
        return _("Create group address {address}")

    @property
    def HISTORY_EV_CREATE_AND_LINK_GA(self) -> str:
        return _("Create group address {address} and link {target}")

    @property
    def HISTORY_EV_IMPORT_GAS(self) -> str:
        return _("Import group addresses")

    @property
    def HISTORY_EV_IMPORT_GAS_FROM(self) -> str:
        return _("Import group addresses from {file}")

    @property
    def HISTORY_EV_LINK(self) -> str:
        return _("Link group object")

    @property
    def HISTORY_EV_UNLINK(self) -> str:
        return _("Unlink group object")

    @property
    def HISTORY_EV_RENAME_AREA(self) -> str:
        return _("Rename area to {name}")

    @property
    def HISTORY_EV_RENAME_PROJECT(self) -> str:
        return _("Rename project to {name}")

    @property
    def HISTORY_EV_SET_CODE_PAGE(self) -> str:
        return _("Set codepage to {code_page}")

    @property
    def HISTORY_EV_RENAME_LINE(self) -> str:
        return _("Rename line to {name}")

    @property
    def HISTORY_EV_RENAME_DEVICE(self) -> str:
        return _("Rename device to {name}")

    @property
    def HISTORY_EV_MOVE_DEVICE(self) -> str:
        return _("Move device")

    @property
    def HISTORY_EV_UNLINK_DEVICE(self) -> str:
        return _("Unlink device")

    @property
    def HISTORY_EV_PARK_DEVICE(self) -> str:
        return _("Park device")

    @property
    def CONTEXT_PARK(self) -> str:
        # Clears a device's device number; it stays on its line ("1.5.-").
        return _("Park")

    @property
    def CONTEXT_UNLINK_LINE(self) -> str:
        # Takes a device off its line in the topology.
        return _("Unlink")

    @property
    def HISTORY_EV_SET_FLAG(self) -> str:
        return _("Set flag")

    @property
    def HISTORY_EV_SET_DPT(self) -> str:
        return _("Set datapoint type")

    @property
    def HISTORY_EV_SET_PRIORITY(self) -> str:
        return _("Set priority")

    @property
    def HISTORY_EV_SET_DESCRIPTION(self) -> str:
        return _("Set description")

    @property
    def HISTORY_EV_SET_SENDING(self) -> str:
        return _("Set sending group address")

    @property
    def PLUGIN_DECIDES_SENDING(self) -> str:
        return _(
            "The device's plug-in configuration decides on which address this object sends."
            " Change it there, in Plugin Config."
        )

    # The history entries that name what they changed: {target} is the group object ("1.1.5 #1
    # Step"), device ("1.1.5 Dimmer"), group address ("1/2/3 Light") or other element, {address}
    # the second element of a link, {flag} a flag letter, {value} the new value.
    @property
    def HISTORY_EV_FLAG_ON_OF(self) -> str:
        return _("Turn on flag {flag} of {target}")

    @property
    def HISTORY_EV_FLAG_OFF_OF(self) -> str:
        return _("Turn off flag {flag} of {target}")

    @property
    def HISTORY_EV_FLAG_RESET_OF(self) -> str:
        return _("Reset flag {flag} of {target}")

    def HISTORY_EV_FLAG_ON_SEVERAL(self, count: int) -> str:
        return _.plural(
            "Turn on flag {flag} of {count} group object",
            "Turn on flag {flag} of {count} group objects",
            count,
        )

    def HISTORY_EV_FLAG_OFF_SEVERAL(self, count: int) -> str:
        return _.plural(
            "Turn off flag {flag} of {count} group object",
            "Turn off flag {flag} of {count} group objects",
            count,
        )

    def HISTORY_EV_SET_PRIORITY_SEVERAL(self, count: int) -> str:
        return _.plural(
            "Set priority of {count} group object to {value}",
            "Set priority of {count} group objects to {value}",
            count,
        )

    def HISTORY_EV_RESET_PRIORITY_SEVERAL(self, count: int) -> str:
        return _.plural(
            "Reset priority of {count} group object",
            "Reset priority of {count} group objects",
            count,
        )

    def FLAGS_LOCKED_SKIPPED(self, count: int) -> str:
        # After a flag was set for several group objects at once.
        return _.plural(
            "{count} group object was left out, as its flag is locked.",
            "{count} group objects were left out, as their flag is locked.",
            count,
        )

    @property
    def HISTORY_EV_SET_SENDING_OF(self) -> str:
        return _("Set sending group address of {target} to {address}")

    @property
    def HISTORY_EV_SECURE_TUNNELLING_OFF_OF(self) -> str:
        return _("Deactivate secure tunneling of {target}")

    @property
    def HISTORY_EV_TUNNEL_GAS_OF(self) -> str:
        return _("Change group addresses of the tunnels of {target}")

    @property
    def HISTORY_EV_SET_DPT_OF(self) -> str:
        return _("Set datapoint type of {target} to {value}")

    @property
    def HISTORY_EV_RESET_DPT_OF(self) -> str:
        return _("Reset datapoint type of {target}")

    @property
    def HISTORY_EV_SET_PRIORITY_OF(self) -> str:
        return _("Set priority of {target} to {value}")

    @property
    def HISTORY_EV_RESET_PRIORITY_OF(self) -> str:
        return _("Reset priority of {target}")

    @property
    def HISTORY_EV_SET_DESCRIPTION_OF(self) -> str:
        return _("Set description of {target}")

    @property
    def HISTORY_EV_LINK_OF(self) -> str:
        return _("Link {target} with {address}")

    @property
    def HISTORY_EV_UNLINK_OF(self) -> str:
        return _("Unlink {target} from {address}")

    @property
    def HISTORY_EV_MOVE_DEVICE_OF(self) -> str:
        return _("Move device {target} to {address}")

    @property
    def HISTORY_EV_PARK_DEVICE_OF(self) -> str:
        return _("Park device {target}")

    @property
    def HISTORY_EV_UNLINK_DEVICE_OF(self) -> str:
        return _("Unlink device {target}")

    @property
    def HISTORY_EV_REMOVE_DEVICE_OF(self) -> str:
        return _("Remove device {target}")

    @property
    def HISTORY_EV_REMOVE_AREA_OF(self) -> str:
        return _("Remove area {target}")

    @property
    def HISTORY_EV_REMOVE_LINE_OF(self) -> str:
        return _("Remove line {target}")

    @property
    def HISTORY_EV_REMOVE_SEGMENT_OF(self) -> str:
        return _("Remove segment {target}")

    @property
    def HISTORY_EV_REMOVE_GA_OF(self) -> str:
        return _("Remove group address {target}")

    @property
    def HISTORY_EV_REMOVE_FUNCTION_OF(self) -> str:
        return _("Remove function {target}")

    @property
    def HISTORY_EV_REMOVE_FUNCTION_GA_OF(self) -> str:
        return _("Remove group address {address} from function {target}")

    @property
    def HISTORY_EV_REMOVE_SPACE_OF(self) -> str:
        return _("Remove building part {target}")

    @property
    def HISTORY_EV_REMOVE_GROUP_RANGE_OF(self) -> str:
        return _("Remove group range {target}")

    @property
    def HISTORY_EV_REMOVE_TRADE_OF(self) -> str:
        return _("Remove trade {target}")

    @property
    def HISTORY_EV_REMOVE_TRADE_DEVICE_OF(self) -> str:
        return _("Remove device {address} from trade {target}")

    # {target} is the element before the rename, {name} its new name (quoted).
    @property
    def HISTORY_EV_RENAME_AREA_OF(self) -> str:
        return _("Rename area {target} to {name}")

    @property
    def HISTORY_EV_RENAME_LINE_OF(self) -> str:
        return _("Rename line {target} to {name}")

    @property
    def HISTORY_EV_RENAME_DEVICE_OF(self) -> str:
        return _("Rename device {target} to {name}")

    @property
    def HISTORY_EV_RENAME_GA_OF(self) -> str:
        return _("Rename group address {target} to {name}")

    @property
    def HISTORY_EV_RENAME_SEGMENT_OF(self) -> str:
        return _("Rename segment {target} to {name}")

    @property
    def HISTORY_EV_RENAME_FUNCTION_OF(self) -> str:
        return _("Rename function {target} to {name}")

    @property
    def HISTORY_EV_RENAME_SPACE_OF(self) -> str:
        return _("Rename building part {target} to {name}")

    @property
    def HISTORY_EV_RENAME_GROUP_RANGE_OF(self) -> str:
        return _("Rename group range {target} to {name}")

    @property
    def HISTORY_EV_RENAME_TRADE_OF(self) -> str:
        return _("Rename trade {target} to {name}")

    @property
    def GA_ACKNOWLEDGE(self) -> str:
        return _("Acknowledge Group Address")

    @property
    def HISTORY_EV_ADD_INSTALLATION(self) -> str:
        return _("Add installation")

    @property
    def HISTORY_EV_REMOVE_DEVICE(self) -> str:
        return _("Remove device")

    @property
    def HISTORY_EV_REMOVE_AREA(self) -> str:
        return _("Remove area")

    @property
    def HISTORY_EV_REMOVE_LINE(self) -> str:
        return _("Remove line")

    @property
    def HISTORY_EV_REMOVE_SEGMENT(self) -> str:
        return _("Remove segment")

    @property
    def HISTORY_EV_REMOVE_GA(self) -> str:
        return _("Remove group address")

    @property
    def HISTORY_EV_REMOVE_FUNCTION(self) -> str:
        return _("Remove function")

    @property
    def HISTORY_EV_REMOVE_FUNCTION_GA(self) -> str:
        return _("Remove group address from function")

    @property
    def HISTORY_EV_REMOVE_SPACE(self) -> str:
        return _("Remove building part")

    @property
    def HISTORY_EV_REMOVE_GROUP_RANGE(self) -> str:
        return _("Remove group range")

    @property
    def HISTORY_EV_REMOVE(self) -> str:
        return _("Remove")

    @property
    def HISTORY_EV_UPDATE_APP(self) -> str:
        return _("Update application program")

    @property
    def HISTORY_EV_CHANGE_APP(self) -> str:
        return _("Change application program")

    @property
    def HISTORY_EV_SYNC_COM_OBJECTS(self) -> str:
        return _("Update group objects")

    @property
    def HISTORY_EV_SYNC_MODULES(self) -> str:
        return _("Update module instances")

    @property
    def HISTORY_EV_SET_GA_SECURITY(self) -> str:
        return _("Set group address security")

    @property
    def HISTORY_EV_SET_GROUP_SECURITY(self) -> str:
        return _("Set group security")

    @property
    def HISTORY_EV_SET_GA_CENTRAL(self) -> str:
        return _("Mark group address as central")

    @property
    def HISTORY_EV_UNSET_GA_CENTRAL(self) -> str:
        return _("Remove central mark from group address")

    @property
    def HISTORY_EV_SET_GA_WRITTEN_ELSEWHERE(self) -> str:
        return _("Mark group address as written by another program")

    @property
    def HISTORY_EV_UNSET_GA_WRITTEN_ELSEWHERE(self) -> str:
        return _("Mark group address as not written by another program")

    @property
    def HISTORY_EV_SET_GROUP_WRITTEN_ELSEWHERE(self) -> str:
        return _("Mark group as written by another program")

    @property
    def HISTORY_EV_UNSET_GROUP_WRITTEN_ELSEWHERE(self) -> str:
        return _("Mark group as not written by another program")

    @property
    def HISTORY_EV_SET_SECURE_COMMISSIONING(self) -> str:
        return _("Set secure commissioning")

    @property
    def HISTORY_EV_RENAME_GA(self) -> str:
        return _("Rename group address to {name}")

    @property
    def HISTORY_EV_SET_GA_ADDRESS(self) -> str:
        return _("Change group address")

    @property
    def HISTORY_EV_SET_CERTIFICATES(self) -> str:
        return _("Set device certificates")

    @property
    def HISTORY_EV_SET_DEVICE_DESCRIPTION(self) -> str:
        return _("Set device description")

    @property
    def HISTORY_EV_SET_COMMENT(self) -> str:
        return _("Set comment")

    @property
    def HISTORY_EV_SET_INSTALLATION_HINTS(self) -> str:
        return _("Set installation hints")

    @property
    def HISTORY_EV_SET_STATUS(self) -> str:
        return _("Set status to {status}")

    @property
    def HISTORY_EV_SET_SPACE_USE(self) -> str:
        return _("Set room use")

    @property
    def HISTORY_EV_SET_CURRENT_LINE(self) -> str:
        return _("Set current line")

    @property
    def HISTORY_EV_SET_FUNCTION_DESCRIPTION(self) -> str:
        return _("Set function description")

    @property
    def HISTORY_EV_CREATE_FUNCTION(self) -> str:
        return _("Create function {name}")

    @property
    def HISTORY_EV_RENAME_FUNCTION(self) -> str:
        return _("Rename function to {name}")

    @property
    def HISTORY_EV_SET_FUNCTION_TYPE(self) -> str:
        return _("Set function type")

    @property
    def HISTORY_EV_ADD_FUNCTION_GA(self) -> str:
        return _("Add group address to function")

    @property
    def HISTORY_EV_CREATE_SPACE(self) -> str:
        return _("Create building part {name}")

    @property
    def HISTORY_EV_RENAME_SPACE(self) -> str:
        return _("Rename building part to {name}")

    @property
    def HISTORY_EV_SET_SPACE_NUMBER(self) -> str:
        return _("Set building part number")

    @property
    def HISTORY_EV_SET_SPACE_DESCRIPTION(self) -> str:
        return _("Set building part description")

    @property
    def HISTORY_EV_SET_SPACE_TYPE(self) -> str:
        return _("Set building part type")

    @property
    def HISTORY_EV_MOVE_SPACE(self) -> str:
        return _("Move building part")

    @property
    def HISTORY_EV_SET_DEVICE_SPACE(self) -> str:
        return _("Assign device to building part")

    @property
    def HISTORY_EV_CREATE_TRADE(self) -> str:
        return _("Create trade {name}")

    @property
    def HISTORY_EV_RENAME_TRADE(self) -> str:
        return _("Rename trade to {name}")

    @property
    def HISTORY_EV_SET_TRADE_NUMBER(self) -> str:
        return _("Set trade number")

    @property
    def HISTORY_EV_SET_TRADE_DESCRIPTION(self) -> str:
        return _("Set trade description")

    @property
    def HISTORY_EV_MOVE_TRADE(self) -> str:
        return _("Move trade")

    @property
    def HISTORY_EV_REMOVE_TRADE(self) -> str:
        return _("Remove trade")

    @property
    def HISTORY_EV_ADD_TRADE_DEVICE(self) -> str:
        return _("Add device to trade")

    @property
    def HISTORY_EV_REMOVE_TRADE_DEVICE(self) -> str:
        return _("Remove device from trade")

    @property
    def HISTORY_EV_SET_COMMISSIONING(self) -> str:
        return _("Set commissioning state")

    @property
    def HISTORY_EV_CREATE_GROUP_RANGE(self) -> str:
        return _("Create group range {name}")

    @property
    def HISTORY_EV_RENAME_GROUP_RANGE(self) -> str:
        return _("Rename group range to {name}")

    @property
    def TOOLS_TOPOLOGY_NO_ADDRESS(self) -> str:
        return _("{device}: no individual address")

    @property
    def TOOLS_TOPOLOGY_MALFORMED(self) -> str:
        return _("{device}: malformed address '{address}'")

    @property
    def TOOLS_TOPOLOGY_DUPLICATE(self) -> str:
        return _("{device}: duplicate address {address}")

    @property
    def SMARTTOUCH_NOT_A_PANEL(self) -> str:
        return _("The device is not a touch panel the configuration supports.")

    @property
    def SMARTTOUCH_PARAMETERS_HINT(self) -> str:
        return _(
            "The panel's pages, rooms, controls and functions are configured in the {tab} tab."
        )

    @property
    def SMARTTOUCH_OPEN_PLUGIN_CONFIG(self) -> str:
        return _("Open {tab}")

    @property
    def SMARTTOUCH_NO_ALARM_SETTING(self) -> str:
        return _("The application has no setting for fault and alarm messages.")

    @property
    def SMARTTOUCH_ADD_MAIN_HOMEPAGE(self) -> str:
        return _("Add main homepage")

    @property
    def SMARTTOUCH_ADD_HOMEPAGE(self) -> str:
        return _("Add homepage")

    @property
    def SMARTTOUCH_ADD_ROOM_PAGE(self) -> str:
        return _("Add room page")

    @property
    def SMARTTOUCH_ADD_FLOOR(self) -> str:
        return _("Add floor")

    @property
    def SMARTTOUCH_ADD_ROOM(self) -> str:
        return _("Add room")

    @property
    def SMARTTOUCH_ADD_CONTROL(self) -> str:
        return _("Add control")

    @property
    def SMARTTOUCH_ADD_ALARM(self) -> str:
        return _("Add fault or alarm message")

    @property
    def SMARTTOUCH_ADD_LOGIC_FUNCTION(self) -> str:
        return _("Add logic function")

    @property
    def SMARTTOUCH_ADD_SCENE_ACTUATOR(self) -> str:
        return _("Add scene actuator")

    @property
    def SMARTTOUCH_ADD_TIME_PROGRAM(self) -> str:
        return _("Add time program")

    @property
    def SMARTTOUCH_ADD_RTC(self) -> str:
        return _("Add room temperature controller")

    @property
    def SMARTTOUCH_CHANGE_MOUNTING(self) -> str:
        return _("Change mounting position")

    @property
    def SMARTTOUCH_NO_MOUNTING(self) -> str:
        return _("The panel has no mounting position to choose.")

    @property
    def SMARTTOUCH_RENAME(self) -> str:
        return _("Rename {old} to {new}")

    @property
    def SMARTTOUCH_MOVE(self) -> str:
        return _("Move {name}")

    @property
    def SMARTTOUCH_MOVE_CONTROL(self) -> str:
        return _("Move control {name}")

    @property
    def SMARTTOUCH_RESIZE_CONTROL(self) -> str:
        return _("Resize control {name}")

    @property
    def SMARTTOUCH_DELETE(self) -> str:
        return _("Delete {name}")

    @property
    def SMARTTOUCH_ENABLE_ALARMS(self) -> str:
        return _("Enable fault and alarm messages")

    @property
    def SMARTTOUCH_DISABLE_ALARMS(self) -> str:
        return _("Disable fault and alarm messages")

    @property
    def SMARTTOUCH_NOT_SET_UP(self) -> str:
        return _("The panel is not set up yet. Set it up to add pages and controls.")

    @property
    def SMARTTOUCH_SET_UP(self) -> str:
        return _("Set Up Panel")

    @property
    def SMARTTOUCH_START_PAGES(self) -> str:
        return _("Start Pages")

    @property
    def SMARTTOUCH_BTN_ADD_HOMEPAGE(self) -> str:
        return _("Add Homepage")

    @property
    def SMARTTOUCH_BTN_ADD_PAGE(self) -> str:
        return _("Add Page")

    @property
    def SMARTTOUCH_BTN_ADD_ROOM(self) -> str:
        return _("Add Room")

    @property
    def SMARTTOUCH_BTN_ADD_FLOOR(self) -> str:
        return _("Add Floor")

    @property
    def SMARTTOUCH_SECTIONS(self) -> dict[str, str]:
        return {
            "alarms": _("Fault and Alarm Messages"),
            "logic_functions": _("Logic Functions"),
            "scene_actuators": _("Scene Actuators"),
            "time_programs": _("Time Programs"),
            "rtc_internals": _("Room Temperature Controllers"),
        }

    @property
    def SMARTTOUCH_BTN_ADD_FUNCTION(self) -> dict[str, str]:
        return {
            "alarms": _("Add Message"),
            "logic_functions": _("Add Logic Function"),
            "scene_actuators": _("Add Scene Actuator"),
            "time_programs": _("Add Time Program"),
            "rtc_internals": _("Add Room Temperature Controller"),
        }

    @property
    def SMARTTOUCH_USE_ALARMS(self) -> str:
        return _("Use fault and alarm messages")

    @property
    def SMARTTOUCH_ORPHANS(self) -> str:
        return _("Pages and Rooms Without Parent")

    @property
    def SMARTTOUCH_KINDS(self) -> dict[str, str]:
        return {
            "homepage": _("Homepage"),
            "room_page": _("Room Page"),
            "room": _("Room"),
            "floor": _("Floor"),
            "control": _("Control"),
            "alarm": _("Fault or Alarm Message"),
            "logic_function": _("Logic Function"),
            "scene_actuator": _("Scene Actuator"),
            "time_program": _("Time Program"),
            "rtc_internal": _("Room Temperature Controller"),
            "favourite": _("Favourite Control"),
        }

    @property
    def SMARTTOUCH_RENAME_BUTTON(self) -> str:
        return _("Rename…")

    @property
    def SMARTTOUCH_RENAME_TITLE(self) -> str:
        return _("Rename")

    @property
    def SMARTTOUCH_NAME(self) -> str:
        return _("Name")

    @property
    def SMARTTOUCH_MOVE_UP(self) -> str:
        return _("Move Up")

    @property
    def SMARTTOUCH_MOVE_DOWN(self) -> str:
        return _("Move Down")

    @property
    def SMARTTOUCH_DELETE_BUTTON(self) -> str:
        return _("Delete")

    @property
    def SMARTTOUCH_MOVE_CONTROL_TIPS(self) -> dict[str, str]:
        return {
            "left": _("Move left"),
            "right": _("Move right"),
            "up": _("Move up"),
            "down": _("Move down"),
        }

    @property
    def SMARTTOUCH_CONTROL_TYPE(self) -> str:
        return _("Control Type")

    @property
    def SMARTTOUCH_ADD_HINT(self) -> str:
        return _("Click a free cell to add a control of this type there.")

    @property
    def SMARTTOUCH_MOVE_HINT(self) -> str:
        return _(
            "Click a free cell to move the selected control there. Click the control again to deselect it."
        )

    @property
    def SMARTTOUCH_COLUMNS(self) -> str:
        return _("Columns")

    @property
    def SMARTTOUCH_SIZE(self) -> str:
        return _("Size")

    @property
    def SMARTTOUCH_CONTROLS_USED(self) -> str:
        return _("Controls Used")

    @property
    def SMARTTOUCH_BTN_MOUNTING(self) -> str:
        return _("Mounting Position…")

    @property
    def SMARTTOUCH_MOUNTING_TITLE(self) -> str:
        return _("Mounting Position")

    @property
    def SMARTTOUCH_LANDSCAPE(self) -> str:
        return _("Landscape")

    @property
    def SMARTTOUCH_PORTRAIT(self) -> str:
        return _("Portrait")

    @property
    def SMARTTOUCH_MOUNTING_NOTE(self) -> str:
        return _(
            "A change of the mounting position deletes every page with its controls."
        )

    @property
    def SMARTTOUCH_FIXED_SIZE(self) -> str:
        return _("Fixed size")

    @property
    def SMARTTOUCH_LIMIT_REACHED(self) -> str:
        return _("The limit is reached.")

    @property
    def SMARTTOUCH_PARAMETERS(self) -> str:
        return _("Parameters")

    @property
    def SMARTTOUCH_NO_PARAMETERS(self) -> str:
        return _("This item has no parameters.")

    def SMARTTOUCH_NAME_TOO_LONG(self, limit: int) -> str:
        return _.plural(
            "The name “{name}” is longer than {limit} byte.",
            "The name “{name}” is longer than {limit} bytes.",
            limit,
        )

    @property
    def SMARTTOUCH_OFF_GRID(self) -> str:
        return _("The place is not on the page's grid.")

    @property
    def SMARTTOUCH_DOES_NOT_FIT(self) -> str:
        return _("A {columns} x {rows} control does not fit there.")

    @property
    def SMARTTOUCH_OVERLAPS(self) -> str:
        return _("The place overlaps the control “{name}”.")

    def SMARTTOUCH_TOO_WIDE(self, columns: int) -> str:
        return _.plural(
            "The control “{name}” cannot be {columns} column wide.",
            "The control “{name}” cannot be {columns} columns wide.",
            columns,
        )

    @property
    def SMARTTOUCH_NO_SIZE(self) -> str:
        return _("The control “{name}” cannot be {columns} x {rows} cells.")

    def SMARTTOUCH_PAGE_COLUMNS(self, limit: int) -> str:
        return _.plural(
            "The control needs a page of at most {limit} column.",
            "The control needs a page of at most {limit} columns.",
            limit,
        )

    @property
    def SMARTTOUCH_LAYOUT_LOCKED(self) -> str:
        return _("The page's layout can only be changed while it has no controls.")

    @property
    def SMARTTOUCH_PREREQUISITE(self) -> str:
        return _("“{name}” can only be deleted while it is the only one.")

    @property
    def SMARTTOUCH_NO_LINK_TARGET(self) -> str:
        return _("There is no page {page} to link to.")

    @property
    def SMARTTOUCH_MINIMUM_ABOVE_MAXIMUM(self) -> str:
        return _("{parameter}: the minimum must not be above the maximum.")

    @property
    def SMARTTOUCH_INVALID_PROJECT_FILE(self) -> str:
        return _("The file is not a SmartTouch project file.")

    @property
    def SMARTTOUCH_INCOMPATIBLE_PROJECT(self) -> str:
        return _(
            "The project file does not fit the version of the panel's application."
        )

    @property
    def SMARTTOUCH_PROJECT_NOT_SET_UP(self) -> str:
        return _("The panel of the project file is not set up.")

    @property
    def SMARTTOUCH_FAILED(self) -> str:
        return _("The change could not be made: {error}")

    @property
    def SMARTTOUCH_IMPORT_PROJECT_STEP(self) -> str:
        return _("Import project file")

    @property
    def SMARTTOUCH_NO_ADDRESS(self) -> str:
        return _("The device has no individual address.")

    @property
    def SMARTTOUCH_CLEAR_ALL_STEP(self) -> str:
        return _("Set all parameters to their defaults")

    @property
    def SMARTTOUCH_REPAIR_STEP(self) -> str:
        return _("Repair panel")

    @property
    def SMARTTOUCH_PASTE_STEP(self) -> str:
        return _("Paste {name}")

    @property
    def SMARTTOUCH_FAVOURITE_NAME(self) -> str:
        return _("{name} Template {number}")

    @property
    def SMARTTOUCH_ADD_FAVOURITE_STEP(self) -> str:
        return _("Add {name} to the favourite controls")

    @property
    def SMARTTOUCH_PLACE_FAVOURITE_STEP(self) -> str:
        return _("Place {name}")

    @property
    def SMARTTOUCH_IMPORT_BUILDING_STEP(self) -> str:
        return _("Import building structure")

    @property
    def SMARTTOUCH_BTN_IMPORT_PROJECT(self) -> str:
        return _("Import Project…")

    @property
    def SMARTTOUCH_BTN_EXPORT_PROJECT(self) -> str:
        return _("Export Project…")

    @property
    def SMARTTOUCH_BTN_EXPORT_PID(self) -> str:
        return _("Export PID…")

    @property
    def SMARTTOUCH_BTN_IMPORT_BUILDING(self) -> str:
        return _("Import Building Structure…")

    @property
    def SMARTTOUCH_BTN_REPAIR(self) -> str:
        return _("Repair")

    @property
    def SMARTTOUCH_BTN_CLEAR_ALL(self) -> str:
        return _("Clear All…")

    @property
    def SMARTTOUCH_BTN_ADD_FAVOURITE(self) -> str:
        return _("Add to Favourites…")

    @property
    def SMARTTOUCH_IMPORT_TITLE(self) -> str:
        return _("Import Project File")

    @property
    def SMARTTOUCH_IMPORT_NOTE(self) -> str:
        return _(
            "The import replaces the whole configuration of the panel: every parameter goes back to its default and every group address link of the device is removed first."
        )

    @property
    def SMARTTOUCH_WITHOUT_ASSIGNMENTS(self) -> str:
        return _("Import without assignments")

    @property
    def SMARTTOUCH_WITH_ASSIGNMENTS(self) -> str:
        return _("Import with assignments")

    @property
    def SMARTTOUCH_WITHOUT_ASSIGNMENTS_HINT(self) -> str:
        return _(
            "The configuration of the file is taken, its group address links are not."
        )

    @property
    def SMARTTOUCH_WITH_ASSIGNMENTS_HINT(self) -> str:
        return _(
            "The group address links of the file are taken as well; group addresses the project lacks are created."
        )

    @property
    def SMARTTOUCH_IMPORTED(self) -> str:
        return _("Project file imported.")

    @property
    def SMARTTOUCH_IMPORT_COUNTS(self) -> str:
        return _(
            "Links made: {linked}. Group addresses created: {created}. Links left out: {skipped}."
        )

    @property
    def SMARTTOUCH_CLEAR_ALL_TITLE(self) -> str:
        return _("Clear All")

    @property
    def SMARTTOUCH_CLEAR_ALL_CONFIRM(self) -> str:
        return _(
            "Set all parameters of the panel to their defaults? Every group address link of the device is removed; the favourite controls are kept."
        )

    @property
    def SMARTTOUCH_REPAIRED(self) -> str:
        return _("The panel is repaired.")

    @property
    def SMARTTOUCH_REMOVES_LINKS(self) -> str:
        return _("The change removes these group address links. Undo brings them back.")

    @property
    def SMARTTOUCH_CHANGED_MEANWHILE(self) -> str:
        return _("The panel has changed meanwhile. Please try again.")

    @property
    def SMARTTOUCH_NOTHING_TO_REPAIR(self) -> str:
        return _("There was nothing to repair.")

    @property
    def SMARTTOUCH_BUILDING_TITLE(self) -> str:
        return _("Import Building Structure")

    @property
    def SMARTTOUCH_BUILDING_NOTE(self) -> str:
        return _(
            "Only the floors and rooms are imported. Floors and rooms the panel already has by that name are kept; new rooms get no page."
        )

    @property
    def SMARTTOUCH_BUILDING_TOP_LEVEL(self) -> str:
        return _("Rooms on the top level")

    @property
    def SMARTTOUCH_NO_BUILDING(self) -> str:
        return _("The buildings of the project have no floors or rooms.")

    @property
    def SMARTTOUCH_BUILDING_COUNTS(self) -> str:
        return _("Floors added: {floors}. Rooms added: {rooms}.")

    @property
    def SMARTTOUCH_BUILDING_SKIPPED(self) -> str:
        return _("Not added, the limit is reached: {names}")

    @property
    def SMARTTOUCH_FAVOURITES(self) -> str:
        return _("Favourite Controls")

    @property
    def SMARTTOUCH_FAVOURITE_TITLE(self) -> str:
        return _("Add to Favourites")

    @property
    def SMARTTOUCH_PASTE_ENTRY(self) -> str:
        return _("Paste “{name}”")

    @property
    def SMARTTOUCH_FAVOURITE_ENTRY(self) -> str:
        return _("Favourite “{name}”")

    @property
    def SMARTTOUCH_PASTE_HINT(self) -> str:
        return _("Click a free cell to paste the control there.")

    @property
    def SMARTTOUCH_PLACE_HINT(self) -> str:
        return _("Click a free cell to place the favourite control there.")

    @property
    def SMARTTOUCH_NOTHING_TO_PASTE(self) -> str:
        return _("Copy or cut an item first.")

    @property
    def SMARTTOUCH_PASTE_ON_PAGE(self) -> str:
        return _("Choose a free cell of a page to paste the control on.")

    @property
    def SMARTTOUCH_CANNOT_PASTE_HERE(self) -> str:
        return _("It cannot be pasted into the selected item.")

    @property
    def SMARTTOUCH_PROJECT_FILTER(self) -> str:
        return _("SmartTouch project files")

    @property
    def SMARTTOUCH_PID_FILTER(self) -> str:
        return _("Image files")

    @property
    def RCP_NATIVE_OBJECT_EDIT_REQUIRED(self) -> str:
        return _("Edit the individual control's object flags in Plugin Config.")

    @property
    def RCP_NATIVE_LINKS_DIFFER(self) -> str:
        return _(
            "Project group links differ from the panel. Edit the control's links in Plugin Config or import the stored configuration."
        )

    @property
    def RCP_RECOVERY_READ_ONLY(self) -> str:
        return _(
            "Recovered memory is read-only. Slot identities and some settings are unknown; import an .rcp project to edit or program this panel."
        )

    @property
    def RCP_LINKS(self) -> str:
        return _("Group Addresses (* Sends, @ Internal)")

    @property
    def RCP_LINKS_HINT(self) -> str:
        return _("E.g. 1/2/3*, 1/2/4")

    @property
    def RCP_PROJECT_IMPORT_ONLY(self) -> str:
        return _("Import this configuration using its .rcp project file.")

    @property
    def PLUGIN_PRODUCT_IMPORT(self) -> str:
        return _("Import Product Data…")

    @property
    def PLUGIN_PRODUCT_DOWNLOAD(self) -> str:
        return _("Download Product Data")

    @property
    def RCP_PRODUCT_DATA_MISSING(self) -> str:
        return _(
            "To set up or edit this panel ({order_number}), import the product data of the RCP tool by ABB/Busch-Jaeger: the file RCP_TOOL_SOW_XX_V1-3-447_2CKA000092E2005.zip from the ABB Library."
        )

    @property
    def PLUGIN_PRODUCT_IMPORTING(self) -> str:
        return _("Importing product data…")

    @property
    def PLUGIN_PRODUCT_IMPORTING_PROGRESS(self) -> str:
        return _("Importing product data… {done}/{total}")

    @property
    def PLUGIN_PRODUCT_IMPORTED(self) -> str:
        return _("Product data imported.")

    @property
    def PLUGIN_PRODUCT_LIST(self) -> str:
        return _("Product data: {products}")

    @property
    def PLUGIN_PRODUCT_UNSUPPORTED(self) -> str:
        return _("Not supported (older format): {products}")

    @property
    def PLUGIN_FILES_PRODUCT_HINT(self) -> str:
        return _(
            "Download the manufacturer's tool, then import the downloaded file without unpacking it."
        )

    @property
    def PLUGIN_FILES_FOLDER_HINT(self) -> str:
        return _("Or import the product data from the folder of an installed tool.")

    @property
    def RCP_PRODUCT_FOLDER_HINT(self) -> str:
        return _(
            "Or import the product data from the folder of the installed RCP tool, typically C:\\Program Files (x86)\\EIB-Programs\\RCP-Tool."
        )

    @property
    def PLUGIN_FILES_PROJECT_HINT(self) -> str:
        return _(
            "Exchange the configuration with the manufacturer's tool as a {extension} file."
        )

    @property
    def PLUGIN_FILES_PROJECT_IMAGE_HINT(self) -> str:
        return _(
            "Exchange the configuration with the manufacturer's tool as a {extension} file, or "
            "rebuild it from a memory image read off a device ({image})."
        )

    @property
    def PLUGIN_FILES_IMAGE_HINT(self) -> str:
        return _(
            "Save the memory image the device is programmed with as a {extension} file."
        )

    @property
    def PLUGIN_EXPORT_IMAGE(self) -> str:
        return _("Export Compiled Image…")

    @property
    def RCP_NOT_A_PANEL(self) -> str:
        return _("The device is not a SMARTtouch configured with ABB's RCP tool.")

    @property
    def RCP_UNKNOWN_OBJECT_SIZE(self) -> str:
        return _("Linked SMARTtouch objects have no known size: {objects}.")

    @property
    def PLUGIN_MISSING_GROUP_ADDRESSES(self) -> str:
        return _("Group addresses missing from the project: {addresses}")

    @property
    def PLUGIN_IMPORT_MISSING_GROUP_ADDRESSES(self) -> str:
        return _(
            "{message}. Create them, or import the file without its group addresses?"
        )

    @property
    def PLUGIN_IMPORT_CREATE_MISSING_GROUP_ADDRESSES(self) -> str:
        return _("{message}. Create them?")

    @property
    def PLUGIN_IMPORT_CREATE_GROUP_ADDRESSES(self) -> str:
        return _("Create Group Addresses")

    @property
    def PLUGIN_IMPORT_WITHOUT_GROUP_ADDRESSES(self) -> str:
        return _("Import without Group Addresses")

    @property
    def GIRA_LKEXT_NO_CHARSET(self) -> str:
        return _("The files hold no SmartSensor character set.")

    @property
    def GIRA_LKEXT_CHARSET_HINT(self) -> str:
        return _(
            "Import the character set from a project (.knxproj) or configuration export (.rbg) with a configured SmartSensor, or the plug-in's file CharsetSmartSensor.ezs."
        )

    @property
    def GIRA_LKEXT_CHARSET_FOLDER_HINT(self) -> str:
        return _(
            "Or import it from the folder of the installed SmartSensor plug-in (LkExt\\SmartSensor\\CharacterSet)."
        )

    @property
    def GIRA_LKEXT_CHARSET_FILES(self) -> str:
        return _("Character set, project or configuration export")

    @property
    def GIRA_LKEXT_CHARSET_MISSING(self) -> str:
        return _(
            "The display needs the SmartSensor's character set: import it as product data."
        )

    @property
    def GIRA_LKEXT_UNKNOWN_OBJECT(self) -> str:
        return _("The application has no group object {number} of type {type}.")

    @property
    def GIRA_LKEXT_FIXED_PRIORITY(self) -> str:
        return _(
            "The group objects of a SmartSensor always have the priority {priority}. It cannot be changed."
        )

    @property
    def GIRA_LKEXT_NO_ADDRESS(self) -> str:
        return _("The SmartSensor needs an individual address to be compiled.")

    @property
    def GIRA_LKEXT_OBJECT(self) -> str:
        return _("Object {number}")

    @property
    def GIRA_LKEXT_NOT_A_SENSOR(self) -> str:
        return _(
            "The device is no Gira SmartSensor with a configuration the editor supports."
        )

    @property
    def GIRA_LKEXT_NO_CONFIGURATION(self) -> str:
        return _("The file holds no configuration of a Gira SmartSensor.")

    @property
    def GIRA_LKEXT_OTHER_APPLICATION(self) -> str:
        return _(
            "The file holds the configuration of another application ({application}), "
            "not of a Gira SmartSensor."
        )

    @property
    def GIRA_LKEXT_RECOVERY_DEFAULTS(self) -> str:
        return _(
            "The SmartSensor does not keep the names, the update flags of the objects, the "
            "polarities of the standby and knob objects, the brightness value, the password "
            "mask texts and the second language of some display texts: they get the "
            "plug-in's defaults."
        )

    @property
    def GIRA_LKEXT_RECOVERY_DEFAULT(self) -> str:
        return _("{unit}: {parameter} = {value}")

    @property
    def GIRA_LKEXT_MOVE_UP(self) -> str:
        return _("Move Up")

    @property
    def GIRA_LKEXT_MOVE_DOWN(self) -> str:
        return _("Move Down")

    @property
    def GIRA_LKEXT_NAME(self) -> str:
        return _("Name")

    @property
    def GIRA_LKEXT_DELETE(self) -> str:
        return _("Delete")

    @property
    def GIRA_LKEXT_PICTURES(self) -> str:
        return _("Background Pictures")

    @property
    def GIRA_LKEXT_PICTURE_ADD(self) -> str:
        return _("Add Picture…")

    @property
    def GIRA_LKEXT_PICTURE_FILES(self) -> str:
        return _("Pictures")

    @property
    def GIRA_LKEXT_PICTURE_EXPORT(self) -> str:
        return _("Export…")

    @property
    def GIRA_LKEXT_INTERNAL_CREATE(self) -> str:
        return _("Create Internal Group")

    @property
    def GIRA_LKEXT_INTERNAL_LINK(self) -> str:
        return _("Link Object")

    @property
    def GIRA_LKEXT_INTERNAL_UNLINK(self) -> str:
        return _("Unlink Object {number}")

    @property
    def GIRA_LKEXT_RESOURCES(self) -> str:
        return _("Resources")

    @property
    def GIRA_LKEXT_RESET(self) -> str:
        return _("Reset Settings…")

    @property
    def GIRA_LKEXT_RESET_QUESTION(self) -> str:
        return _(
            "All configured data of the SmartSensor is lost: it gets the plug-in's defaults "
            "and its group objects lose their links. Continue?"
        )


S = ProjectStrings()
