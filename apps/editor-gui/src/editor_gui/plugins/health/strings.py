"""Health plugin strings."""

from pathlib import Path

from editor_gui.strings import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("health", _locale_dir)


class HealthStrings:
    @property
    def PANEL_HEALTH(self) -> str:
        return _("Health")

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

    @property
    def HEALTH_NO_ADDRESS(self) -> str:
        return _("{device}: no individual address")

    @property
    def HEALTH_DUPLICATE_ADDRESS(self) -> str:
        return _("Duplicate individual address {address} ({device})")

    def HEALTH_SKIPPED(self, count: int) -> str:
        return _.plural(
            "{count} device skipped: application not in catalog",
            "{count} devices skipped: application not in catalog",
            count,
        )

    def HEALTH_UNLINKED(self, count: int) -> str:
        return _.plural(
            "{device}: {count} unlinked group object",
            "{device}: {count} unlinked group objects",
            count,
        )

    @property
    def HEALTH_NO_DPT(self) -> str:
        return _("{address} {name}: no datapoint type")

    @property
    def HEALTH_NO_SENDER(self) -> str:
        return _("{address} {name}: no known value source in the project")

    def HEALTH_SENDERS(self, count: int) -> str:
        return _.plural(
            "{address} {name}: {count} transmit-capable group object; check assignment",
            "{address} {name}: {count} transmit-capable group objects; check assignment",
            count,
        )

    # --- checks: the name of each kind of finding, as its group's header shows it ---

    @property
    def CHECK_NO_ADDRESS(self) -> str:
        return _("No Individual Address")

    @property
    def CHECK_DUPLICATE_ADDRESS(self) -> str:
        return _("Duplicate Individual Address")

    @property
    def CHECK_MISSING_APPLICATION(self) -> str:
        return _("Application Not in Catalog")

    @property
    def CHECK_DOWNLOAD_PENDING(self) -> str:
        return _("Programming Pending")

    @property
    def CHECK_UNLINKED_OBJECTS(self) -> str:
        return _("Unlinked Group Objects")

    @property
    def CHECK_NO_DATAPOINT_TYPE(self) -> str:
        return _("No Datapoint Type")

    @property
    def CHECK_NO_VALUE_SOURCE(self) -> str:
        return _("No Known Value Source")

    @property
    def CHECK_SEVERAL_SENDERS(self) -> str:
        return _("Several Transmit-Capable Group Objects")

    @property
    def CHECK_NO_VALUE_SOURCE_HINT(self) -> str:
        return _(
            "No group object of the project sends or answers on these group addresses. A group "
            "address has a source too when Home Assistant sends to it, when it is marked as "
            "written by another program, or when the Group Monitor's current recording shows a "
            "write or response to it from an individual address that is no device of the project."
        )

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

    @property
    def HEALTH_HIDDEN_CHECKS_HINT(self) -> str:
        return _("Hidden checks are remembered for this project")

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

    # --- export ---

    @property
    def HEALTH_EXPORT(self) -> str:
        return _("Export…")

    @property
    def HEALTH_EXPORT_TITLE(self) -> str:
        return _("Export Health Findings")

    @property
    def HEALTH_EXPORT_HINT(self) -> str:
        return _(
            "Saves the findings the list shows as a CSV file: the selected kinds, without the "
            "hidden checks"
        )

    def HEALTH_EXPORTED(self, count: int) -> str:
        return _.plural(
            "{count} finding exported to {path}",
            "{count} findings exported to {path}",
            count,
        )

    @property
    def HEALTH_SEVERITY_ERROR(self) -> str:
        return _("Error")

    @property
    def HEALTH_SEVERITY_WARNING(self) -> str:
        return _("Warning")

    @property
    def HEALTH_SEVERITY_HINT(self) -> str:
        return _("Hint")

    @property
    def EXPORT_SEVERITY(self) -> str:
        return _("Severity")

    @property
    def EXPORT_CHECK(self) -> str:
        return _("Check")

    @property
    def EXPORT_CATEGORY(self) -> str:
        return _("Category")

    @property
    def EXPORT_MESSAGE(self) -> str:
        return _("Message")

    @property
    def EXPORT_DEVICE(self) -> str:
        return _("Device")

    @property
    def EXPORT_GROUP_ADDRESS(self) -> str:
        return _("Group Address")


S = HealthStrings()
