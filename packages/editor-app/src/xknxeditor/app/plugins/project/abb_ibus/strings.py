"""Texts of the ABB i-bus tab. The pages' labels come from the device modules
(``xknxeditor.vendor.ibus``) and are translated with :func:`label`."""

from collections.abc import Callable
from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("ibus", _locale_dir)


def label(text: str) -> str:
    """A label of a device page in the current language."""
    return _(text) if text else text


# These take the translation as ``_``: the current language, or ``str`` for English.


def yes_no(value: bool, _: Callable[[str], str] = _) -> str:
    return _("Yes") if value else _("No")


def individual_address(_: Callable[[str], str] = _) -> str:
    return _("Individual Address")


class IbusStrings:
    @property
    def TAB(self) -> str:
        return _("ABB i-bus")

    @property
    def CHANNEL(self) -> str:
        return _("Channel")

    @property
    def READ(self) -> str:
        return _("Read from Device")

    @property
    def AUTO_REFRESH(self) -> str:
        return _("Refresh every 5 s")

    @property
    def ALLOW_CHANGES(self) -> str:
        return _("Allow Changes")

    @property
    def ALLOW_CHANGES_OPTION(self) -> str:
        return _("Allow changes")

    @property
    def ALLOW_CHANGES_WARNING(self) -> str:
        return _(
            "Changes made here affect the running installation. Make sure the necessary "
            "safety measures are taken."
        )

    @property
    def CONNECT_FIRST(self) -> str:
        return _("Connect to a KNX interface to communicate with the device.")

    @property
    def NO_ADDRESS(self) -> str:
        return _("The device has no individual address.")

    @property
    def READ_FIRST(self) -> str:
        return _("Press 'Read from Device' to show what the device reports.")

    @property
    def NOT_VERIFIED(self) -> str:
        return _(
            "Ported from ABB's i-bus Tool, not yet tested with a real device of this type."
        )

    @property
    def CONFIRM_TITLE(self) -> str:
        return _("Confirm")

    @property
    def CONTINUE(self) -> str:
        return _("Continue")

    @property
    def CANCEL(self) -> str:
        return _("Cancel")

    @property
    def DISCARD_CHANGES(self) -> str:
        return _("Discard Changes")

    @property
    def SELECTED_ROW(self) -> str:
        return _("Selected: {row}")

    @property
    def SELECT_ROW(self) -> str:
        return _("Select a row to run an action on it.")

    @property
    def ALLOW_FIRST(self) -> str:
        return _('Turn on "{option}" first.').format(option=self.ALLOW_CHANGES_OPTION)

    @property
    def BUSY(self) -> str:
        return _("An operation is still running.")

    @property
    def NOTHING_CHANGED(self) -> str:
        return _("Nothing has been changed.")

    @property
    def VALID_FIRST(self) -> str:
        return _("Correct the values entered first.")

    @property
    def ENTER_NUMBER(self) -> str:
        return _("Enter a number from {minimum} to {maximum}.")

    @property
    def LOAD_DESCRIPTIONS(self) -> str:
        return _("Load Device Descriptions…")

    @property
    def DESCRIPTIONS_HINT(self) -> str:
        return _(
            "Choose the installer package of ABB's free i-bus Tool (.msi) or its "
            "Extension.Sahs.dll or Extension.NGFC.dll. Nothing of it is run, and the "
            "descriptions are kept for the next start."
        )

    @property
    def DESCRIPTION_FILES(self) -> str:
        return _("ABB i-bus Tool (.msi, .dll)")

    @property
    def READING_DESCRIPTIONS(self) -> str:
        return _("Reading the device descriptions…")

    @property
    def DESCRIPTIONS_NOT_FOR_DEVICE(self) -> str:
        return _("The file has no description of this device (it has {families}).")

    @property
    def DESCRIPTIONS_FAILED(self) -> str:
        return _("The device descriptions could not be loaded: {error}")

    @property
    def DEVICE_CHANGED(self) -> str:
        return _(
            "The device changed in the project while the operation was waiting. Try again."
        )

    @property
    def ADDRESSES_CHANGED(self) -> str:
        return _("The DALI devices may have other addresses now. Read the page again.")

    @property
    def SAVE_REPORT(self) -> str:
        return _("Save Report")

    @property
    def TEXT_FILES(self) -> str:
        return _("Text (*.txt)")

    @property
    def REPORT_SAVED(self) -> str:
        return _("The report was saved to {path}.")

    @property
    def REPORT_FAILED(self) -> str:
        return _("The report could not be saved: {error}")


S = IbusStrings()
