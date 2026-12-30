"""Cockpit window texts in the same gettext domain as the service messages."""

from editor_gui.plugins.cockpit.messages import _


class CockpitStrings:
    @property
    def COCKPIT_EMPTY(self) -> str:
        return _("No project open")

    @property
    def COCKPIT_SEARCH(self) -> str:
        return _("Filter devices…")

    @property
    def COCKPIT_ATTENTION_ONLY(self) -> str:
        return _("Needs attention only")

    def COCKPIT_SKIPPED(self, count: int) -> str:
        return _.plural(
            "{count} device without product data",
            "{count} devices without product data",
            count,
        )

    @property
    def COCKPIT_COL_ADDRESS(self) -> str:
        return _("Address")

    @property
    def COCKPIT_COL_NAME(self) -> str:
        return _("Name")

    @property
    def COCKPIT_COL_ROOM(self) -> str:
        return _("Room")

    @property
    def COCKPIT_COL_SERIAL_NUMBER(self) -> str:
        return _("Serial Number")

    @property
    def COCKPIT_COL_LAST_DOWNLOAD(self) -> str:
        return _("Last Download")

    @property
    def COCKPIT_SHOW_ROOM(self) -> str:
        return _("Show Room in Buildings")

    def COCKPIT_SELECTED(self, count: int) -> str:
        return _.plural(
            "{count} device selected",
            "{count} devices selected",
            count,
        )

    @property
    def COCKPIT_ADD_TO_SELECTION(self) -> str:
        return _("Add to Selection")

    @property
    def COCKPIT_REMOVE_FROM_SELECTION(self) -> str:
        return _("Remove from Selection")

    @property
    def COCKPIT_SELECT_UP_TO_HERE(self) -> str:
        return _("Select Up to Here")

    @property
    def COCKPIT_COL_PRODUCT(self) -> str:
        return _("Product")

    @property
    def COCKPIT_COL_STATUS(self) -> str:
        return _("Status")

    @property
    def COCKPIT_OK(self) -> str:
        return _("OK")

    @property
    def COCKPIT_COL_LOADED(self) -> str:
        return _("Loaded")


S = CockpitStrings()
