"""Timeline texts used outside the windows."""

from pathlib import Path

from editor_gui.strings import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("timeline", _locale_dir)


class TimelineMessages:
    @property
    def PANEL_TIMELINE(self) -> str:
        return _("Timeline")


S = TimelineMessages()
