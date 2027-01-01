"""The translator of the Gira X1 texts; the texts of its tab are in its plugin."""

from __future__ import annotations

from pathlib import Path

from xknxeditor.app.i18n import create_translator

_locale_dir = Path(__file__).parent / "locales"
_ = create_translator("gira_x1", _locale_dir)
