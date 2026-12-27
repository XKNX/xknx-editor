"""Bus diagram texts used outside the windows."""

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("bus_diagram", _locale_dir)


class BusDiagramMessages:
    @property
    def PANEL_BUS_DIAGRAM(self) -> str:
        return _("Bus Diagram")


S = BusDiagramMessages()
