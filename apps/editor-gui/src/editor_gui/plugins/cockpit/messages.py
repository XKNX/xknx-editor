"""Cockpit texts used outside the windows."""

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("cockpit", _locale_dir)


class CockpitMessages:
    @property
    def PANEL_COCKPIT(self) -> str:
        return _("Device Overview")

    @property
    def COCKPIT_LOADED_FULL(self) -> str:
        return _("loaded")

    @property
    def COCKPIT_LOADED_NONE(self) -> str:
        return _("not loaded")

    @property
    def COCKPIT_LOADED_PARTIAL(self) -> str:
        return _("partial ({done}/{total})")

    @property
    def COCKPIT_LOADED_TOOLTIP_IA(self) -> str:
        return _("Individual Address")

    @property
    def COCKPIT_LOADED_TOOLTIP_APP(self) -> str:
        return _("Application Program")

    @property
    def COCKPIT_LOADED_TOOLTIP_COMM(self) -> str:
        return _("Communication Part")

    @property
    def COCKPIT_LOADED_TOOLTIP_MEDIUM(self) -> str:
        return _("Medium Config")

    @property
    def COCKPIT_LOADED_TOOLTIP_PARAMS(self) -> str:
        return _("Parameters")

    @property
    def COCKPIT_LOADED_TOOLTIP_SERIAL(self) -> str:
        return _("Serial: {serial}")

    @property
    def COCKPIT_LOADED_TOOLTIP_LAST_DOWNLOAD(self) -> str:
        return _("Last Download: {when}")


S = CockpitMessages()
