"""Home Assistant texts used outside the windows."""

from __future__ import annotations

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("home_assistant", _locale_dir)


class HomeAssistantMessages:
    @property
    def DETAIL_UNSUPPORTED(self) -> str:
        return _(
            "Home Assistant uses xknxproject {version}, which this editor version can't write "
            "project data for yet. Update the XKNX Editor integration."
        )

    def HISTORY_LOADED(self, count: int) -> str:
        return _.plural(
            "{count} telegram from Home Assistant in the Group Monitor",
            "{count} telegrams from Home Assistant in the Group Monitor",
            count,
        )

    @property
    def DONE_UPDATED(self) -> str:
        return _("Entities updated in Home Assistant: {count}")

    @property
    def DONE_REMOVED(self) -> str:
        return _("Entities removed from Home Assistant: {count}")

    @property
    def DONE_TIME_SERVER(self) -> str:
        return _("Home Assistant's time server sends to the chosen group addresses")

    @property
    def DONE_KEYS(self) -> str:
        return _("Home Assistant's KNX integration has the project's keys")

    @property
    def DEFAULT_BUILDING(self) -> str:
        return _("Home")

    @property
    def UNDO_ADD_SPACES(self) -> str:
        return _("Floors and areas from Home Assistant")

    @property
    def UNDO_ADD_GROUP_ADDRESSES(self) -> str:
        return _("Group addresses from Home Assistant")


S = HomeAssistantMessages()
