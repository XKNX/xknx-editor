"""Timeline window texts in the same gettext domain as the service messages."""

from editor_gui.plugins.timeline.messages import _


class TimelineStrings:
    @property
    def TIMELINE_EMPTY(self) -> str:
        return _("No project open")

    @property
    def TIMELINE_SEARCH(self) -> str:
        return _("Filter group addresses…")

    @property
    def TIMELINE_NO_PINS(self) -> str:
        return _("Tick group addresses on the left to plot their values over time.")

    @property
    def TIMELINE_NO_DATA(self) -> str:
        return _("No numeric values captured yet for the selected addresses.")

    @property
    def TIMELINE_NOT_IN_WINDOW(self) -> str:
        return _("The selected addresses have no values in this time window.")

    @property
    def TIMELINE_WINDOW(self) -> str:
        return _("Window")

    @property
    def TIMELINE_WINDOW_ALL(self) -> str:
        return _("All")


S = TimelineStrings()
