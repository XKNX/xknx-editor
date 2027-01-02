"""Project service messages shared with the windows and MCP tools."""

from collections.abc import Sequence
from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("project", _locale_dir)


class ProjectMessages:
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
    def NEWER_COPY_OPENED(self) -> str:
        return _(
            "A copy of the project was opened: {path}. The project of the newer version stays as "
            "it is."
        )

    @property
    def NEWER_COPY_FAILED(self) -> str:
        return _("The project could not be copied to {path}: {error}")

    @property
    def NEWER_BACKUP(self) -> str:
        return _(
            "A newer version of the editor has written this backup, and this version does not "
            "know everything in it: changes you make here can lose data. The backup stays as it "
            "is."
        )

    @property
    def STEP_OF_NEWER_VERSION(self) -> str:
        return _(
            "A newer version of the editor made this step, so this version cannot undo or redo "
            "it. Update the editor to do that."
        )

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
    def GIRA_GATEWAY_EXPORT_XML(self) -> str:
        return _("Export Gateway XML…")

    @property
    def GIRA_GATEWAY_STEP(self) -> str:
        return _("Step")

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
    def E64_DESCRIPTION_TEXT_LOSS(self) -> str:
        return _("These descriptions cannot be preserved as TXT. Choose XML.")

    @property
    def E64_INPUT_INCOMPATIBLE(self) -> str:
        return _("The input types are not compatible.")

    @property
    def E64_INPUT_ASSIGNED(self) -> str:
        return _("This physical input is already assigned.")

    @property
    def E64_READ_REPORT(self) -> str:
        return _("Read Report")

    @property
    def E64_STATUS(self) -> str:
        return _("Status")

    @property
    def E64_BRIGHTNESS(self) -> str:
        return _("Brightness")

    @property
    def E64_COLOR(self) -> str:
        return _("Color")

    @property
    def E64_COLOR_TEMPERATURE(self) -> str:
        return _("Color Temperature")

    @property
    def E64_ECG(self) -> str:
        return _("ECG")

    @property
    def E64_EFFECTS(self) -> str:
        return _("Effects")

    @property
    def E64_INPUT_DEVICES(self) -> str:
        return _("Input Devices")

    @property
    def E64_KEEP_COLOR(self) -> str:
        return _("Keep Color")

    @property
    def KEEP_COLOR(self) -> str:
        return _("Keep color")

    @property
    def E64_CALL_SCENE(self) -> str:
        return _("Call scene")

    @property
    def E64_NO_ENTRIES(self) -> str:
        return _("No entries")

    @property
    def E64_SHORT_ADDRESS(self) -> str:
        return _("Short Address")

    @property
    def E64_TIME(self) -> str:
        return _("Time")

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
    def E64_IMPORT_XML(self) -> str:
        return _("Import DCA XML…")

    @property
    def MDT_FIRMWARE_READ(self) -> str:
        return _("Read Firmware Version")

    @property
    def MDT_FIRMWARE_IMPORT(self) -> str:
        return _("Import Firmware Catalog (.etsapp/.zip)…")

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
    def MDT_ADD_DEFAULT_LIBRARY(self) -> str:
        return _("Import from .etsapp…")

    @property
    def MDT_LOAD_DEFAULTS(self) -> str:
        return _("Load Default Symbols")

    @property
    def MDT_IMPORT_LIBRARY(self) -> str:
        return _("Import Symbol Library…")

    @property
    def MDT_SYNCHRONIZE_SYMBOLS(self) -> str:
        return _("Synchronize Symbols")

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
    def MDT_PROGRAM_SYMBOLS(self) -> str:
        return _("Program Symbols…")

    @property
    def MDT_COMPARE_SYMBOLS(self) -> str:
        return _("Compare Symbols with Device")

    @property
    def MDT_SYMBOL(self) -> str:
        return _("Symbol")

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
    def PLUGIN_NATIVE_SETUP(self) -> str:
        return _("Set Up Plugin")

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
    def LATENCY_INVALID(self) -> str:
        return _(
            "The network latency must be a number of milliseconds from 1 to 65535."
        )

    @property
    def MULTICAST_ADDRESS_INVALID(self) -> str:
        return _("Enter a multicast address from 224.0.0.0 to 239.255.255.255.")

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
    def TOOLS_SHIFT_INVALID(self) -> str:
        return _("(out of range)")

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
    def PANEL_GROUP_ADDRESS(self) -> str:
        return _("Group Address")

    @property
    def PANEL_FUNCTION(self) -> str:
        return _("Function")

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
    def PANEL_TOPOLOGY(self) -> str:
        return _("Topology")

    @property
    def PASTE_CANNOT_MOVE(self) -> str:
        return _("What was cut cannot be moved there.")

    @property
    def PASTE_NO_GA_ROOM(self) -> str:
        return _("The group has too few free group addresses for the copies.")

    @property
    def ELEMENT_DELETED(self) -> str:
        # An element something was asked for (to paste, to add to) was deleted elsewhere before
        # the user answered.
        return _("The element was deleted in the meantime.")

    @property
    def PASTE_NO_RANGE_ROOM(self) -> str:
        return _("The maximum number of group ranges has been reached.")

    @property
    def PASTE_NO_TARGET_RANGE(self) -> str:
        return _("There is no group for the new group addresses.")

    @property
    def HISTORY_EV_COPIED(self) -> str:
        return _("Copied '{name}' to '{target}'.")

    @property
    def HISTORY_RESTORED_DEVICE(self) -> str:
        return _("Restored '{device}' from a backup.")

    def HISTORY_EV_COPIED_DEVICES(self, count: int) -> str:
        return _.plural(
            "Copied {count} device to '{target}'.",
            "Copied {count} devices to '{target}'.",
            count,
        )

    def HISTORY_EV_ASSIGNED_DEVICES(self, count: int) -> str:
        # {target}: a room or another building part.
        return _.plural(
            "Assigned {count} device to '{target}'.",
            "Assigned {count} devices to '{target}'.",
            count,
        )

    def SPACES_ASSIGN_LEFT_OUT(self, count: int) -> str:
        # Devices ticked to go into a room, which another window changed before the click.
        return _.plural(
            "{count} device was left out: it was moved or deleted in the meantime.",
            "{count} devices were left out: they were moved or deleted in the meantime.",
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
    def PANEL_GROUP_ADDRESSES(self) -> str:
        return _("Group Addresses")

    @property
    def PANEL_BUILDINGS(self) -> str:
        return _("Buildings")

    @property
    def HISTORY_EV_PASTED_CONFIG(self) -> str:
        return _("Pasted configuration")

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

    @property
    def ML_COL_DPT(self) -> str:
        return _("DPT")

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
    def TOOLS_REPLACE_ITSELF(self) -> str:
        return _("A device cannot replace itself. Select another device.")

    def TOOLS_REPLACE_DONE(self, count: int) -> str:
        return _.plural(
            "Replaced; re-mapped {count} group object",
            "Replaced; re-mapped {count} group objects",
            count,
        )

    @property
    def DEVICE_CERTIFICATE_REQUIRED(self) -> str:
        return _("The device certificate (FDSK) is missing.")

    @property
    def SECURE_DOWNLOAD_PASSWORD_REQUIRED(self) -> str:
        return _("Set a project password first: it protects the device keys.")

    @property
    def TOOLS_DIFF_WRONG_PASSWORD(self) -> str:
        return _("Wrong password, please try again.")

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
    def COPY_BAD_TARGET_TYPE(self) -> str:
        return _("“{name}” cannot be at the chosen place. Choose as target: {places}")

    @property
    def COPY_NAMES_FIND_MISSING(self) -> str:
        return _("Enter the text that the names of the copies replace.")

    @property
    def COPY_NAMES_MISSING(self) -> str:
        return _("Enter a name for each copy.")

    @property
    def COPY_NAMES_COUNT(self) -> str:
        return _("Each copy needs one name. Given: {names}, {copies}")

    def COPY_NAMES_GIVEN(self, count: int) -> str:
        return _.plural("{count} name", "{count} names", count)

    def COPY_COPIES_GIVEN(self, count: int) -> str:
        return _.plural("{count} copy", "{count} copies", count)

    @property
    def COPY_NAME_TOO_LONG(self) -> str:
        return _("This name would be too long: {name}")

    @property
    def COPY_BAD_REGEX(self) -> str:
        return _("Invalid regular expression: {error}")

    def TOOLS_COPY_DONE(self, count: int) -> str:
        return _.plural(
            "Created {count} copy",
            "Created {count} copies",
            count,
        )

    def COPY_SHARED(self, addresses: Sequence[str]) -> str:
        """The group addresses the copies share with their source (the first of a long list)."""
        shown = list(addresses[:10])
        if (more := len(addresses) - len(shown)) > 0:
            shown.append(self.PARAMETER_REMOVED_LINKS_MORE.format(count=more))
        return _.plural(
            "The copies use {count} group address of the source: {addresses}",
            "The copies use {count} group addresses of the source: {addresses}",
            len(addresses),
        ).format(count=len(addresses), addresses=", ".join(shown))

    def TOOLS_SHIFT_DONE(self, count: int) -> str:
        return _.plural(
            "Shifted {count} address",
            "Shifted {count} addresses",
            count,
        )

    def TOOLS_SHIFT_GA_DONE(self, count: int) -> str:
        return _.plural(
            "Shifted {count} group address",
            "Shifted {count} group addresses",
            count,
        )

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
    def SUGGEST_FUNCTIONS_SEARCHING(self) -> str:
        return _("Searching for lights and blinds…")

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
    def TRADES_DEFAULT(self) -> str:
        return _("New trade")

    @property
    def SPACES_DEFAULT_FUNCTION(self) -> str:
        # The name a new custom function gets when none is entered.
        return _("New function")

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

    def FUNCTION_ROLE(self, role: str) -> str:
        """What a group address is for in a building function (the role the project stores); one
        the editor does not know as it is. A method, as the Buildings tree asks for it per row."""
        # Of a light: switching it, dimming it step by step, setting its brightness, and telling
        # whether it is on and how bright it is. Of a blind: moving it, stopping it (or turning its
        # slats one step), the position it is to move to, where it is, and what moves it to safety.
        # Of a heating: the temperature measured and the one wanted, how far the valve is open or
        # only that it is, comfort or economy, and whether a window is open.
        match role:
            case "SwitchOnOff":
                return _("Switching")
            case "InfoOnOff":
                return _("State")
            case "DimmingControl":
                return _("Dimming")
            case "DimmingValue":
                return _("Brightness")
            case "InfoDimmingValue":
                return _("Brightness State")
            case "MoveUpDown":
                return _("Up/Down")
            case "StopStepUpDown":
                return _("Stop/Step")
            case "TargetPositionBlindsPercentage":
                return _("Target Position")
            case "TargetPositionSlatPercentage":
                return _("Target Slat Position")
            case "CurrentAbsolutePositionBlindsPercentage":
                return _("Current Position")
            case "CurrentAbsolutePositionSlatPercentage":
                return _("Current Slat Position")
            case "WindAlarm":
                return _("Wind Alarm")
            case "RainAlarm":
                return _("Rain Alarm")
            case "TempRoom":
                return _("Room Temperature")
            case "TempRoomSetpoint":
                return _("Setpoint Temperature")
            case "ValvePosition":
                return _("Valve Position")
            case "ValveSwitch":
                return _("Valve")
            case "HVACMode":
                return _("HVAC Mode")
            case "WindowStatus":
                return _("Window Contact")
            case _:
                return role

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
    def CODE_PAGE_WINDOWS_1250(self) -> str:
        return _("Central European (Windows-1250)")

    @property
    def CODE_PAGE_WINDOWS_1251(self) -> str:
        return _("Cyrillic (Windows-1251)")

    @property
    def CODE_PAGE_WINDOWS_1252(self) -> str:
        return _("Western European (Windows-1252)")

    @property
    def CODE_PAGE_WINDOWS_1253(self) -> str:
        return _("Greek (Windows-1253)")

    @property
    def CODE_PAGE_WINDOWS_1254(self) -> str:
        return _("Turkish (Windows-1254)")

    @property
    def CODE_PAGE_WINDOWS_1255(self) -> str:
        return _("Hebrew (Windows-1255)")

    @property
    def CODE_PAGE_WINDOWS_1256(self) -> str:
        return _("Arabic (Windows-1256)")

    @property
    def CODE_PAGE_WINDOWS_1257(self) -> str:
        return _("Baltic Rim (Windows-1257)")

    @property
    def CODE_PAGE_WINDOWS_1258(self) -> str:
        return _("Vietnamese (Windows-1258)")

    @property
    def CODE_PAGE_WINDOWS_874(self) -> str:
        return _("Thai (Windows-874)")

    @property
    def CODE_PAGE_WINDOWS_932(self) -> str:
        return _("Japanese (Windows-932)")

    @property
    def CODE_PAGE_WINDOWS_936(self) -> str:
        return _("Simplified Chinese (Windows-936)")

    @property
    def CODE_PAGE_WINDOWS_949(self) -> str:
        return _("Korean (Windows-949)")

    @property
    def CODE_PAGE_WINDOWS_950(self) -> str:
        return _("Traditional Chinese (Windows-950)")

    @property
    def RECOVERED_GROUP_OBJECTS(self) -> str:
        return _("Group Objects")

    @property
    def EDITOR_TAB_GROUP_OBJECTS(self) -> str:
        return _("Group Objects ({count})")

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
    def PLUGIN_ACTION_FILE_TOO_LARGE(self) -> str:
        return _("The file is too large.")

    @property
    def PLUGIN_PARAMS_PROGRAM_DCA(self) -> str:
        return _("Program DCA State")

    @property
    def SIEMENS_DALI_SCAN_BUS(self) -> str:
        return _("Read DALI Bus")

    @property
    def SIEMENS_DALI2_OUTDATED(self) -> str:
        return _("The DALI devices may have other addresses now. Read them again.")

    @property
    def SIEMENS_DALI2_EDIT_LABEL(self) -> str:
        return _("Edit Siemens DALI-2 channel assignment")

    @property
    def SIEMENS_DALI2_LINE2_READ_ONLY(self) -> str:
        return _(
            "Line 2 channel assignments are read-only until a Siemens N 141/32 project confirms how channels on line 2 are numbered."
        )

    @property
    def SIEMENS_DALI2_ERR_LINE_CONFIG(self) -> str:
        return _(
            "Line 1 must be set to normal bus operation (DaliLine.0.LineConfig = 1) before assigning channels."
        )

    @property
    def SIEMENS_DALI2_ERR_NO_FREE_SLOT(self) -> str:
        return _("No free mapping slot is available on line 1.")

    @property
    def SIEMENS_DALI2_ERR_NO_ECG_CHANNELS(self) -> str:
        return _(
            "No ECG channels are enabled on line 1 (increase DaliLine.0.ChannelCount first)."
        )

    @property
    def SIEMENS_DALI2_ERR_ECG_RANDOM_REQUIRED(self) -> str:
        return _("A random address is required to assign a newly discovered ECG.")

    @property
    def SIEMENS_DALI2_ERR_ECG_RANDOM_TAKEN(self) -> str:
        return _(
            "Random address {address} is already assigned to ECG {short_address}; unassign it first."
        )

    @property
    def SIEMENS_DALI2_ERR_ECG_NOT_ASSIGNED(self) -> str:
        return _("ECG {short_address} is not assigned on line {line}.")

    @property
    def SIEMENS_DALI2_ERR_RESOLUTION_BRIGHTNESS_ONLY(self) -> str:
        return _("A resolution only applies to brightness sensors.")

    @property
    def SIEMENS_DALI2_ERR_KIND_UNSUPPORTED(self) -> str:
        return _("Channel type not supported by this application version: {kind}.")

    @property
    def SIEMENS_DALI2_ERR_NO_CHANNELS_OF_TYPE(self) -> str:
        return _(
            "No channels of this type are enabled on line 1 (increase {parameter} first)."
        )

    @property
    def SIEMENS_DALI2_ERR_SENSOR_KIND_TAKEN(self) -> str:
        return _(
            "Input device {short_address} instance {instance_number} is already assigned as {kind}; unassign it first."
        )

    @property
    def SIEMENS_DALI2_ERR_SENSOR_MAPPED(self) -> str:
        return _(
            "Input device {short_address} is already mapped with random address {address}."
        )

    @property
    def SIEMENS_DALI2_ERR_SENSOR_RANDOM_TAKEN(self) -> str:
        return _(
            "Random address {address} is already assigned to input device {short_address}; unassign it first."
        )

    @property
    def SIEMENS_DALI2_ERR_SENSOR_RANDOM_REQUIRED(self) -> str:
        return _(
            "A random address is required to assign an input device that is not in the cached inventory."
        )

    @property
    def SIEMENS_DALI2_ERR_SENSOR_TYPE(self) -> str:
        return _(
            "Input device {short_address} instance {instance_number} has DALI type {actual}, but this channel type needs type {expected}."
        )

    @property
    def SIEMENS_DALI2_ERR_CHANNEL_TAKEN(self) -> str:
        return _(
            "{channel} is already assigned to input device {short_address} instance {instance_number}; unassign it first."
        )

    @property
    def SIEMENS_DALI2_ERR_RESOLUTION_REQUIRED(self) -> str:
        return _("A resolution from 0 to 254 is required for brightness sensors.")

    @property
    def SIEMENS_DALI2_ERR_SENSOR_NOT_ASSIGNED(self) -> str:
        return _(
            "Input device {short_address} instance {instance_number} is not assigned on line {line}."
        )

    @property
    def GIRA_DALI_SYNC_LABEL(self) -> str:
        return _("Sync Gira DALI configuration to project")

    @property
    def GIRA_DALI_IDENTIFY(self) -> str:
        return _("Identify")

    @property
    def GIRA_DALI_LEARN_SCENE(self) -> str:
        return _("Learn Scene")

    @property
    def GIRA_DALI_EDIT_LABEL(self) -> str:
        return _("Edit Gira DALI configuration")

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
    def GIRA_DALI_READ_LIVE_STATE(self) -> str:
        return _("Read Live State")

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
    def GIRA_DALI_LAMP_OFF(self) -> str:
        return _("Off")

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
    def GIRA_DALI_PROJECT_ID_MISMATCH(self) -> str:
        return _(
            "Bus Project ID differs from the saved project. Confirm before overwriting."
        )

    @property
    def GIRA_DALI_CONFIRM_RESET_SENSORS(self) -> str:
        return _("Factory reset all DALI-2 control devices on this line?")

    @property
    def GIRA_DALI_CONFIRM_SEARCH_NEW(self) -> str:
        return _(
            "The gateway's Project ID differs from the saved project. Search for new ECGs anyway?"
        )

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
    def GIRA_DALI_CENTRAL_MODE(self) -> str:
        return _(
            "Central addressing mode is active. Group and single-device assignments are locked."
        )

    @property
    def GIRA_DALI_MAY_BE_LOCKED(self) -> str:
        return _(
            "The DALI line may still be locked. Once the gateway can be reached, run the command again: it releases the lock when it ends."
        )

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
    def GIRA_DALI_SINGLE_DEVICE_KEEPS_ADDRESS(self) -> str:
        return _(
            "A single device always has a short address. To change it, assign another ECG. "
            "If another single device has that ECG, the two swap their short addresses."
        )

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
    def GIRA_DALI_ERR_ECGS_MOVED(self) -> str:
        return _(
            "Groups not written: the gateway has these ECGs of the project at other short addresses: {addresses}. Program the short addresses first."
        )

    @property
    def GIRA_DALI_ERR_ECGS_UNKNOWN(self) -> str:
        return _(
            "Groups not written: the gateway does not know these ECGs of the project: {addresses}. Scan the bus and sync it to the project, then check the groups, names and single devices."
        )

    @property
    def GIRA_DALI_ERR_SHORT_ADDRESS_RANGE(self) -> str:
        return _("Short address must be in 0..{max_sa}, got {sa}.")

    @property
    def GIRA_DALI_ERR_DEVICE_NO_RANGE(self) -> str:
        return _("Single device number must be in 1..{max_device}, got {device_no}.")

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
    def CONFIGURE_NAME(self) -> str:
        return _("Name")

    @property
    def BTN_EVAL_DEVICE(self) -> str:
        return _("Test Programming")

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
    def OVERWRITE_ADDRESS_INVALID(self) -> str:
        return _("Enter the device's current individual address, e.g. 1.1.5.")

    @property
    def SCOPE_INDIVIDUAL_ADDRESS_SERIAL(self) -> str:
        return _("Individual Address via Serial Number")

    @property
    def SERIAL_NUMBER_ALREADY_USED(self) -> str:
        return _("The serial number is already associated with device {device}.")

    @property
    def CONFIGURE_APPLICATION(self) -> str:
        return _("Application")

    @property
    def CONFIGURE_APP_VERSION(self) -> str:
        return _("Application Version")

    @property
    def BTN_RESTART_DEVICE(self) -> str:
        return _("Restart")

    @property
    def BTN_PROGRAMMING_LED_ON(self) -> str:
        return _("Switch Programming Mode On")

    @property
    def BTN_PROGRAMMING_LED_OFF(self) -> str:
        return _("Switch Programming Mode Off")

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
    def RESET_POPUP_TITLE(self) -> str:
        return _("Master Reset")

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
    def PROGRAM_COMPARE_MATCHES(self) -> str:
        return _("The reported value matches {devices} in this project.")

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
    def CONFIGURE_IP_CONFIG(self) -> str:
        return _("IP Configuration")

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

    def CHANNEL_EDIT_RESULT(self, applied: int, left_out: list[str]) -> str:
        """What "Apply changes to all channels" did: in how many other channels the value was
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
            lines.append(self._channels_left_out(left_out, left_out))
        return "\n".join(lines) or _("No matching parameter found in other channels")

    def DRAG_DEVICES(self, count: int) -> str:
        return _.plural(
            "{count} device",
            "{count} devices",
            count,
        )

    @staticmethod
    def _channels_left_out(left_out: list[str], shown: list[str]) -> str:
        return _.plural(
            "Not changed in {count} channel: {channels}",
            "Not changed in {count} channels: {channels}",
            len(left_out),
        ).format(count=len(left_out), channels=", ".join(shown))

    def CHANNELS_OF_DEVICES_EDIT_RESULT(
        self,
        devices: int,
        channels: int,
        devices_left_out: list[str],
        channels_left_out: list[str],
    ) -> str:
        """What an edit in all channels of all identical devices did: in how many devices and
        channels the value was set (no channels: the parameter belongs to none), and the names of
        the devices and channels that keep theirs (the first of a long list)."""
        lines: list[str] = []
        if devices:
            parts = [self.DRAG_DEVICES(devices).format(count=devices)]
            if channels:
                parts.append(
                    _.plural("{count} channel", "{count} channels", channels).format(
                        count=channels
                    )
                )
            lines.append(_("Changed: {changed}").format(changed=", ".join(parts)))
            if not channels:
                lines.append(_("No matching parameter found in other channels"))
        if devices_left_out:
            lines.append(self.DEVICES_LEFT_OUT(devices_left_out))
        if channels_left_out:
            lines.append(
                self._channels_left_out(channels_left_out, channels_left_out[:10])
            )
            if (more := len(channels_left_out) - 10) > 0:
                lines.append(self.PARAMETER_REMOVED_LINKS_MORE.format(count=more))
        return "\n".join(lines)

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

    @property
    def CONFIGURE_HARDWARE(self) -> str:
        return _("Hardware")

    @property
    def CONFIGURE_PARAMETERS(self) -> str:
        return _("Parameters")

    @property
    def MEMORY_READ(self) -> str:
        return _("Read from Device Memory")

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
    def POWERTOOL_LED(self) -> str:
        return _("LED")

    @property
    def POWERTOOL_UPPER(self) -> str:
        return _("Upper / Rocker")

    @property
    def POWERTOOL_LOWER(self) -> str:
        return _("Lower")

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
    def ADD_LIMIT_REACHED(self) -> str:
        return _("The limit to add was reached.")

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
    def COPY_LOST_PLUGIN_DATA(self) -> str:
        # {name}: the technical name of the data in the project, e.g. BLOB_PARA
        return _("Plugin data {name}")

    @property
    def COPY_LOST_DALI_DEVICES(self) -> str:
        # What a copy of a DALI gateway does not get: the ballasts and sensors on its DALI line.
        return _("Found DALI devices and their assignments")

    def download_forgets(self, count: int | None) -> str:
        if count is None:
            return _(
                "The gateway did not tell all lamps and sensors it knows. This download makes "
                "it forget those the project does not know."
            )
        return _(
            "Lamps and sensors in the gateway that the project does not know: {count}. This "
            "download makes the gateway forget them. To keep them, read the DALI line in the "
            '"{tab}" tab first and take the result over into the project.'
        ).format(count=count, tab=self.EDITOR_TAB_GIRA_DALI)

    @property
    def DOWNLOAD_ANYWAY(self) -> str:
        return _("Download anyway?")

    @property
    def DALI_SAVED_DATA(self) -> str:
        # What the project keeps for one DALI channel of a gateway, when a device does not get it.
        # {channel}: the number of the channel, from 1
        return _("Saved DALI scenes, time control and names (channel {channel})")

    @property
    def BEG_SAVED_DATA(self) -> str:
        # What the project keeps for a B.E.G. DALI gateway, when a device does not get it.
        return _("Saved configuration of the B.E.G. DALI gateway")

    @property
    def COPY_LOST_LINE(self) -> str:
        # What the copy of a device does not get when the medium of the line does not suit it.
        return _("Line and individual address")

    @property
    def CURRENT_LINE(self) -> str:
        return _("Current Line")

    @property
    def COPY_LOST_CURRENT_LINE(self) -> str:
        # What the copy of a device does not get in a building part without a Current Line.
        # {setting}: the name of that setting, {tab}: the tab it is in.
        return _(
            'Line and individual address: the building part has no "{setting}",'
            ' set it in the "{tab}" tab'
        )

    @property
    def COPY_LOST_ADDRESS(self) -> str:
        # What the copy of a device does not get on a full line.
        return _("Individual address: the line has no free one")

    @property
    def COPY_LOST_DEVICE(self) -> str:
        # What is not copied: a whole device; its name follows.
        return _("Device without product data")

    def COPY_AND_MORE_DEVICES(self, count: int) -> str:
        # {names}: a few devices, separated by commas
        return _.plural(
            "{names} and {count} more device",
            "{names} and {count} more devices",
            count,
        )

    @property
    def COPY_NOT_COPIED(self) -> str:
        # {items}: what a copy of a device does not have, with the name of the device
        return _("Not copied: {items}")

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
    def GA_DEFAULT_GROUP_RANGE(self) -> str:
        return _("New group range")

    @property
    def GA_RENUMBER_FAILED(self) -> str:
        return _("Invalid address or already in use.")

    @property
    def RANGE_ALLOWED(self) -> str:
        # Why what was typed in the field named is refused: the first and the last number (or
        # group address) it takes.
        return _('Allowed for "{field}": {low} to {high}.')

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
    def GA_CENTRAL(self) -> str:
        return _("Central")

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
    def INPUT_NOT_STORED(self) -> str:
        # {parameter}: device, page and name of a parameter; {reason}: why its value was refused.
        return _("Not saved: {parameter}: {reason}")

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
    def SERIAL_NUMBER_TAKEN_OVER(self) -> str:
        return _(
            "Serial number {serial} taken over: the download starts again with it."
        )

    @property
    def SERIAL_NUMBER_TAKEN_OVER_LOADS_ALL(self) -> str:
        return _(
            "Serial number {serial} taken over: the download starts again and loads "
            "everything into the device ({scope})."
        )

    @property
    def SERIAL_NUMBER_NOT_TAKEN_OVER(self) -> str:
        return _("Serial number {serial} was not taken over, and no download starts.")

    @property
    def TAKEOVER_DEVICE_CHANGED(self) -> str:
        return _("The project was closed or the device was changed meanwhile.")

    @property
    def OTHER_APPLICATION_LOADED(self) -> str:
        return _(
            "The application program currently loaded in the device is different from "
            "the projected application program"
        )

    @property
    def DIFFERENT_PROGRAM_LOADED(self) -> str:
        return _(
            "The application program currently loaded in the device does not comply "
            "with the projected application program. You may try a full instead of a "
            "partial download."
        )

    @property
    def APPLICATION_PROGRAM_NOT_LOADED(self) -> str:
        return _(
            "The application program in the device is not completely loaded (load state: "
            "{state}), so nothing was written. Load the whole application ({scope})."
        )

    @property
    def PEI_PROGRAM_NOT_LOADED(self) -> str:
        return _(
            "The PEI program in the device is not completely loaded (load state: {state}), so "
            "nothing was written. Load the whole application ({scope})."
        )

    @property
    def LOAD_STATE_UNKNOWN(self) -> str:
        return _("Unknown, {number}")

    @property
    def GROUP_TABLES_NOT_LOADED(self) -> str:
        return _(
            "Not loaded in the device: {tables}. A partial download does not load this, so "
            "nothing was written. Load the whole application ({scope})."
        )

    @property
    def TABLE_NAME_ADDRESS(self) -> str:
        return _("address table")

    @property
    def TABLE_NAME_ASSOCIATION(self) -> str:
        return _("association table")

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
    def OTHER_MANUFACTURER(self) -> str:
        return _(
            "The application is from the manufacturer {expected}, but the device that "
            "answered is from {found}. Its application was not changed. Check that it is the "
            "right device and that no other device uses its address."
        )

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
        # {devices}: a list of addresses with names, and of the three texts below
        return _(
            "More than one device is in programming mode: {devices}. End the programming "
            "mode of the others, then start the operation again."
        )

    @property
    def ONE_NEW_DEVICE(self) -> str:
        # Part of a list. {address}: the individual address new devices share
        return _("a new device ({address})")

    @property
    def SEVERAL_NEW_DEVICES(self) -> str:
        # Part of a list. {address}: the individual address new devices share
        return _("several new devices ({address})")

    @property
    def SEVERAL_DEVICES_AT_ADDRESS(self) -> str:
        # Part of a list. {address}: their individual address, with the name and room of the
        # project's device
        return _("several devices with the address {address}")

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
            "device, then start the operation again. If it replaces the project's device, "
            "add its device certificate to the project first."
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
    def KEY_REQUIRED(self) -> str:
        return _(
            "The device only answers with KNX Secure, and no key is known for it. Load the "
            "keyring that has its key, then start the operation again."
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
    def PRODUCT_HELP_UNAVAILABLE(self) -> str:
        return _(
            "The help and pictures of {device} cannot be read from its product file. Import the product again."
        )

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
    def OPERATION_NOT_ON_A_DEVICE(self) -> str:
        # Why an entry in Operations leads to no device (this and the next two).
        return _("This is no operation on a device of the project")

    @property
    def OPERATION_OF_EARLIER_PROJECT(self) -> str:
        return _("This operation belongs to a project opened before")

    @property
    def OPERATION_DEVICE_DELETED(self) -> str:
        return _("The device was deleted from the project")

    @property
    def OPERATION_FAILED(self) -> str:
        return _("failed")

    @property
    def DEVICE_PRODUCT_DATA_MISSING(self) -> str:
        return _(
            "The product data of this device is missing - its application program is not in the catalog. Import its product to edit the device."
        )

    @property
    def BUS_CURRENT_ESTIMATED(self) -> str:
        # After a bus current that is (or includes) an estimate: "10 mA (estimated)".
        return _("(estimated)")

    @property
    def BUS_CURRENT_OF_SUPPLY(self) -> str:
        # What the devices of a line need, and what its power supplies give: "185 mA of 640 mA".
        return _("{needed} of {supplied}")

    @property
    def BUS_CURRENT_SUPPLY_UNKNOWN(self) -> str:
        return _("{needed} (current of the power supply unknown)")

    @property
    def PLUGIN_PRODUCT_IMPORTING(self) -> str:
        return _("Importing product data…")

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

    @property
    def GA_IMPORT_CHANGED_SINCE(self) -> str:
        return _(
            "The project was changed after the import, so the file is not read again."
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
    def FILTER_TABLE_PENDING(self) -> str:
        # Tooltip of the download marker on a coupler whose filter table is out of date.
        return _("The filter table needs downloading.")

    @property
    def CONFIGURE_SECURE_COMMISSIONING(self) -> str:
        return _("Secure Commissioning")

    @property
    def LINKED_OTHER_TYPE(self) -> str:
        return _(
            "{device}: group object {object} has the data type {object_type}, group address"
            " {address} keeps {type}"
        )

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
    def DALI_READ_TEMPLATES(self) -> str:
        return _("Read Time Control")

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
    def DALI_COL_GROUP(self) -> str:
        return _("Group")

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
    def DALI_PROGRAM_ASSIGNMENT(self) -> str:
        return _("Program Assignment…")

    @property
    def DALI_PROGRAM_TEMPLATES(self) -> str:
        return _("Program Time Control…")

    @property
    def DALI_PROGRAM_SAVED_SCENES(self) -> str:
        return _("Program Saved Scenes…")

    @property
    def DALI_NO_SAVED_SCENES(self) -> str:
        return _("The project has no scenes to program for this DALI channel.")

    @property
    def DALI_NO_SAVED_TIME_CONTROL(self) -> str:
        return _("The project has no saved time control for this DALI channel.")

    @property
    def DALI_SCENES(self) -> str:
        return _("Scenes")

    @property
    def DALI_SCAN_OUTDATED(self) -> str:
        return _(
            "The lamps may have new addresses now. Scan the bus before you program the groups."
        )

    @property
    def DALI_PROGRAM_SCENES(self) -> str:
        return _("Program Scenes…")

    @property
    def DALI_GROUP_SINGLE(self) -> str:
        return _("Single")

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
    def HISTORY_EV_RESET_PARAMETERS_OF(self) -> str:
        return _("Reset all parameters of {target}")

    @property
    def RESET_PARAMETERS_NONE(self) -> str:
        return _("This item has no parameters.")

    @property
    def RESET_PARAMETERS_OWN_PAGES(self) -> str:
        return _(
            "This device is set up in pages of its own, which a reset of its parameters would not cover."
        )

    @property
    def RESET_PARAMETERS_PLUGIN_DATA(self) -> str:
        return _(
            "This device has saved data of a manufacturer's tool, which a reset of its parameters would not change."
        )

    @property
    def RESET_PARAMETERS_UNCHANGED(self) -> str:
        return _("All parameters already have their default values.")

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

    def HISTORY_UPDATE_APPS(self, count: int) -> str:
        return _.plural(
            "Update application program of {count} device",
            "Update application program of {count} devices",
            count,
        )

    @property
    def UPDATE_APP_NO_NEWER_VERSION(self) -> str:
        return _("The catalog has no newer version that replaces this one")

    @property
    def UPDATE_APP_NOT_READABLE(self) -> str:
        return _("The newer version cannot be read from the catalog")

    @property
    def UPDATE_APP_ERROR(self) -> str:
        return _("The update failed: {error}")

    @property
    def HISTORY_EV_CHANGE_APP(self) -> str:
        return _("Change application program")

    @property
    def HISTORY_EV_SYNC_COM_OBJECTS(self) -> str:
        return _("Update group objects")

    @property
    def HISTORY_EV_CONFIG_APP(self) -> str:
        return _("Apply ETSApp changes")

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
    def HISTORY_EV_SET_FUNCTION_ROLE(self) -> str:
        # What the group address is for in a building function, like switching or the state.
        return _("Set use of group address {address}")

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
    def SMARTTOUCH_NOT_A_PANEL(self) -> str:
        return _("The device is not a touch panel the configuration supports.")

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
    def SMARTTOUCH_LIMIT_REACHED(self) -> str:
        return _("The limit is reached.")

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
    def SMARTTOUCH_IMPORT_PROJECT_STEP(self) -> str:
        return _("Import project file")

    @property
    def MEMORY_TABLES_NO_ADDRESS(self) -> str:
        return _("The device has no individual address.")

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
    def RCP_PRODUCT_DATA_MISSING(self) -> str:
        return _(
            "To set up or edit this panel ({order_number}), import the product data of the RCP tool by ABB/Busch-Jaeger: the file RCP_TOOL_SOW_XX_V1-3-447_2CKA000092E2005.zip from the ABB Library."
        )

    @property
    def RCP_PRODUCT_FOLDER_HINT(self) -> str:
        return _(
            "Or import the product data from the folder of the installed RCP tool, typically C:\\Program Files (x86)\\EIB-Programs\\RCP-Tool."
        )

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


S = ProjectMessages()
