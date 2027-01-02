"""Monitor texts used outside the windows."""

from pathlib import Path

from xknxeditor.app.i18n import create_translator
from xknxeditor.app.plugins.monitor.raw_reason import RawReason

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("monitor", _locale_dir)


class MonitorMessages:
    @property
    def SAVED_UNREADABLE(self) -> str:
        return _(
            "The saved telegrams of the Group Monitor could not be read. Their file was kept as "
            "{path}."
        )

    @property
    def REPLAY_NOW_SECURED(self) -> str:
        return _(
            "Telegrams to group addresses that are secured now are left out of the replay"
        )

    # --- rows ----------------------------------------------------------------

    @property
    def ROW_FROM_BUS(self) -> str:
        return _("from bus")

    @property
    def ROW_TO_BUS(self) -> str:
        return _("to bus")

    @property
    def ROW_START(self) -> str:
        return _("Start")

    @property
    def ROW_STOP(self) -> str:
        return _("Stop")

    @property
    def ROW_CONNECTION(self) -> str:
        return _("Connection event")

    @property
    def ROW_INVALID_FRAME(self) -> str:
        return _("Invalid frame")

    @property
    def ROW_COMMENT(self) -> str:
        return _("Comment")

    @property
    def INFO_STARTED(self) -> str:
        return _(
            "Recording was started, Host={host}, Connection={connection}, Mode={mode}"
        )

    @property
    def INFO_STOPPED(self) -> str:
        return _("Recording was stopped")

    @property
    def INFO_ESTABLISHED(self) -> str:
        return _("Connection was established")

    @property
    def INFO_LOST(self) -> str:
        return _("Connection was lost")

    @property
    def INFO_KEY_REMOVED(self) -> str:
        return _("Key removed: {data}")

    @property
    def PRIO_SYSTEM(self) -> str:
        return _("System")

    @property
    def PRIO_NORMAL(self) -> str:
        return _("Normal")

    @property
    def PRIO_URGENT(self) -> str:
        return _("Urgent")

    @property
    def PRIO_LOW(self) -> str:
        return _("Low")

    @property
    def YES(self) -> str:
        return _("Yes")

    @property
    def NO(self) -> str:
        return _("No")

    # --- values of several fields --------------------------------------------

    @property
    def VALUE_NOT_VALID(self) -> str:
        """A field, or a whole value, the sender marked as not valid."""
        return _("Not valid")

    @property
    def VALUE_FAULT(self) -> str:
        """After a date and time whose sender reports a fault of its clock."""
        return _("Fault")

    @property
    def VALUE_FORCED(self) -> str:
        """A value with priority (2.001), e.g. "Forced: On"."""
        return _("Forced: {value}")

    @property
    def VALUE_NOT_FORCED(self) -> str:
        return _("Not forced")

    @property
    def VALUE_STOP(self) -> str:
        """The end of a dimming or a blind movement."""
        return _("Stop")

    def direction(self, control: str) -> str:
        """Which way a dimming or blind step (3.007, 3.008) goes, by its name in xknx."""
        return {
            "increase": _("Increase"),
            "decrease": _("Decrease"),
            "up": _("Up"),
            "down": _("Down"),
        }[control]

    @property
    def VALUE_SCENE(self) -> str:
        return _("Scene {number}")

    @property
    def VALUE_LEARN_SCENE(self) -> str:
        """The command to store the present state as this scene."""
        return _("Learn scene {number}")

    def weekday(self, day: str | None) -> str:
        """The name of a weekday by its name in xknx, "" for none."""
        return {
            "monday": _("Monday"),
            "tuesday": _("Tuesday"),
            "wednesday": _("Wednesday"),
            "thursday": _("Thursday"),
            "friday": _("Friday"),
            "saturday": _("Saturday"),
            "sunday": _("Sunday"),
        }.get(day or "", "")

    # --- why a value is shown raw, behind its octets --------------------------

    def reason(self, reason: RawReason) -> str:
        """Every reason but a wrong length, which has REASON_WRONG_LENGTH."""
        return {
            RawReason.NOT_IN_PROJECT: _("Address not in the project"),
            RawReason.NO_TYPE: _("No data type"),
            RawReason.OBJECTS_DIFFER: _(
                "The linked group objects have different data types"
            ),
            RawReason.NOT_VALID: _("Not a valid value of the data type"),
            RawReason.NOT_SUPPORTED: _("Data type not supported"),
            RawReason.ENCRYPTED: _("Encrypted, the key is missing or wrong"),
        }[reason]

    @property
    def REASON_WRONG_LENGTH(self) -> str:
        """With two lengths, each as count_bytes, count_bits or LENGTH_SMALL."""
        return _("Wrong length: {received} received, {needed} needed")

    def count_bytes(self, count: int) -> str:
        return _.plural("{count} byte", "{count} bytes", count).format(count=count)

    def count_bits(self, count: int) -> str:
        return _.plural("{count} bit", "{count} bits", count).format(count=count)

    @property
    def LENGTH_SMALL(self) -> str:
        """The length of a value sent without a byte of its own."""
        return _("at most 6 bits")

    @property
    def FRAME_STANDARD(self) -> str:
        return _("Standard")

    @property
    def FRAME_EXTENDED(self) -> str:
        return _("Extended")

    # --- columns -------------------------------------------------------------

    @property
    def COL_NUMBER(self) -> str:
        return _("#")

    @property
    def COL_DATE(self) -> str:
        return _("Date")

    @property
    def COL_TIME(self) -> str:
        return _("Time")

    @property
    def COL_SERVICE(self) -> str:
        return _("Service")

    @property
    def COL_FLAGS(self) -> str:
        return _("Flags")

    @property
    def COL_PRIO(self) -> str:
        return _("Prio")

    @property
    def COL_SOURCE_ADDRESS(self) -> str:
        return _("Source Address")

    @property
    def COL_SOURCE_NAME(self) -> str:
        return _("Source Name")

    @property
    def COL_DESTINATION_ADDRESS(self) -> str:
        return _("Destination Address")

    @property
    def COL_DESTINATION_NAME(self) -> str:
        return _("Destination Name")

    @property
    def COL_BUILDING_PART(self) -> str:
        return _("Building Part")

    @property
    def COL_BUILDING_FUNCTION(self) -> str:
        return _("Building Function")

    @property
    def COL_HOP_COUNT(self) -> str:
        return _("Hop Count")

    @property
    def COL_TYPE(self) -> str:
        return _("Telegram Type")

    @property
    def COL_TYPE_SHORT(self) -> str:
        return _("Telegram Type (Short)")

    @property
    def COL_DPT(self) -> str:
        return _("DPT")

    @property
    def COL_INFO(self) -> str:
        return _("Value")

    @property
    def COL_IACK(self) -> str:
        return _("Iack")

    @property
    def COL_RAW_DATA(self) -> str:
        return _("Raw Data")

    @property
    def COL_RAW_VALUE(self) -> str:
        return _("Raw Value")

    @property
    def COL_MESSAGE_CODE(self) -> str:
        return _("Message Code")

    @property
    def COL_REPEATED(self) -> str:
        return _("Repeated")

    @property
    def COL_SECURITY(self) -> str:
        return _("Security")

    @property
    def COL_FRAME_FORMAT(self) -> str:
        return _("Frame Format")

    @property
    def COL_SYSTEM_BROADCAST(self) -> str:
        return _("System Broadcast")

    @property
    def COL_INTERFACE(self) -> str:
        return _("Interface")

    @property
    def COL_MEDIUM_INFO(self) -> str:
        return _("MediumInfo")

    @property
    def COL_SOURCE_DESCRIPTION(self) -> str:
        return _("Source Description")

    @property
    def COL_DESTINATION_DESCRIPTION(self) -> str:
        return _("Destination Description")

    @property
    def TYPE_FROM_OBJECTS(self) -> str:
        return _("{type} (from group objects)")


S = MonitorMessages()
