"""Record the undo labels of plugin actions without constructing panels or a database."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

from editor_gui.plugins.project.plugin import ProjectPlugin


def recording_plugin(project: Any) -> ProjectPlugin:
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
    plugin = ProjectPlugin.__new__(ProjectPlugin)
    log = SimpleNamespace(info=lambda *_a, **_kw: None)
    plugin._api = SimpleNamespace(project=project, log=log)  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    return plugin
