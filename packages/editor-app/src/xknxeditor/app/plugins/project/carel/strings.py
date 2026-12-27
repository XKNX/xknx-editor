"""Texts of the Carel tab (the Modbus-KNX gateway's configuration)."""

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("carel", _locale_dir)


class CarelStrings:
    @property
    def TAB(self) -> str:
        return _("Carel")

    @property
    def TAB_GENERAL(self) -> str:
        return _("General Settings")

    @property
    def TAB_DATAPOINTS(self) -> str:
        return _("Datapoints Settings")

    @property
    def TAB_STRING_TABLES(self) -> str:
        return _("String Tables")

    # -- general settings

    @property
    def MODBUS_SETTINGS(self) -> str:
        return _("Modbus Settings")

    @property
    def KNX_SETTINGS(self) -> str:
        return _("KNX Settings")

    @property
    def SLAVE_ADDRESS(self) -> str:
        return _("Slave Address")

    @property
    def BAUD(self) -> str:
        return _("Baud")

    @property
    def MAX_COILS(self) -> str:
        return _("Max Multiple Coils")

    @property
    def MAX_REGISTERS(self) -> str:
        return _("Max Multiple Regs")

    @property
    def CROSSTABLE(self) -> str:
        return _("Selected Crosstable")

    @property
    def TRANSMISSION_DELAY(self) -> str:
        return _("Transmission Delay (Seconds) After Bus Voltage Recovery")

    @property
    def TELEGRAMS_PER_SECOND(self) -> str:
        return _("Max Number of Telegrams per Second (0 = Unlimited)")

    @property
    def IMPORT(self) -> str:
        return _("Import 2CF…")

    @property
    def IMPORT_FILTER(self) -> str:
        return _("Carel variable files (*.2cf *.2ct)")

    # -- datapoints

    @property
    def NO_IMPORT(self) -> str:
        return _("Import a variable file (.2cf) in General Settings to add datapoints.")

    @property
    def OBJECT_NUMBER(self) -> str:
        return _("Obj #")

    @property
    def VARIABLE(self) -> str:
        return _("Variable")

    @property
    def DESCRIPTION(self) -> str:
        return _("Description")

    @property
    def ADD(self) -> str:
        return _("Add…")

    @property
    def DELETE(self) -> str:
        return _("Delete")

    @property
    def SELECT_DATAPOINT(self) -> str:
        return _("Select a datapoint to edit it.")

    @property
    def MODBUS_DATAPOINT(self) -> str:
        return _("Modbus Datapoint")

    @property
    def NAME(self) -> str:
        return _("Name")

    @property
    def TYPE(self) -> str:
        return _("Type")

    @property
    def ADDRESS_READ(self) -> str:
        return _("Address Read")

    @property
    def ADDRESS_WRITE(self) -> str:
        return _("Address Write")

    @property
    def REGISTERS(self) -> str:
        return _("Number of Regs")

    @property
    def ENDIANNESS(self) -> str:
        return _("Endianness")

    @property
    def VALUE_CONVERSION(self) -> str:
        return _("Value Conversion")

    @property
    def VALUE(self) -> str:
        return _("Value")

    @property
    def BIT_POSITION(self) -> str:
        return _("Bit Position")

    @property
    def BITS(self) -> str:
        return _("Number of Bits")

    @property
    def FACTOR(self) -> str:
        return _("A")

    @property
    def OFFSET(self) -> str:
        return _("B")

    @property
    def ROUNDING(self) -> str:
        return _("Rounding")

    @property
    def TRUTH_VALUE(self) -> str:
        return _("Truth Value")

    @property
    def INVERT(self) -> str:
        return _("Invert Boolean")

    @property
    def KNX_DATAPOINT(self) -> str:
        return _("KNX Datapoint")

    @property
    def KNX_TYPE(self) -> str:
        return _("KNX Type")

    @property
    def MAPPING_TABLE(self) -> str:
        return _("Mapping Table")

    @property
    def NOT_USED(self) -> str:
        return _("Not used")

    @property
    def SEND_CONDITION(self) -> str:
        return _("Sending Condition")

    @property
    def NO_SEND(self) -> str:
        return _("No send")

    @property
    def ON_CHANGE(self) -> str:
        return _("On change")

    @property
    def ON_DIFFERENCE(self) -> str:
        return _("On difference")

    @property
    def DIFFERENCE(self) -> str:
        return _("Sending Difference")

    @property
    def CYCLIC(self) -> str:
        return _("Cyclic Sending")

    @property
    def INTERVAL(self) -> str:
        return _("Interval [s]")

    @property
    def YES(self) -> str:
        return _("Yes")

    @property
    def NO(self) -> str:
        return _("No")

    # -- add dialog

    @property
    def ADD_TITLE(self) -> str:
        return _("Add Datapoint")

    @property
    def FILTER(self) -> str:
        return _("Filter")

    @property
    def OK(self) -> str:
        return _("OK")

    @property
    def CANCEL(self) -> str:
        return _("Cancel")

    @property
    def ALL_USED(self) -> str:
        return _("Every object of the gateway is used.")

    # -- crosstable dialog

    @property
    def CROSSTABLE_TITLE(self) -> str:
        return _("Select Crosstable")

    @property
    def CROSSTABLE_HINT(self) -> str:
        return _(
            "The file asks where the integer variables are in the controller's address range."
        )

    # -- string tables

    @property
    def TABLE_NUMBER(self) -> str:
        return _("#")

    @property
    def ENTRIES(self) -> str:
        return _("Number of Entries")

    @property
    def TEXT(self) -> str:
        return _("Text")

    # -- confirmations and messages

    @property
    def WARNING(self) -> str:
        return _("Warning")

    @property
    def CONFIRM_IMPORT(self) -> str:
        return _(
            "Importing a new 2CF file deletes all configured datapoints. Do you want to continue?"
        )

    @property
    def REMOVE_LINKS_TITLE(self) -> str:
        return _("Remove Group Associations")

    @property
    def CONFIRM_REMOVE_LINKS(self) -> str:
        return _(
            "This change removes group associations. Do you really want to delete them?"
        )

    @property
    def LINKS_NOT_MOVED(self) -> str:
        return _(
            "The group associations of the following datapoints cannot be moved, so the "
            "datapoint is not deleted."
        )

    @property
    def NOT_A_GATEWAY(self) -> str:
        return _("The device is no Carel Modbus-KNX gateway.")

    @property
    def NO_VARIABLES(self) -> str:
        return _("No variable file is imported.")

    @property
    def UNKNOWN_VARIABLE(self) -> str:
        return _("The imported variable file has no variable {index}.")

    @property
    def FILE_UNREADABLE(self) -> str:
        return _("The variable file cannot be read: {error}")

    # -- history

    @property
    def HISTORY_IMPORT(self) -> str:
        return _("Import Carel variables")

    @property
    def HISTORY_ADD(self) -> str:
        return _("Add Carel datapoint")

    @property
    def HISTORY_DELETE(self) -> str:
        return _("Delete Carel datapoint")

    @property
    def HISTORY_CHANGE(self) -> str:
        return _("Change Carel datapoint")

    @property
    def HISTORY_SETTINGS(self) -> str:
        return _("Change Carel settings")

    @property
    def HISTORY_TABLE(self) -> str:
        return _("Change Carel string table")

    # -- choices

    def baud_rate(self, rate: int) -> str:
        return _("{rate} Baud").format(rate=rate)

    def table(self, number: int) -> str:
        return _("Table {number}").format(number=number)

    @property
    def MODBUS_TYPES(self) -> dict[int, str]:
        """By Modbus type: coil, discrete input, holding register, input register."""
        return {
            0: _("Coil"),
            1: _("Discrete input"),
            2: _("Holding register"),
            3: _("Input register"),
        }

    @property
    def VALUE_KINDS(self) -> dict[int, str]:
        """By the value's type: boolean, signed, unsigned, floating point."""
        return {
            0: _("Boolean"),
            1: _("Integer signed"),
            2: _("Integer unsigned"),
            3: _("Floating point"),
        }

    @property
    def ROUNDINGS(self) -> dict[int, str]:
        return {
            0: _("To nearest"),
            1: _("Down"),
            2: _("Up"),
            3: _("Towards zero"),
            4: _("Away from zero"),
        }

    @property
    def ENDIANNESS_ONE_REGISTER(self) -> dict[int, str]:
        return {0: _("Big (2,1)"), 2: _("Little (1,2)")}

    @property
    def ENDIANNESS_TWO_REGISTERS(self) -> dict[int, str]:
        return {
            0: _("Big (4,3,2,1)"),
            1: _("Little (1,2,3,4)"),
            2: _("Big swapped (3,4,1,2)"),
            3: _("Little swapped (2,1,4,3)"),
        }

    def imported(self, count: int) -> str:
        return _.plural(
            "{count} variable imported", "{count} variables imported", count
        ).format(count=count)


S = CarelStrings()
