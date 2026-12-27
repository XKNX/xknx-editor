"""Signing texts used outside the windows."""

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("signing", _locale_dir)


class SigningMessages:
    @property
    def MENU_SHOW_WINDOW(self) -> str:
        return _("Signing Key…")


S = SigningMessages()
