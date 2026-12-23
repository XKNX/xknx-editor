import sys

import pytest


def patch_app_global(monkeypatch: pytest.MonkeyPatch, name: str, value: object) -> None:
    """Patch the global wherever KnxGuiApp looks it up."""
    from editor_gui import main

    monkeypatch.setattr(main, name, value)
    for key, module in tuple(sys.modules.items()):
        if key.startswith("editor_gui.app.") and hasattr(module, name):
            monkeypatch.setattr(module, name, value)
