"""A connection wired as at editor startup, without a window."""

from xknxeditor.app.plugins.base import PluginAPI
from xknxeditor.app.plugins.connection.session import ConnectionSession


def editor_session(
    api: PluginAPI, *, home_assistant: bool = False
) -> ConnectionSession:
    session = ConnectionSession(api, home_assistant=home_assistant)
    session.bind_service()
    session.load_settings()
    return session
