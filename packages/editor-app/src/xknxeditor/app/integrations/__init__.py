"""Programs the editor works with."""

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, ClassVar

if TYPE_CHECKING:
    from xknxeditor.app.plugins.base import PluginAPI
    from xknxeditor.app.plugins.monitor.service import MonitorService


class Integration:
    """An integration called on the main thread."""

    name: ClassVar[str]
    label: ClassVar[str]

    def poll(self) -> None:
        """Called once per frame."""

    def uses(self) -> frozenset[int]:
        """Raw group addresses in use. Return the same set until it changes."""
        return frozenset()

    def project_format(self) -> tuple[str, str] | None:
        """The xknxproject format and full version to export, or None for no preference."""
        return None

    def senders(self) -> frozenset[int]:
        """Raw group addresses the integration sends to."""
        return frozenset()


type BuildIntegration = Callable[[PluginAPI, MonitorService], Integration]


def find_integration[T: Integration](
    integrations: Iterable[Integration], kind: type[T]
) -> T | None:
    """Return the first registered integration of this type, if enabled."""
    return next((i for i in integrations if isinstance(i, kind)), None)
