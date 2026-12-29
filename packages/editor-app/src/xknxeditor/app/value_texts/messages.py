"""The words for the values of the common data point types.

The KNX master data has them in English only. The msgids are its texts, so "Open" is the command
of 1.009 and "open" the state of 1.019. They have a gettext domain of their own: "Low" is a
priority elsewhere, and "Start" a row of the monitor.
"""

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("values", _locale_dir)


class ValueMessages:
    @property
    def FIELD_CONTROL(self) -> str:
        """Whether a value with priority (2.x) is forced."""
        return _("Control")

    @property
    def FIELD_VALUE(self) -> str:
        """The value of a value with priority (2.x)."""
        return _("Value")

    def bits(self) -> dict[int, tuple[str, str]]:
        """The texts for 0 and 1 of the subtypes of main type 1."""
        return {
            1: (_("Off"), _("On")),
            2: (_("False"), _("True")),
            3: (_("Disable"), _("Enable")),
            4: (_("No ramp"), _("Ramp")),
            5: (_("No alarm"), _("Alarm")),
            6: (_("Low"), _("High")),
            7: (_("Decrease"), _("Increase")),
            8: (_("Up"), _("Down")),
            9: (_("Open"), _("Close")),
            10: (_("Stop"), _("Start")),
            11: (_("Inactive"), _("Active")),
            12: (_("Not inverted"), _("Inverted")),
            13: (_("Start/stop"), _("Cyclically")),
            14: (_("Fixed"), _("Calculated")),
            15: (_("no action (dummy)"), _("reset command (trigger)")),
            16: (
                _("no action (dummy)"),
                _("acknowledge command (trigger), e.g. for alarming"),
            ),
            17: (_("trigger (0)"), _("trigger (1)")),
            18: (_("not occupied"), _("occupied")),
            19: (_("closed"), _("open")),
            21: (_("logical function OR"), _("logical function AND")),
            22: (_("scene A"), _("scene B")),
            23: (
                _("only move Up/Down mode (shutter)"),
                _("move Up/Down + StepStop mode (blind)"),
            ),
            24: (_("Day"), _("Night")),
            100: (_("cooling"), _("heating")),
        }

    def hvac_modes(self) -> tuple[str, ...]:
        """The texts of 20.102, from 0 on."""
        return (
            _("Auto"),
            _("Comfort"),
            _("Standby"),
            _("Economy"),
            _("Building Protection"),
        )


S = ValueMessages()
