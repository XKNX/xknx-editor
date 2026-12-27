"""Logger services and panels."""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from editor_gui.plugins.logger.plugin import LoggerPlugin
    from xknxeditor.app.plugins.logger.service import LogRecord, LogService

__all__ = ["LogRecord", "LogService", "LoggerPlugin"]


def __getattr__(name: str) -> Any:
    from importlib import import_module

    modules = {
        "LoggerPlugin": "editor_gui.plugins.logger.plugin",
        "LogRecord": "xknxeditor.app.plugins.logger.service",
        "LogService": "xknxeditor.app.plugins.logger.service",
    }
    if name not in modules:
        raise AttributeError(name)
    return getattr(import_module(modules[name]), name)
