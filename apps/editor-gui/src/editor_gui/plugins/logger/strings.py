"""Logger window texts in the same gettext domain as the service messages."""

from editor_gui.plugins.logger.messages import _
from editor_gui.strings import BaseStrings


class LoggerStrings(BaseStrings):
    @property
    def FILTER_PLACEHOLDER(self) -> str:
        return _("Filter…")

    @property
    def COL_TIME(self) -> str:
        return _("Time")

    @property
    def COL_LEVEL(self) -> str:
        return _("Level")

    @property
    def COL_MESSAGE(self) -> str:
        return _("Message")

    @property
    def COPY_LOG(self) -> str:
        return _("Copy Log")

    @property
    def LEVEL_DEBUG(self) -> str:
        return _("Debug")

    @property
    def LEVEL_INFO(self) -> str:
        return _("Info")

    @property
    def LEVEL_WARNING(self) -> str:
        return _("Warning")

    @property
    def LEVEL_ERROR(self) -> str:
        return _("Error")

    @property
    def LEVEL_HINT(self) -> str:
        return _(
            "The lowest level shown: entries of this level and of the levels above it"
        )

    def LOG_ENTRIES(self, count: int) -> str:
        return _.plural("{count} log entry", "{count} log entries", count)

    def LOG_ENTRIES_SHOWN(self, count: int) -> str:
        return _.plural(
            "{count} shown with the filter", "{count} shown with the filter", count
        )


S = LoggerStrings()
