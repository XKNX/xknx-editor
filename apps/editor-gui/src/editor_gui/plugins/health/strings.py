"""Health window texts in the same gettext domain as the service messages."""

from xknxeditor.app.plugins.health.messages import _


class HealthStrings:
    @property
    def HEALTH_EMPTY(self) -> str:
        return _("No project open")

    @property
    def HEALTH_ALL_GOOD(self) -> str:
        return _("No issues found")

    @property
    def HEALTH_NONE_SHOWN(self) -> str:
        return _("No findings of the selected kinds")

    @property
    def HEALTH_KIND_ERRORS(self) -> str:
        return _("Errors")

    @property
    def HEALTH_KIND_WARNINGS(self) -> str:
        return _("Warnings")

    @property
    def HEALTH_KIND_HINTS(self) -> str:
        return _("Hints")

    # --- hiding checks ---

    @property
    def HEALTH_SHOWN_CHECKS(self) -> str:
        return _("Shown Checks")

    @property
    def HEALTH_HIDE_CHECK(self) -> str:
        return _("Hide Check")

    @property
    def HEALTH_SHOW_ALL(self) -> str:
        return _("Show All")

    def HEALTH_CHECKS_HIDDEN(self, count: int) -> str:
        return _.plural("{count} check hidden", "{count} checks hidden", count)

    # --- marking a group address as written by another program ---

    @property
    def HEALTH_MARK_WRITTEN(self) -> str:
        return _("Mark as Written by Another Program")

    @property
    def HEALTH_MARK_ALL_WRITTEN(self) -> str:
        return _("Mark All as Written by Another Program")

    @property
    def HEALTH_GO_TO_GROUP_ADDRESS(self) -> str:
        return _("Go to Group Address")

    @property
    def HEALTH_GO_TO_DEVICE(self) -> str:
        return _("Go to Device")

    @property
    def HEALTH_GO_TO_LINE(self) -> str:
        return _("Go to Line")

    # --- export ---

    @property
    def HEALTH_EXPORT(self) -> str:
        return _("Export…")

    @property
    def HEALTH_EXPORT_TITLE(self) -> str:
        return _("Export Health Findings")

    def HEALTH_EXPORTED(self, count: int) -> str:
        return _.plural(
            "{count} finding exported to {path}",
            "{count} findings exported to {path}",
            count,
        )


S = HealthStrings()
