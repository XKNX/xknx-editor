"""Texts of the Griesser JAX tab (the configuration of Griesser's JAX app, read only)."""

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("griesser_jax", _locale_dir)

# The values of the settings shown by a label of their own: the property of the labels by the
# setting's key (see ``JaxSetting.key``); the keys of the status feedbacks start with "status.".
_CHOICES = {
    "device.led": "DEVICE_LEDS",
    "device.child_limitations": "CHILD_LIMITATIONS",
    "device.philosophy": "PHILOSOPHIES",
    "device.logging": "LOGGING",
    "limit.type": "LIMITS",
    "command.usage": "USAGES",
    "command.repeat": "REPEATS",
    "command.reset": "RESETS",
    "operation.input": "INPUT_TYPES",
    "operation.contacts": "CONTACTS",
    "operation.led": "OPERATION_LEDS",
    "operation.objects": "OBJECT_SETS",
    "product.step_behaviour": "CODINGS",
    "product.move_strategy": "STRATEGIES",
    "motor.model": "MODELS",
    "motor.measurement": "ON_OFF",
    "motor.inversion": "INVERSIONS",
    "positions.p1_start": "STARTS",
    "positions.p2_start": "STARTS",
    "positions.p3_start": "STARTS",
    "positions.p4_start": "STARTS",
    "initial.bus_failure": "REACTIONS",
    "initial.bus_return": "REACTIONS",
    "initial.power_return": "REACTIONS",
    "initial.reset": "REACTIONS",
    "feedback.send_position": "SEND_POSITIONS",
    "feedback.preventable": "PREVENTABLE",
    "feedback.resend": "YES_NO",
    "statistics.hours_motor": "LIMIT_FEEDBACKS",
    "statistics.hours_blind": "LIMIT_FEEDBACKS",
    "statistics.cycles_motor": "LIMIT_FEEDBACKS",
    "statistics.cycles_relay": "LIMIT_FEEDBACKS",
    "statistics.overcurrent": "ACTIVE",
    "statistics.power": "ACTIVE",
    "statistics.voltage": "ACTIVE",
    "bms.send": "BMS_SENDS",
    "bms.coding": "CODINGS",
}
# Settings whose value is several of the labels, separated by spaces.
_FLAGS = frozenset({"command.usage", "operation.contacts"})


