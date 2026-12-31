"""Monitor window texts in the same gettext domain as the service messages."""

from xknxeditor.app.plugins.monitor.messages import _


class MonitorStrings:
    @property
    def PANEL_MONITOR(self) -> str:
        return _("Monitor")

    @property
    def MONITOR_NO_GAS(self) -> str:
        return _("No group addresses (open or import a project)")

    @property
    def MONITOR_DISCONNECTED(self) -> str:
        return _("Not Connected")

    @property
    def MONITOR_VALUE_HINT(self) -> str:
        return _("value (e.g. on/21.5/50)")

    @property
    def MONITOR_VALUE_LABEL(self) -> str:
        return _("Value:")

    @property
    def MONITOR_FILTER_HINT(self) -> str:
        return _("Filter by address or name…")

    @property
    def FILTER_ONLY_GROUP_ADDRESS(self) -> str:
        return _("Only Group Address {address}")

    @property
    def FILTER_ONLY_DEVICE(self) -> str:
        return _("Only Device {address}")

    @property
    def FILTER_HIDE_GROUP_ADDRESS(self) -> str:
        return _("Hide Group Address {address}")

    @property
    def FILTER_HIDE_DEVICE(self) -> str:
        return _("Hide Device {address}")

    @property
    def SHOW_GROUP_ADDRESS(self) -> str:
        return _("Show Group Address {address}")

    @property
    def SHOW_DEVICE(self) -> str:
        return _("Show Device {address}")

    @property
    def SHOW_NO_GROUP_ADDRESS(self) -> str:
        return _("This group address is not in the project")

    @property
    def SHOW_NO_DEVICE(self) -> str:
        return _("No device in the project has this address")

    @property
    def SHOW_SEVERAL_DEVICES(self) -> str:
        return _("Several devices in the project have this address")

    @property
    def SHOW_BUSY(self) -> str:
        return _("The project is in use by another task. Try again in a moment.")

    @property
    def FILTER_ONLY(self) -> str:
        return _("Only: {address}")

    @property
    def FILTER_HIDDEN(self) -> str:
        return _("Hidden: {address}")

    @property
    def FILTER_REMOVE_HINT(self) -> str:
        return _("Click to remove this filter")

    @property
    def FILTER_REMOVE_ALL(self) -> str:
        return _("Remove Address Filters")

    @property
    def MONITOR_WRITE(self) -> str:
        return _("Write")

    @property
    def MONITOR_READ(self) -> str:
        return _("Read")

    @property
    def MONITOR_TAB_GROUP_OBJECTS(self) -> str:
        return _("Group Objects")

    @property
    def MONITOR_TAB_STATISTICS(self) -> str:
        return _("Statistics")

    @property
    def MONITOR_TAB_BUS(self) -> str:
        return _("Bus Monitor")

    @property
    def MONITOR_TAB_GROUP(self) -> str:
        return _("Group Monitor")

    @property
    def MONITOR_TAB_ACTIVITY(self) -> str:
        return _("Bus Activity")

    @property
    def MONITOR_CLEAR(self) -> str:
        return _("Clear")

    @property
    def MONITOR_SHOW_EXTENDED(self) -> str:
        return _("Show Extended Information")

    @property
    def MONITOR_HIDE_EXTENDED(self) -> str:
        return _("Hide Extended Information")

    def MONITOR_TELEGRAM_COUNT(self, count: int) -> str:
        # "telg." is short for "telegram" (singular) and "telegrams" (plural).
        return _.plural("{count} telg.", "{count} telg.", count)

    @property
    def MONITOR_BUS_LOAD(self) -> str:
        return _("{rate} t/s")

    # --- command bar ---------------------------------------------------------

    @property
    def MONITOR_ADDRESS_LABEL(self) -> str:
        return _("Group Address:")

    @property
    def MONITOR_ADDRESS_HINT(self) -> str:
        return _("e.g. 1/2/3")

    @property
    def MONITOR_HISTORY_KEYS(self) -> str:
        return _("Up and Down keys: bring back what was sent before")

    @property
    def MONITOR_TYPE_LABEL(self) -> str:
        return _("Data Type:")

    @property
    def MONITOR_UNKNOWN_ADDRESS(self) -> str:
        return _("Enter a group address to send to it.")

    @property
    def MONITOR_INVALID_ADDRESS(self) -> str:
        return _("Not a valid group address")

    # --- toolbar -------------------------------------------------------------

    @property
    def TOOL_START(self) -> str:
        return _("Start")

    @property
    def TOOL_STOP(self) -> str:
        return _("Stop")

    @property
    def TOOL_IMPORT(self) -> str:
        return _("Import")

    @property
    def TOOL_EXPORT(self) -> str:
        return _("Export")

    @property
    def TOOL_PRINT(self) -> str:
        return _("Print")

    @property
    def TOOL_REPLAY(self) -> str:
        return _("Replay Telegrams")

    @property
    def TOOL_STOP_REPLAY(self) -> str:
        return _("Stop Replay")

    @property
    def TOOL_START_GROUP_HINT(self) -> str:
        return _("Start recording the group telegrams")

    @property
    def TOOL_START_ACTIVITY_HINT(self) -> str:
        return _(
            "Start recording the connection's communication other than group telegrams, "
            "including every frame this app sends"
        )

    @property
    def TOOL_START_BUS_HINT(self) -> str:
        return _("Connect the interface in bus monitor mode and record every frame")

    @property
    def TOOL_STOP_HINT(self) -> str:
        return _("Stop recording")

    @property
    def TOOL_STOP_BUS_HINT(self) -> str:
        return _("Close the bus monitor connection and restore the normal connection")

    @property
    def TOOL_CLEAR_HINT(self) -> str:
        return _("Remove all telegrams")

    @property
    def TOOL_IMPORT_HINT(self) -> str:
        return _("Load a recording")

    @property
    def TOOL_EXPORT_HINT(self) -> str:
        return _("Save the telegrams to a file")

    @property
    def TOOL_PRINT_HINT(self) -> str:
        return _("Print the telegrams as a PDF document")

    @property
    def TOOL_REPLAY_HINT(self) -> str:
        return _(
            "Send the selected group telegrams (all if none is selected) again with their "
            "original timing"
        )

    @property
    def TOOL_STOP_REPLAY_HINT(self) -> str:
        return _("Cancel the replay")

    @property
    def TOOL_COPY(self) -> str:
        return _("Copy")

    @property
    def TOOL_COPY_HINT(self) -> str:
        return _(
            "Copy the selected telegrams (all shown if none is selected) to the clipboard "
            "({shortcut}). Double-click a telegram to select its source device."
        )

    @property
    def STATUS_RECORDING(self) -> str:
        return _("Rec.")

    @property
    def STATUS_STOPPED(self) -> str:
        return _("Stopped")

    @property
    def STATUS_REPLAYING(self) -> str:
        return _("Replaying {done}/{total}")

    @property
    def STATUS_BUSMON_STARTING(self) -> str:
        return _("Connecting in bus monitor mode…")

    @property
    def STATUS_BUSMON_STOPPING(self) -> str:
        return _("Closing the bus monitor connection…")

    @property
    def STATUS_BUSMON_RUNNING(self) -> str:
        return _(
            "Bus monitor mode: the normal connection is closed. Nothing can be sent or "
            "downloaded until the bus monitor is stopped."
        )

    # --- bus monitor ---------------------------------------------------------

    @property
    def BUSMON_CONFIRM_TITLE(self) -> str:
        return _("Start Bus Monitor")

    @property
    def BUSMON_CONFIRM_TEXT(self) -> str:
        return _(
            "The bus monitor connects the interface in bus monitor mode. The normal connection "
            "is closed while the bus monitor runs: nothing can be sent or downloaded in that "
            "time. Stopping the bus monitor restores the normal connection.\n\nStart the bus "
            "monitor?"
        )

    @property
    def BUSMON_OPERATION(self) -> str:
        return _(
            "The bus monitor closes the normal connection, so it can't start while an operation "
            "uses it: {operation}"
        )

    @property
    def BUSMON_UNSUPPORTED_CONNECTION(self) -> str:
        return _(
            "The bus monitor is not supported for this connection type. It needs a tunnelling "
            "connection."
        )

    @property
    def BUSMON_NOT_SECURED(self) -> str:
        return _(
            "The bus monitor does not support KNX IP Secure, which this interface was last connected "
            "with."
        )

    @property
    def BUSMON_NO_ADDRESS(self) -> str:
        return _("No gateway address is set.")

    @property
    def BUSMON_UNSUPPORTED(self) -> str:
        return _("The interface does not support bus monitor mode.")

    @property
    def BUSMON_BUSY(self) -> str:
        return _(
            "The interface rejected bus monitor mode: another client holds a connection to it."
        )

    @property
    def BUSMON_FAILED(self) -> str:
        return _("The bus monitor connection could not be established.")

    @property
    def BUSMON_RESTORED(self) -> str:
        return _("The normal connection is restored.")

    # --- questions -----------------------------------------------------------

    @property
    def QUESTION_TITLE(self) -> str:
        return _("Unsaved Telegrams")

    @property
    def QUESTION_CLEAR_UNSAVED(self) -> str:
        return _("The telegrams have not been exported. Clear them anyway?")

    @property
    def QUESTION_CLEAR_SAVED(self) -> str:
        return _(
            "The telegrams saved for this project are removed too. Clear them anyway?"
        )

    @property
    def QUESTION_IMPORT_SAVED(self) -> str:
        return _(
            "Loading a recording replaces the telegrams, also those saved for this project, and "
            "stops the recording. Continue?"
        )

    @property
    def QUESTION_IMPORT_UNSAVED(self) -> str:
        return _(
            "The telegrams have not been exported. Loading a recording replaces them and stops "
            "the recording. Continue?"
        )

    @property
    def QUESTION_IMPORT(self) -> str:
        return _(
            "Loading a recording replaces the telegrams and stops the recording. Continue?"
        )

    @property
    def BTN_YES(self) -> str:
        return _("Yes")

    @property
    def BTN_NO(self) -> str:
        return _("No")

    @property
    def BTN_OK(self) -> str:
        return _("OK")

    @property
    def BTN_CANCEL(self) -> str:
        return _("Cancel")

    # --- persisting the group monitor ----------------------------------------

    @property
    def SETTING_PERSIST(self) -> str:
        return _("Persist Group Monitor Telegrams")

    @property
    def SETTING_MAX_TELEGRAMS(self) -> str:
        return _("Maximum Group Monitor Telegrams")

    @property
    def SETTING_MAX_TELEGRAMS_HINT(self) -> str:
        return _(
            "How many telegrams the Group Monitor keeps before dropping the oldest. "
            "0 = unlimited."
        )

    @property
    def SETTING_MAX_BUS_TELEGRAMS(self) -> str:
        return _("Maximum Bus Monitor Telegrams")

    @property
    def SETTING_MAX_BUS_TELEGRAMS_HINT(self) -> str:
        return _(
            "How many telegrams the Bus Monitor keeps before dropping the oldest. "
            "0 = unlimited."
        )

    @property
    def SETTING_MAX_ACTIVITY_TELEGRAMS(self) -> str:
        return _("Maximum Bus Activity Telegrams")

    @property
    def SETTING_MAX_ACTIVITY_TELEGRAMS_HINT(self) -> str:
        return _(
            "How many telegrams Bus Activity keeps before dropping the oldest. "
            "0 = unlimited."
        )

    @property
    def SETTING_OPEN_FOLDER(self) -> str:
        return _("Open Monitor Folder")

    @property
    def SETTING_PERSIST_HINT(self) -> str:
        return _(
            "Save the group monitor's telegrams per project and reload them on the next start."
        )

    @property
    def SETTING_MAX_FILE_MB(self) -> str:
        return _("Maximum Telegram File (MB)")

    @property
    def SETTING_MAX_FILE_MB_HINT(self) -> str:
        return _(
            "The oldest telegrams are dropped to keep the saved file under this size. 0 = no limit."
        )

    # --- statistics ----------------------------------------------------------

    @property
    def STATS_EMPTY(self) -> str:
        return _("No telegrams recorded yet.")

    def STATS_TOTAL(self, count: int) -> str:
        return _.plural("{count} telegram", "{count} telegrams", count)

    @property
    def STATS_RATE(self) -> str:
        return _("{rate}/min")

    @property
    def STATS_PEAK(self) -> str:
        return _("max {peak}/min at {when}")

    @property
    def STATS_SPAN(self) -> str:
        return _("over {span}")

    @property
    def STATS_SPAN_HMS(self) -> str:
        return _("{hours}h {minutes}m")

    @property
    def STATS_SPAN_MS(self) -> str:
        return _("{minutes}m {seconds}s")

    @property
    def STATS_SPAN_S(self) -> str:
        return _("{seconds}s")

    @property
    def STATS_SOURCES(self) -> str:
        return _("Top Sources")

    @property
    def STATS_DESTINATIONS(self) -> str:
        return _("Top Destinations")

    @property
    def STATS_ADDRESS(self) -> str:
        return _("Address")

    @property
    def STATS_NAME(self) -> str:
        return _("Name")

    @property
    def STATS_DESCRIPTION(self) -> str:
        return _("Description")

    @property
    def STATS_COUNT(self) -> str:
        return _("Telegrams")

    @property
    def SCOPE_EXPORT_TITLE(self) -> str:
        return _("Export Telegrams")

    @property
    def SCOPE_PRINT_TITLE(self) -> str:
        return _("Print Telegrams")

    @property
    def SCOPE_LABEL(self) -> str:
        return _("Which telegrams?")

    @property
    def SCOPE_ALL(self) -> str:
        return _("All telegrams ({count})")

    @property
    def SCOPE_SELECTED(self) -> str:
        return _("Selected telegrams ({count})")

    @property
    def SCOPE_FILTERED(self) -> str:
        return _("Filtered telegrams ({count})")

    @property
    def FILE_FILTER(self) -> str:
        return _("Telegram recordings")

    @property
    def FILE_ALL(self) -> str:
        return _("All files")

    def EXPORTED(self, count: int) -> str:
        return _.plural(
            "{count} telegram exported to {path}",
            "{count} telegrams exported to {path}",
            count,
        )

    @property
    def EXPORTED_WITHOUT_KEYS(self) -> str:
        return _("Keys in the telegrams were replaced by zeros")

    @property
    def EXPORT_FAILED(self) -> str:
        return _("Export failed: {error}")

    def IMPORTED(self, count: int) -> str:
        return _.plural(
            "{count} entry loaded from {path}",
            "{count} entries loaded from {path}",
            count,
        )

    @property
    def IMPORT_FAILED(self) -> str:
        return _("Loading failed: {error}")

    def IMPORT_LEFT_OUT(self, count: int) -> str:
        return _.plural(
            "{count} older entry was left out because of the limit: raise it in Settings > "
            "Monitor and load the file again to see it",
            "{count} older entries were left out because of the limit: raise it in Settings > "
            "Monitor and load the file again to see them",
            count,
        )

    def ENTRIES_MISSING(self, count: int) -> str:
        return _.plural(
            "{count} older entry is missing because of the limit (Settings > Monitor). "
            "Complete from {time}.",
            "{count} older entries are missing because of the limit (Settings > Monitor). "
            "Complete from {time}.",
            count,
        )

    def IMPORT_SKIPPED(self, count: int) -> str:
        return _.plural(
            "{count} telegram in another frame format was skipped",
            "{count} telegrams in another frame format were skipped",
            count,
        )

    @property
    def PRINT_FAILED(self) -> str:
        return _("Printing failed: {error}")

    @property
    def PRINT_CHARACTERS_MISSING(self) -> str:
        return _(
            "Some characters are shown as a box in the PDF, as the editor has no font for them"
        )

    @property
    def PRINT_PAGE(self) -> str:
        return _("Page {page}")

    def REPLAY_SECURE_SKIPPED(self, count: int) -> str:
        return _.plural(
            "{count} Data Secure telegram is not replayed",
            "{count} Data Secure telegrams are not replayed",
            count,
        )

    @property
    def MONITOR_PROTECTED(self) -> str:
        return _(
            "Protected group address: nothing is sent to it (Settings > Connection)"
        )

    @property
    def REPLAY_NOTHING(self) -> str:
        return _("There are no group telegrams to replay")

    def REPLAY_FINISHED(self, count: int) -> str:
        return _.plural(
            "Replay finished: {count} telegram sent",
            "Replay finished: {count} telegrams sent",
            count,
        )

    def REPLAY_CANCELLED(self, count: int) -> str:
        return _.plural(
            "Replay cancelled: {count} telegram sent",
            "Replay cancelled: {count} telegrams sent",
            count,
        )

    @property
    def ACTIVITY_COL_ADDRESS(self) -> str:
        return _("Address")

    @property
    def ACTIVITY_COL_NAME(self) -> str:
        return _("Name")

    @property
    def ACTIVITY_COL_DPT(self) -> str:
        return _("DPT")

    @property
    def ACTIVITY_COL_VALUE(self) -> str:
        return _("Value")

    @property
    def OBJECTS_COL_KIND(self) -> str:
        return _("Telegram Type")

    @property
    def OBJECTS_RESPONSE(self) -> str:
        # The kind of a telegram: the answer to a read, beside "Write".
        return _("Response")

    @property
    def ACTIVITY_COL_TIME(self) -> str:
        return _("Time")


S = MonitorStrings()
