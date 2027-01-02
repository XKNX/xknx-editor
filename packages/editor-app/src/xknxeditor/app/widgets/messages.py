"""Shared widget texts."""

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("widgets", _locale_dir)


class WidgetMessages:
    @property
    def GROUP_OBJECTS_PRIORITY_LOW(self) -> str:
        return _("Low")

    @property
    def GROUP_OBJECTS_PRIORITY_HIGH(self) -> str:
        return _("High")

    @property
    def GROUP_OBJECTS_PRIORITY_ALERT(self) -> str:
        return _("Alert")

    # A name field: what was typed or pasted beyond the limit was left out.
    @property
    def TEXT_CUT(self) -> str:
        return _("Maximum length: {limit}. The text was shortened to fit.")

    # A size in its unit ({size}: the number), see file_size.human_size.
    @property
    def SIZE_BYTES(self) -> str:
        return _("{size} B")

    @property
    def SIZE_KB(self) -> str:
        return _("{size} KB")

    @property
    def SIZE_MB(self) -> str:
        return _("{size} MB")

    @property
    def SIZE_GB(self) -> str:
        return _("{size} GB")


S = WidgetMessages()
