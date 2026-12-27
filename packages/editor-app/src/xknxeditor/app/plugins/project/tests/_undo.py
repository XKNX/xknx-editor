"""Record the undo labels of plugin actions without constructing panels or a database."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any, cast

from xknxeditor.app.plugins.base import PluginAPI
from xknxeditor.app.plugins.project.bulk_edits import BulkEdits


def recording_plugin(project: Any) -> BulkEdits:
    @contextmanager
    def one_undo_step(
        label: str | Callable[[], str] | None = None,
        *,
        structural: bool = True,
        atomic: bool = False,
    ) -> Iterator[None]:
        yield
        project.steps.append(label() if callable(label) else label)

    project.steps = []
    project.one_undo_step = one_undo_step
    log = SimpleNamespace(info=lambda *_a, **_kw: None)
    return BulkEdits(cast(PluginAPI, SimpleNamespace(project=project, log=log)))
