import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Any

import pytest

from xknxeditor.app.plugins.project.project_model import EvaluatedExport
from xknxeditor.proj import ExportInputs


@dataclass(frozen=True)
class NoDevices:
    """What a stub of the project service captures for an export: nothing to evaluate."""

    path: Path | None = None
    scratch: Path | None = None

    def evaluate_export(
        self, _cancel: Event, _progress: Callable[[int, int], None]
    ) -> EvaluatedExport:
        return EvaluatedExport(ExportInputs(), {}, frozenset())


def stub_app(**attributes: object) -> Any:
    """The app with its methods, but without its start: it has only ``attributes``."""
    from editor_gui.classic import KnxGuiApp

    app = KnxGuiApp.__new__(KnxGuiApp)
    vars(app).update(attributes)
    return app


def patch_app_global(monkeypatch: pytest.MonkeyPatch, name: str, value: object) -> None:
    """Patch the global wherever KnxGuiApp looks it up."""
    from editor_gui import classic as main

    monkeypatch.setattr(main, name, value)
    for key, module in tuple(sys.modules.items()):
        if key.startswith("editor_gui.app.") and hasattr(module, name):
            monkeypatch.setattr(module, name, value)
