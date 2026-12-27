"""Texts of the Gira SmartSensor configuration. The element names, fields, choices and
messages come from ``xknxeditor.vendor.lkext.smartsensor.catalog`` and are translated with
:func:`label`."""

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("lkext", _locale_dir)


def label(text: str) -> str:
    """A text of the plug-in in the current language."""
    return _(text) if text else text
