"""Shared widget strings (decoupled from any single plugin)."""

from editor_gui.strings import BaseStrings
from xknxeditor.app.widgets.messages import WidgetMessages, _


class WidgetStrings(BaseStrings, WidgetMessages):
    @property
    def GROUP_OBJECTS_MODULES(self) -> str:
        return _("Modules")

    @property
    def GROUP_OBJECTS_ALL_MODULES(self) -> str:
        return _("All Modules Selected")

    @property
    def GROUP_OBJECTS_NO_MODULES(self) -> str:
        return _("No Modules Selected")

    @property
    def GROUP_OBJECTS_WITHOUT_MODULE(self) -> str:
        return _("Without module")

    def GROUP_OBJECTS_MODULE_COUNT(self, count: int) -> str:
        return _.plural("{count} Module Selected", "{count} Modules Selected", count)

    @property
    def NODE_IMAGE_PLACEHOLDER(self) -> str:
        return _("(image)")

    # Copies all texts of a window.
    @property
    def COPY_ALL(self) -> str:
        return _("Copy All")

    @property
    def SEARCH_HINT(self) -> str:
        return _("Search…")

    # A size in its unit ({size}: the number), see text_util.human_size.
    @property
    def SIZE_BYTES(self) -> str:
        return _("{size} B")

    @property
    def SIZE_KB(self) -> str:
        return _("{size} KB")

    @property
    def SIZE_MB(self) -> str:
        return _("{size} MB")

    @property
    def SIZE_GB(self) -> str:
        return _("{size} GB")

    @property
    def TOOLTIP_LOCKED(self) -> str:
        return _("{name} (locked by the product)")

    # What each flag of a group object does, below its name in a tooltip: also on a phone, so short.
    @property
    def FLAG_HELP_COMMUNICATION(self) -> str:
        return _(
            "Connects the object to the bus. Without it, the other flags have no effect."
        )

    @property
    def FLAG_HELP_READ(self) -> str:
        return _("Answers read requests from other devices with the object's value.")

    @property
    def FLAG_HELP_WRITE(self) -> str:
        return _("Takes over the value when another device sends one.")

    @property
    def FLAG_HELP_TRANSMIT(self) -> str:
        return _("Sends the value to the bus when the device changes it.")

    @property
    def FLAG_HELP_UPDATE(self) -> str:
        return _("Takes over the value from another device's answer to a read request.")

    @property
    def FLAG_HELP_READ_ON_INIT(self) -> str:
        return _("Asks for the value on the bus when the device starts.")

    @property
    def GROUP_OBJECTS_AUTO_CREATE(self) -> str:
        return _("Create Group Addresses ({count})")

    @property
    def GROUP_OBJECTS_SELECT_ALL(self) -> str:
        return _("All")

    @property
    def GROUP_OBJECTS_SELECT_NONE(self) -> str:
        return _("None")

    # The choice beside the search field above the group objects, after "All".
    @property
    def GROUP_OBJECTS_LINKED(self) -> str:
        return _("Linked")

    @property
    def GROUP_OBJECTS_WITHOUT_LINK(self) -> str:
        return _("Without link")

    # Beside it: how many of all group objects of the device the table shows.
    @property
    def GROUP_OBJECTS_SHOWN(self) -> str:
        return _("Shown: {shown}/{total}")

    def GROUP_OBJECTS_NOT_IN_HEALTH(self, count: int) -> str:
        # Below it with "Without link". {flag}: the name of the flag, "Communication". Health is
        # the panel with the checks of the project.
        return _.plural(
            "{count} of them has the flag “{flag}” off, so Health does not count it.",
            "{count} of them have the flag “{flag}” off, so Health does not count them.",
            count,
        )

    @property
    def GROUP_OBJECTS_COPY_LINKS(self) -> str:
        return _("Copy Links ({count})")

    @property
    def GROUP_OBJECTS_PASTE_LINKS(self) -> str:
        return _("Paste Links ({count})")

    @property
    def GROUP_OBJECTS_PASTE_LINKS_HINT(self) -> str:
        return _(
            "Assigns the copied links to the checked objects in order (1st to 1st, 2nd to 2nd, "
            "…), replacing each target's current links."
        )

    @property
    def GROUP_OBJECTS_PASTE_FLAGS_HINT(self) -> str:
        return _(
            "The flags are taken over too when both objects have the same flags in their "
            "products."
        )

    @property
    def GROUP_OBJECTS_PASTE_OTHER_PROJECT(self) -> str:
        return _(
            "This was copied in another project, or before this project was opened again. Copy "
            "it in this project to paste it."
        )

    @property
    def GROUP_OBJECTS_PASTE_MERGE(self) -> str:
        return _("Merge")

    @property
    def GROUP_OBJECTS_PASTE_MERGE_HINT(self) -> str:
        return _("Keep each target's existing links and only add the copied ones.")

    @property
    def PASTE_NUMBERS_DIFFER(self) -> str:
        return _(
            "The number of copied group objects differs from that of the targets. Copied: "
            "{copied}, targets: {targets}, pasted: {pasted}."
        )

    @property
    def PASTE_PROJECT_IN_USE(self) -> str:
        return _(
            "Nothing was pasted, as the project is in use by another task. Try again in a "
            "moment."
        )

    # What pasting links tells, each followed by a list.
    def PASTE_SIZES_DIFFER(self, count: int) -> str:
        return _.plural(
            "{count} group object was left out, as the copied one has another size:",
            "{count} group objects were left out, as the copied ones have another size:",
            count,
        )

    def PASTE_ADDRESSES_GONE(self, count: int) -> str:
        return _.plural(
            "{count} copied group address was deleted and is not linked:",
            "{count} copied group addresses were deleted and are not linked:",
            count,
        )

    def PASTE_SENDS_ELSEWHERE(self, count: int) -> str:
        return _.plural(
            "{count} group object was to send on a deleted group address and sends on another "
            "one now:",
            "{count} group objects were to send on a deleted group address and send on another "
            "one now:",
            count,
        )

    def PASTE_LINKS_KEPT(self, count: int) -> str:
        return _.plural(
            "None of the copied group addresses is left for {count} group object, which keeps "
            "its links:",
            "None of the copied group addresses is left for {count} group objects, which keep "
            "their links:",
            count,
        )

    @property
    def GROUP_OBJECTS_CHECK_SEVERAL(self) -> str:
        return _(
            "Check several group objects to change their flags or priority together."
        )

    def GROUP_OBJECTS_CHANGE_TOGETHER(self, count: int) -> str:
        # Shown before the user clicks a flag or chooses a priority in one of the checked rows.
        return _.plural(
            "A flag or priority changed in a checked row changes for {count} checked object.",
            "A flag or priority changed in a checked row changes for all {count} checked objects.",
            count,
        )

    @property
    def GROUP_OBJECTS_REMOVE_LINKS(self) -> str:
        return _("Remove Links ({count})…")

    @property
    def GROUP_OBJECTS_REMOVE_LINKS_TITLE(self) -> str:
        return _("Remove Links")

    @property
    def GROUP_OBJECTS_REMOVE_LINKS_CONFIRM(self) -> str:
        return _(
            "Remove all links of the checked group objects with group addresses? This can be "
            "undone."
        )

    @property
    def GROUP_OBJECTS_REMOVE_LINKS_COUNT(self) -> str:
        return _("Links: {count}")

    @property
    def GROUP_OBJECTS_REMOVE_LINKS_OBJECTS(self) -> str:
        return _("Group objects: {count}")

    @property
    def GROUP_OBJECTS_CTX_COPY(self) -> str:
        return _("Copy Links")

    @property
    def GROUP_OBJECTS_DPT_DEFAULT(self) -> str:
        return _("Default (Inherit)")

    @property
    def GROUP_OBJECTS_CTX_EDIT_DESCRIPTION(self) -> str:
        return _("Edit Description…")

    @property
    def GROUP_OBJECTS_EDIT_DESCRIPTION(self) -> str:
        return _("Edit Description")

    @property
    def OK(self) -> str:
        return _("OK")

    @property
    def CANCEL(self) -> str:
        return _("Cancel")

    @property
    def GROUP_OBJECTS_CTX_PASTE(self) -> str:
        return _("Paste Links")

    @property
    def GROUP_OBJECTS_CTX_COPY_TEXT(self) -> str:
        return _("Copy Addresses as Text")

    @property
    def GROUP_OBJECTS_CTX_CONTROLLED_BY(self) -> str:
        return _("Controlled by Parameters")

    @property
    def GROUP_OBJECTS_NOT_CONTROLLED(self) -> str:
        return _("No visible parameter controls this group object")

    @property
    def GROUP_OBJECTS_BATCH_TITLE(self) -> str:
        return _("Create Group Addresses")

    @property
    def GROUP_OBJECTS_BATCH_HINT(self) -> str:
        return _("{n}  Sequential index ({n:02} zero-pads)")

    @property
    def GROUP_OBJECTS_BATCH_NAME(self) -> str:
        return _("Name Template")

    @property
    def GROUP_OBJECTS_BATCH_START(self) -> str:
        return _("Start Address")

    @property
    def GROUP_OBJECTS_BATCH_START_HINT(self) -> str:
        return _("automatic")

    @property
    def GROUP_OBJECTS_BATCH_CANCEL(self) -> str:
        return _("Cancel")

    @property
    def GA_SENDING(self) -> str:
        return _("Sending Group Address")

    @property
    def GROUP_OBJECTS_HIDDEN_BY_PARAMETERS(self) -> str:
        return _("The parameters of the device hide this group object at the moment.")

    @property
    def GA_RECEIVING(self) -> str:
        return _("Receiving Group Address")

    # The direction of a group object by its flags, the tooltip of the arrow before its name: also
    # on a phone, so short.
    @property
    def GROUP_OBJECT_INPUT(self) -> str:
        return _("Input (receives)")

    @property
    def GROUP_OBJECT_OUTPUT(self) -> str:
        return _("Output (sends)")

    @property
    def GROUP_OBJECT_INPUT_OUTPUT(self) -> str:
        return _("Input and output (sends and receives)")

    @property
    def GROUP_OBJECT_NO_DIRECTION(self) -> str:
        return _("Neither sends nor receives")

    @property
    def GROUP_OBJECTS_VALUE_SENT(self) -> str:
        return _("sent")

    @property
    def GROUP_OBJECTS_VALUE_RECEIVED(self) -> str:
        return _("received")

    @property
    def GROUP_OBJECTS_VALUE_SENT_RECEIVED(self) -> str:
        return _("sent & received")

    @property
    def GROUP_OBJECTS_VALUE_OLDER(self) -> str:
        return _("older")

    @property
    def GA_LINK_TITLE(self) -> str:
        return _("Link Group Address")

    # A checkbox: list only the group addresses whose datapoint type has the size of the object.
    @property
    def GA_LINK_FITTING_ONLY(self) -> str:
        return _("Only fitting group addresses")

    # A checkbox: the window stays open after a link, for more of them with the same object.
    @property
    def GA_LINK_KEEP_OPEN(self) -> str:
        return _("Keep open after linking")

    # What was linked since the window opened, the newest first.
    @property
    def GA_LINK_JUST_LINKED(self) -> str:
        return _("Linked just now: {addresses}")

    @property
    def GA_LINK_NONE_FOUND(self) -> str:
        return _("No group address matches the search.")

    # As above, while only the fitting ones are listed.
    @property
    def GA_LINK_NONE_FITTING(self) -> str:
        return _("No fitting group address matches the search.")

    # A button below "No group address matches the search.": the text searched becomes the name.
    @property
    def GA_LINK_CREATE_SEARCHED(self) -> str:
        return _("Create & Link with This Name")

    @property
    def GA_LINK_CLOSE(self) -> str:
        return _("Close")

    # Why a group address does not fit; both are sizes as product data spells them ("1 Bit").
    @property
    def GA_LINK_OTHER_SIZE(self) -> str:
        return _("{size}, the object has {object_size}")

    @property
    def GA_CREATE_NEW(self) -> str:
        return _("New Group Address")

    @property
    def GA_CREATE_ADDR_HINT(self) -> str:
        return _("Address")

    # Shown when the address typed for a new group address (main/middle/sub) is refused.
    @property
    def GA_CREATE_MAIN_INVALID(self) -> str:
        return _("The main group is a number from 0 to 31.")

    @property
    def GA_CREATE_MIDDLE_INVALID(self) -> str:
        return _("The middle group is a number from 0 to 7.")

    @property
    def GA_CREATE_SUB_INVALID(self) -> str:
        return _("The subgroup is a number from 0 to 255.")

    @property
    def GA_CREATE_NAME_HINT(self) -> str:
        return _("Name")

    @property
    def GA_CREATE_BUTTON(self) -> str:
        return _("Create & Link")

    @property
    def GA_NAME_TEMPLATE_SECTION(self) -> str:
        return _("Name template")

    @property
    def GA_NAME_TEMPLATE_PLACEHOLDERS(self) -> str:
        return _("Placeholders")

    @property
    def GA_NAME_TEMPLATE_HINT(self) -> str:
        return _(
            "{building}  Building\n"
            "{floor}  Floor\n"
            "{room}  Room\n"
            "{device}  Device name or description\n"
            "{devicename}  Device name\n"
            "{devicedescription}  Device description\n"
            "{product}  Product\n"
            "{manufacturer}  Manufacturer\n"
            "{order}  Order number\n"
            "{address}  Individual address\n"
            "{object}  Object name\n"
            "{ganame}  Object name\n"
            "{function}  Function\n"
            "{number}  Object number\n"
            "{dpt}  Datapoint type"
        )

    @property
    def PARAM_CHANGED_TOOLTIP(self) -> str:
        return _("Changed from default ({default}) — right-click to reset")

    @property
    def PARAM_RESET_DEFAULT(self) -> str:
        return _("Reset to Default")

    @property
    def PARAM_DIFFERS(self) -> str:
        return _("<differs>")

    @property
    def COLOR_STANDARD(self) -> str:
        return _("Standard")

    @property
    def COLOR_ADVANCED(self) -> str:
        return _("Advanced")

    @property
    def COLOR_THEME_COLORS(self) -> str:
        return _("Theme Colors")

    @property
    def COLOR_STANDARD_COLORS(self) -> str:
        return _("Standard Colors")

    @property
    def CALENDAR_WEEKDAYS(self) -> str:
        """Abbreviated weekday names, Monday first, separated by spaces."""
        return _("Mo Tu We Th Fr Sa Su")

    # The line in the page tree with the parameters a search finds only by an option that is not
    # chosen, and what each of them is found by.
    @property
    def PAGES_BY_OPTION(self) -> str:
        return _("Found by an Option ({count})")

    @property
    def PARAM_FOUND_BY_OPTION(self) -> str:
        return _("Option: {option}")

    @property
    def PAGE_GENERAL(self) -> str:
        """Page for parameters that belong to no channel or parameter page."""
        return _("General")

    @property
    def DPT_VALUE_NOT_A_NUMBER(self) -> str:
        return _("Enter a number.")

    @property
    def DPT_VALUE_WHOLE_NUMBER(self) -> str:
        return _("Enter a whole number.")

    @property
    def DPT_VALUE_RANGE(self) -> str:
        return _("Enter a value from {minimum} to {maximum}.")

    def DPT_VALUE_TOO_LONG(self, count: int) -> str:
        return _.plural(
            "Enter at most {count} character.",
            "Enter at most {count} characters.",
            count,
        )

    @property
    def DPT_VALUE_REQUIRED(self) -> str:
        return _("Enter a value.")

    @property
    def DPT_VALUE_INVALID(self) -> str:
        return _("This value cannot be sent with this data type.")

    @property
    def DPT_VALUE_UNSUPPORTED(self) -> str:
        return _("No value can be entered for this data type.")

    @property
    def DPT_CHOOSE_TYPE(self) -> str:
        return _("Choose a data type to write a value.")

    @property
    def DPT_TYPES_MISSING(self) -> str:
        return _("No data types to choose from: the KNX master data is not loaded.")

    @property
    def DPT_TYPE_FILTER_HINT(self) -> str:
        return _("Filter data types…")

    @property
    def DPT_VALUE_EDIT(self) -> str:
        return _("Edit…")

    def DPT_VALUE_TOO_LONG_BYTES(self, count: int) -> str:
        return _.plural(
            "The text may take at most {count} byte.",
            "The text may take at most {count} bytes.",
            count,
        )

    @property
    def DPT_VALUE_NUMBERED(self) -> str:
        return _("Value {number}")

    @property
    def DPT_VALUE_EDIT_TITLE(self) -> str:
        return _("Edit Value")

    @property
    def TABLE_SIZE_COLUMN(self) -> str:
        return _("Size Column to Fit")

    @property
    def TABLE_SIZE_ALL(self) -> str:
        return _("Size All Columns to Fit")

    @property
    def TABLE_RESET_ORDER(self) -> str:
        return _("Reset Column Order")

    @property
    def TABLE_RESET_VISIBILITY(self) -> str:
        return _("Reset Column Visibility")

    @property
    def TABLE_RESET_ALL(self) -> str:
        return _("Reset All Columns")

    @property
    def GROUP_OBJECTS_COL_NAME(self) -> str:
        return _("Name")

    @property
    def GROUP_OBJECTS_COL_DPT(self) -> str:
        return _("DPT")

    @property
    def GROUP_OBJECTS_COL_LENGTH(self) -> str:
        return _("Length")

    @property
    def GROUP_OBJECTS_COL_PRIO(self) -> str:
        return _("Prio")

    @property
    def GROUP_OBJECTS_COL_GROUP_ADDRESSES(self) -> str:
        return _("Group Addresses")

    @property
    def HEX_EMPTY(self) -> str:
        return _("(empty)")

    @property
    def HEX_OPTIONS(self) -> str:
        return _("Options")

    @property
    def HEX_COLUMNS(self) -> str:
        return _("Columns")

    @property
    def HEX_GREY_ZEROS(self) -> str:
        return _("Grey out zeros")

    @property
    def HEX_UPPERCASE(self) -> str:
        return _("Uppercase hex")

    @property
    def HEX_SHOW_ASCII(self) -> str:
        return _("Show ASCII")

    @property
    def HEX_COPY(self) -> str:
        return _("Copy")

    @property
    def COPY(self) -> str:
        return _("Copy")

    @property
    def TOAST_SHOW_IN_LOG(self) -> str:
        return _("Show in Log")

    @property
    def HEX_COPY_BYTES(self) -> str:
        return _("Copy {count} B")

    @property
    def HEX_GO_TO(self) -> str:
        return _("Go To:")

    def HEX_DIFFS(self, count: int) -> str:
        return _.plural(
            "{count} difference",
            "{count} differences",
            count,
        )

    @property
    def HEX_NO_DIFFS(self) -> str:
        return _("No differences")

    @property
    def HEX_PARAMETER(self) -> str:
        return _("Parameter:")

    @property
    def HEX_PARAMETER_SEARCH(self) -> str:
        return _("Search…")

    @property
    def HEX_OFFSET(self) -> str:
        return _("Offset:")

    @property
    def HEX_BINARY(self) -> str:
        return _("Binary:")

    @property
    def HEX_VALUE(self) -> str:
        return _("Value:")

    @property
    def HEX_REFERENCE_BYTE(self) -> str:
        return _("Reference Byte:")

    @property
    def HEX_NOT_IN_REFERENCE(self) -> str:
        return _("Not in the reference")

    @property
    def HEX_NOT_DETERMINED(self) -> str:
        # Beside a byte of a memory image, in place of its value: the image gives none for it.
        return _("Not determined")

    @property
    def RICH_TEXT_BOLD(self) -> str:
        return _("Bold")

    @property
    def RICH_TEXT_ITALIC(self) -> str:
        return _("Italic")

    @property
    def RICH_TEXT_UNDERLINE(self) -> str:
        return _("Underline")

    @property
    def RICH_TEXT_CUT(self) -> str:
        return _("Cut")

    @property
    def RICH_TEXT_COPY(self) -> str:
        return _("Copy")

    @property
    def RICH_TEXT_PASTE(self) -> str:
        return _("Paste")

    # After an MDT push button's function name text: how many characters it has against how
    # many its display field shows, e.g. "Characters 8/7".
    def DISPLAY_TEXT_CHARACTERS(self, count: int, limit: int) -> str:
        return _("Characters {count}/{limit}").format(count=count, limit=limit)

    # Tooltip of a function name's display width: the widths are estimates.
    @property
    def DISPLAY_TEXT_ESTIMATE(self) -> str:
        return _(
            "Estimated width of the text on the device's display against the width of its "
            "field. The character widths were measured on one device; other firmware versions "
            "or font settings may differ."
        )

    # Tooltip of a Push Button Smart 55 function name: the unit of its widths.
    @property
    def DISPLAY_TEXT_DIGIT_UNIT(self) -> str:
        return _("Widths in tenths of a digit.")

    @property
    def DISPLAY_TEXT_TIGHT(self) -> str:
        return _("Close to the edge of its field: the display may cut the text off.")

    @property
    def DISPLAY_TEXT_TOO_WIDE(self) -> str:
        return _("Wider than its field: the display cuts the text off on both sides.")

    @property
    def DISPLAY_TEXT_TOO_MANY_CHARACTERS(self) -> str:
        return _(
            "More characters than the display shows in this field: it cuts the rest off."
        )

    # A name field with a text that was too long before (from an import), while it is edited.
    @property
    def TEXT_TOO_LONG(self) -> str:
        return _("Too long: {length}/{limit}. Shorten the text to store it.")

    # The same field was left while its text was still too long.
    @property
    def TEXT_NOT_STORED(self) -> str:
        return _("Not changed, the text was still too long: {length}/{limit}.")

    # An unexpected error; {task}: what the app was doing, e.g. "Pasting".
    @property
    def TASK_FAILED(self) -> str:
        return _("“{task}” failed: {error}")


S = WidgetStrings()
