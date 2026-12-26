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
        return _("Needs Attention Only")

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
