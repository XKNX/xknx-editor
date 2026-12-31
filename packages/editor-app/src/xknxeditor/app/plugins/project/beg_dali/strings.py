"""Texts of the B.E.G. DALI tab (the configuration of B.E.G.'s DALI app for a B.E.G. DALI KNX
gateway)."""

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("beg_dali", _locale_dir)
vendor_texts = create_translator("beg", _locale_dir)
"""The texts of B.E.G.'s app (parameters, their choices, device types) in the UI language, in
English for a language the app has none in."""


class BegDaliStrings:
    @property
    def TAB(self) -> str:
        # A name: the same in every language.
        return "B.E.G. DALI"

    @property
    def NOTE(self) -> str:
        return _(
            "This gateway is set up with B.E.G.'s DALI app, which XKNX Editor can't run. The "
            "configuration the app stores in the project is shown in the {tab} tab and can be "
            "changed there, but only the app programs it into the gateway and its DALI devices."
        )

    @property
    def NOT_A_GATEWAY(self) -> str:
        return _("The device is not a B.E.G. DALI KNX gateway.")

    @property
    def NOTHING_STORED(self) -> str:
        return _("B.E.G.'s DALI app has stored no configuration for this gateway yet.")

    @property
    def UNREADABLE(self) -> str:
        return _("The stored configuration cannot be read: {error}")

    # -- the gateway

    @property
    def GATEWAY(self) -> str:
        return _("Gateway")

    @property
    def MODEL(self) -> str:
        return _("Model")

    @property
    def NAME(self) -> str:
        return _("Name")

    @property
    def DESCRIPTION(self) -> str:
        return _("Description")

    @property
    def HARDWARE_VERSION(self) -> str:
        return _("Hardware Version")

    def mismatches(self, numbers: str, count: int) -> str:
        return _.plural(
            "The application's parameters of device number {numbers} do not match the "
            "binding stored here. Set “Device” and “Device Type” on the parameter pages.",
            "The application's parameters of device numbers {numbers} do not match the "
            "binding stored here. Set “Device” and “Device Type” on the parameter pages.",
            count,
        ).format(numbers=numbers)

    @property
    def NOT_CHECKED(self) -> str:
        return _(
            "The editor does not know this version of the application, so its parameters "
            "“Device” and “Device Type” are not compared with the binding."
        )

    # -- the DALI devices

    @property
    def DEVICES(self) -> str:
        return _("DALI Devices")

    @property
    def NO_DEVICES(self) -> str:
        return _("The configuration has no DALI devices.")

    @property
    def TYPE(self) -> str:
        return _("Type")

    @property
    def SHORT_ADDRESS(self) -> str:
        return _("Short Address")

    @property
    def DEVICE_NUMBER(self) -> str:
        return _("Device Number")

    @property
    def NOT_BOUND(self) -> str:
        return _("Not bound")

    def device_slot(self, number: int) -> str:
        # The application's parameters of a device number are called "Device n".
        return _("Device {number}").format(number=number)

    @property
    def NUMBER_RANGE(self) -> str:
        return _("The device number must be from 0 to {maximum}.")

    @property
    def NUMBER_TAKEN(self) -> str:
        return _("Device number {number} is already bound to {device}.")

    @property
    def LOCATION(self) -> str:
        return _("Location")

    @property
    def GROUPS(self) -> str:
        return _("Groups")

    @property
    def SCENES(self) -> str:
        return _("Scenes")

    @property
    def NONE(self) -> str:
        return _("None")

    @property
    def SELECT_DEVICE(self) -> str:
        return _("Select a DALI device to see and change its settings.")

    @property
    def GROUP(self) -> str:
        return _("Group {number}")

    @property
    def TARGET_GROUP_HINT(self) -> str:
        return _("The device sends to one group, without one to all DALI devices.")

    @property
    def CHANNEL_GROUPS_HINT(self) -> str:
        return _("Each channel chooses the group it sends to in the parameters below.")

    @property
    def SCENE(self) -> str:
        return _("Scene")

    @property
    def IN_SCENE(self) -> str:
        return _("In Scene")

    @property
    def LEVEL(self) -> str:
        return _("Level")

    def duration(self, unit: str, count: int) -> str:
        """A duration the app gives in ``unit`` (day, week, hours, minutes or seconds)."""
        texts = {
            "day": lambda: _.plural("{count} day", "{count} days", count),
            "week": lambda: _.plural("{count} week", "{count} weeks", count),
            "hours": lambda: _.plural("{count} hour", "{count} hours", count),
            "minutes": lambda: _.plural("{count} minute", "{count} minutes", count),
            "seconds": lambda: _.plural("{count} second", "{count} seconds", count),
        }
        return texts[unit]().format(count=count)

    @property
    def PARAMETERS(self) -> str:
        return _("Parameters")

    @property
    def PARAMETER(self) -> str:
        return _("Parameter")

    @property
    def VALUE(self) -> str:
        return _("Value")

    # -- the steps in the history

    @property
    def HISTORY_PARAMETER(self) -> str:
        return _("Change DALI parameter")

    @property
    def HISTORY_GROUP(self) -> str:
        return _("Change DALI group")

    @property
    def HISTORY_SCENE(self) -> str:
        return _("Change DALI scene")

    @property
    def HISTORY_DEVICE_NUMBER(self) -> str:
        return _("Change DALI device number")

    @property
    def HISTORY_LOCATION(self) -> str:
        return _("Change DALI location")

    @property
    def HISTORY_GATEWAY(self) -> str:
        return _("Change DALI gateway")


S = BegDaliStrings()