class GriesserJaxStrings:
    @property
    def TAB(self) -> str:
        # A name: the same in every language.
        return "Griesser JAX"

    @property
    def NOTE(self) -> str:
        return _(
            "This device is configured with Griesser's JAX app, which XKNX Editor can't run. "
            "The configuration made with it is shown in the {tab} tab and programmed by the "
            "normal download, but it can only be changed with that app."
        )

    @property
    def NOT_A_JAX(self) -> str:
        return _("The device is not a Griesser JAX actuator.")

    # -- status

    @property
    def MODE(self) -> str:
        return _("Mode")

    @property
    def MODE_APP(self) -> str:
        return _("Configured with the manufacturer's app")

    @property
    def MODE_CLASSIC(self) -> str:
        return _(
            "Classic mode: the parameters are the configuration, a configuration stored by "
            "the app is not used"
        )

    @property
    def STORED(self) -> str:
        return _("Stored Configuration")

    @property
    def NOT_STORED(self) -> str:
        return _("None")

    @property
    def STORED_HERE(self) -> str:
        return _("Stored with the device")

    @property
    def OTHER_APP(self) -> str:
        return _("Made with another app of the manufacturer ({app})")

    @property
    def STORAGE_VERSION(self) -> str:
        return _("Storage Version")

    @property
    def APP_VERSION(self) -> str:
        return _("App Version")

    @property
    def PARAMETERS(self) -> str:
        return _("Parameters")

    @property
    def IN_SYNC(self) -> str:
        return _("They hold the stored configuration")

    @property
    def NOT_IN_SYNC(self) -> str:
        return _("They do not hold the stored configuration")

    @property
    def NOT_IN_SYNC_WARNING(self) -> str:
        return _(
            "The parameters do not hold the stored configuration. A download programs the "
            "parameters as they are; open the device in the manufacturer's app to write the "
            "configuration into them again."
        )

    @property
    def PARAMETERS_UNREADABLE(self) -> str:
        return _("The configuration in the parameters cannot be read: {error}")

    @property
    def OLDER_STORAGE(self) -> str:
        return _(
            "The stored configuration was saved by an older version of the manufacturer's "
            "app (storage version {version}). Open the device once in the app to update it."
        )

    @property
    def NEWER_STORAGE(self) -> str:
        return _(
            "The stored configuration was saved by a newer version of the manufacturer's "
            "app (storage version {version}), which XKNX Editor cannot read yet."
        )

    @property
    def UNREADABLE(self) -> str:
        return _("The stored configuration cannot be read: {error}")

    # -- sections and columns

    @property
    def DEVICE(self) -> str:
        return _("Device")

    @property
    def CHANNEL(self) -> str:
        return _("Channel {number}")

    @property
    def INACTIVE(self) -> str:
        return _("Inactive")

    @property
    def NO_FUNCTIONS(self) -> str:
        return _("No functions")

    @property
    def HIGH_PRIORITY(self) -> str:
        return _("High priority")

    @property
    def LOW_PRIORITY(self) -> str:
        return _("Low priority")

    @property
    def LOCAL_INPUTS(self) -> str:
        return _("Local Inputs")

    @property
    def LEDS(self) -> str:
        return _("LEDs")

    @property
    def INPUTS(self) -> str:
        return _("Inputs")

    @property
    def OUTPUTS(self) -> str:
        return _("Outputs")

    @property
    def GROUP_OBJECTS(self) -> str:
        return _("Group Objects")

    @property
    def GROUP_OBJECTS_HINT(self) -> str:
        return _(
            "The group objects the configuration uses, as the parameters give them. Click a "
            "row to show the object in the Group Objects tab."
        )

    @property
    def FIRMWARE_MODULES(self) -> str:
        return _("Firmware Modules")

    @property
    def FIRMWARE_MODULES_HINT(self) -> str:
        return _("The modules of the device's firmware the configuration needs.")

    @property
    def SETTING(self) -> str:
        return _("Setting")

    @property
    def VALUE(self) -> str:
        return _("Value")

    @property
    def KIND(self) -> str:
        return _("Kind")

    @property
    def NUMBER(self) -> str:
        return _("Number")

    @property
    def GROUP_OBJECT(self) -> str:
        return _("Group Object")

    @property
    def NAME(self) -> str:
        return _("Name")

    @property
    def SIZE(self) -> str:
        return _("Size")

    @property
    def FUNCTION(self) -> str:
        return _("Function")

    @property
    def CHANNELS(self) -> str:
        return _("Channels")

    @property
    def SHOW_OBJECT(self) -> str:
        return _("Shows the group object in the Group Objects tab.")

    @property
    def OBJECT_NOT_SHOWN(self) -> str:
        return _("The device has no group object with this number.")

    @property
    def YES(self) -> str:
        return _("Yes")

    @property
    def NO(self) -> str:
        return _("No")

    def shared(self, channels: str, count: int) -> str:
        return _.plural(
            "Shared with channel {channels}", "Shared with channels {channels}", count
        ).format(channels=channels)

    # -- kinds of functions, inputs and outputs

    @property
    def FUNCTION_KINDS(self) -> dict[str, str]:
        return {
            "VerticalContainerFunction": _("Stack"),
            "HorizontalContainerFunction": _("Functions of Equal Priority"),
            "PathFunction": _("Path"),
            "ChannelSettingsFunction": _("Channel Settings"),
            "OperationFunction": _("Operation"),
            "OperationAutomaticFunction": _("Automatic Mode"),
            "NormalCommandFunction": _("Command Input"),
            "SecureCommandFunction": _("Safety Command Input"),
            "NormalGltFunction": _("BMS Control"),
            "SecureGltFunction": _("Safety BMS Control"),
            "SceneFunction": _("Scene"),
            "Switch2FoldFunction": _("Switch 2-Fold"),
            "Switch4FoldFunction": _("Switch 4-Fold"),
            "GrObjOperationFunction": _("Griesser Object: Operation"),
            "GrObjAutomaticFunction": _("Griesser Object: Automatic Mode"),
            "GrObjTimerFunction": _("Griesser Object: Time"),
            "GrObjSecureFunction": _("Griesser Object: Safety"),
            "StackTemplateFunction": _("Room Template"),
        }

    @property
    def IO_KINDS(self) -> dict[str, str]:
        return {
            "KnxSensor": _("Group object (input)"),
            "WireSensor": _("Local input"),
            "RadioSensor": _("Radio input"),
            "KnxOutput": _("Group object (output)"),
            "LedOutput": _("LED"),
        }

    def function_kind(self, kind: str) -> str:
        return self.FUNCTION_KINDS.get(kind, kind)

    def io_kind(self, kind: str) -> str:
        return self.IO_KINDS.get(kind, kind)

    # -- settings

    @property
    def GROUPS(self) -> dict[str, str]:
        """The headings of the settings by the first part of their key."""
        return {
            "lock": _("Lock-Out"),
            "limit": _("Limitation"),
            "command": _("Command Behaviour"),
            "operation": _("Operation"),
            "product": _("Facade Product"),
            "motor": _("Motor"),
            "positions": _("Shading Positions"),
            "initial": _("Initial Behaviour"),
            "feedback": _("Feedback"),
            "status": _("Status Feedback"),
            "statistics": _("Operating Data"),
            "bms": _("Building Management"),
        }

    @property
    def SETTINGS(self) -> dict[str, str]:
        return {
            "device.description": _("Description"),
            "device.led": _("Device LED"),
            "device.child_limitations": _("Limitations of Lower Functions"),
            "device.philosophy": _("Operating Philosophy"),
            "device.logging": _("Diagnostic Logging"),
            "device.debug_logging": _("Debug Logging"),
            "lock.reset": _("Lock-Out Ends After"),
            "limit.type": _("Limited To"),
            "limit.positions": _("Free Positions"),
            "limit.height": _("Free Height"),
            "limit.angle": _("Free Angle"),
            "command.usage": _("Commands For"),
            "command.repeat": _("Repeat After Lock-Out"),
            "command.reset": _("Commands Reset"),
            "operation.input": _("Input"),
            "operation.contacts": _("Contacts"),
            "operation.led": _("LED Display"),
            "operation.objects": _("Bus Objects"),
            "product.id": _("Product"),
            "product.family": _("Product Family"),
            "product.type": _("Product Type"),
            "product.slat_turnover": _("Slat Turnover Time"),
            "product.slat_turnover_open": _("Slat Turnover Time (Open)"),
            "product.step": _("Step Time"),
            "product.step_behaviour": _("Step Behaviour"),
            "product.move_strategy": _("Positioning"),
            "product.play": _("Play at Turnover"),
            "motor.id": _("Motor"),
            "motor.model": _("Limit Switches"),
            "motor.edition": _("Edition"),
            "motor.relay": _("Relay Switch Time"),
            "motor.measurement": _("Transit Time Measurement"),
            "motor.up": _("Transit Time Up"),
            "motor.down": _("Transit Time Down"),
            "motor.follow_up_up": _("Follow-Up Time Up"),
            "motor.follow_up_down": _("Follow-Up Time Down"),
            "motor.warm_up": _("Start-Up Delay"),
            "motor.inversion": _("Swapped Inputs"),
            "positions.shading": _("Shading Position"),
            "positions.correction": _("Position Correction"),
            "initial.bus_failure": _("On Bus Failure"),
            "initial.bus_return": _("On Bus Return"),
            "initial.power_return": _("On Power Return"),
            "initial.reset": _("After a Reset"),
            "feedback.send_position": _("Send Position"),
            "feedback.preventable": _("Position Feedback"),
            "feedback.resend": _("Send Again"),
            "feedback.percentage": _("Sending Step"),
            "statistics.hours_motor": _("Motor Operating Hours"),
            "statistics.hours_blind": _("Blind Operating Hours"),
            "statistics.cycles_motor": _("Motor Cycles"),
            "statistics.cycles_relay": _("Relay Cycles"),
            "statistics.overcurrent": _("Motor Overcurrent"),
            "statistics.power": _("Motor Power"),
            "statistics.voltage": _("Device Voltage"),
            "bms.send": _("Send BMS Object"),
            "bms.coding": _("BMS Coding"),
        }

    @property
    def STATUSES(self) -> dict[str, str]:
        """The status feedbacks of a channel, by their stored names."""
        return {
            "FinalPositionTop": _("Upper End Position"),
            "FinalPositionBottom": _("Lower End Position"),
            "ShadingArea": _("In the Shading Area"),
            "DestinationReached": _("Target Reached"),
            "PositionUnknown": _("Position Unknown"),
            "MoveUpNotPossible": _("Up Not Possible"),
            "MoveAngleNotPossible": _("Angle Not Possible"),
            "RestrictedOperatingActive": _("Restricted Operation"),
            "CheckMotor": _("Check Motor"),
            "CheckInstallation": _("Check Installation"),
            "AutomaticLockActive": _("Automatic Mode Lock-Out"),
            "OperationLockActive": _("Operation Lock-Out"),
            "SecurityLockActive": _("Safety Lock-Out"),
            "ChannelDefect": _("Channel Defect"),
        }

    def position_time(self, position: str) -> str:
        return _("{position} Time").format(position=position)

    def position_start(self, position: str) -> str:
        return _("{position} Measured From").format(position=position)

    def setting(self, key: str) -> str:
        """The label of a known setting."""
        group, _dot, name = key.partition(".")
        if group == "status":
            return self.STATUSES.get(name, name)
        if group == "positions" and name[:1] == "p" and name[1:2].isdigit():
            position = name[:2].upper()
            if name.endswith("_start"):
                return self.position_start(position)
            return self.position_time(position)
        return self.SETTINGS.get(key, key)

    def group(self, key: str) -> str:
        group = key.partition(".")[0]
        return self.GROUPS.get(group, group)

    def value(self, key: str, value: str) -> str:
        """A stored value of the known setting ``key`` by its label, when it has one."""
        if key.startswith("status."):
            return self.STATUS_FEEDBACKS.get(value, value)
        choices = _CHOICES.get(key)
        if choices is None:
            return value
        labels: dict[str, str] = getattr(self, choices)
        if key in _FLAGS:
            return ", ".join(labels.get(part, part) for part in value.split())
        return labels.get(value, value)

    # -- the values of settings

    @property
    def YES_NO(self) -> dict[str, str]:
        return {"Yes": self.YES, "No": self.NO}

    @property
    def ON_OFF(self) -> dict[str, str]:
        return {"On": _("On"), "Off": _("Off")}

    @property
    def ACTIVE(self) -> dict[str, str]:
        return {"Activated": _("On"), "Deactivated": _("Off")}

    @property
    def CODINGS(self) -> dict[str, str]:
        # A name: the same in every language.
        return {"Griesser": "Griesser", "Knx": "KNX"}

    @property
    def DEVICE_LEDS(self) -> dict[str, str]:
        return {
            "AlwaysOn": _("Always on"),
            "AfterResetOrControl": _("For 30 minutes after a reset or a test button"),
            "AlwaysOff": _("Always off"),
        }

    @property
    def CHILD_LIMITATIONS(self) -> dict[str, str]:
        return {
            "Include": _("Taken into account"),
            "Exclude": _("Not taken into account"),
        }

    @property
    def PHILOSOPHIES(self) -> dict[str, str]:
        return {"Griesser": "Griesser", "KnxStandard": _("KNX standard")}

    @property
    def LOGGING(self) -> dict[str, str]:
        return {"Active": _("On"), "Inactive": _("Off (eco mode)")}

    @property
    def LIMITS(self) -> dict[str, str]:
        return {
            "PnPosition": _("Positions P1 to P4"),
            "Height": _("Height"),
            "Angle": _("Angle"),
            "Position": _("Height and angle"),
        }

    @property
    def USAGES(self) -> dict[str, str]:
        return {
            "None": _("None"),
            "Safety": _("Safety"),
            "Automatic": _("Automatic mode"),
            "Operation": _("Operation"),
        }

    @property
    def REPEATS(self) -> dict[str, str]:
        return {
            "No": self.NO,
            "AllBeforeLock": _("Those before the lock-out"),
            "All": _("All"),
        }

    @property
    def RESETS(self) -> dict[str, str]:
        return {
            "Never": _("Never"),
            "OnLockSet": _("When a lock-out starts"),
            "OnLockReset": _("When a lock-out ends"),
        }

    @property
    def INPUT_TYPES(self) -> dict[str, str]:
        return {"Wire": _("Local input"), "KnxBus": _("Bus"), "Radio": _("Radio")}

    @property
    def CONTACTS(self) -> dict[str, str]:
        return {"Up": _("Up"), "Down1": _("Down 1"), "Down": _("Down")}

    @property
    def OPERATION_LEDS(self) -> dict[str, str]:
        return {
            "None": _("None"),
            "Internal": _("Status of the channel"),
            "External": _("From the bus"),
        }

    @property
    def OBJECT_SETS(self) -> dict[str, str]:
        return {
            "None": _("None"),
            "Reduced": _("Only 1-bit objects"),
            "AllObjects": _("All objects"),
        }

    @property
    def STRATEGIES(self) -> dict[str, str]:
        return {
            "FromTop": _("From the top"),
            "FromDown": _("From the bottom"),
            "Both": _("From the top or the bottom"),
        }

    @property
    def MODELS(self) -> dict[str, str]:
        return {
            "LimitSwitch2": _("2 limit switches"),
            "LimitSwitch3": _("3 limit switches"),
        }

    @property
    def INVERSIONS(self) -> dict[str, str]:
        return {
            "None": _("None"),
            "SwitchLimit": _("Down 1 and Down 2"),
            "SwitchUpDown": _("Up and Down"),
        }

    @property
    def STARTS(self) -> dict[str, str]:
        return {"FromDown2": _("Down 2"), "FromDown1": _("Down 1")}

    @property
    def REACTIONS(self) -> dict[str, str]:
        return {
            "NotActive": _("Not active"),
            "NoReaction": _("No positioning"),
            "Up": _("Up"),
            "Down": _("Down"),
            "ShadingPosition": _("Shading position"),
            "Height": _("Height"),
            "Angle": _("Angle"),
            "Position": _("Height and angle"),
            "PnPosition": _("Position P1 to P4"),
        }

    @property
    def SEND_POSITIONS(self) -> dict[str, str]:
        return {
            "Off": _("Off"),
            "OnlyRead": _("Only when read"),
            "IfGoalReached": _("When the target is reached"),
            "AtPositionChange": _("When the position changes"),
        }

    @property
    def PREVENTABLE(self) -> dict[str, str]:
        return {"Yes": _("Can be suppressed"), "No": _("Always active")}

    @property
    def STATUS_FEEDBACKS(self) -> dict[str, str]:
        return {
            "Deactivated": _("Off"),
            "OneBit": _("1-bit object"),
            "Rgb": _("RGB object"),
            "RgbAndOneBit": _("RGB and 1-bit objects"),
        }

    @property
    def LIMIT_FEEDBACKS(self) -> dict[str, str]:
        return {
            "Deactivated": _("Off"),
            "ReadOnly": _("Only when read"),
            "OnLimit": _("When the limit is exceeded"),
        }

    @property
    def BMS_SENDS(self) -> dict[str, str]:
        return {
            "Off": _("Off"),
            "OnOnlyRead": _("Only when read"),
            "OnFailureChange": _("When a fault changes"),
            "OnChange": _("On every change"),
        }


S = GriesserJaxStrings()
