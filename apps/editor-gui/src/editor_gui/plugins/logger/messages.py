"""Logger texts used outside the windows."""

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("logger", _locale_dir)


class LoggerMessages:
    @property
    def PANEL_LOGGER(self) -> str:
        return _("Logs")


S = LoggerMessages()
