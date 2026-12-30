"""Why a server of the editor (MCP, browser UI) cannot listen, for the user."""

from __future__ import annotations

from editor_gui.strings import S
from xknxeditor.app.ports import (
    AddressNotFoundError,
    AddressNotLocalError,
    PortNotAllowedError,
)


def bind_error_text(exc: Exception) -> str:
    """The reason in the user's language, the system's own text for any other error."""
    if isinstance(exc, AddressNotLocalError):
        return S.SERVER_ADDRESS_NOT_LOCAL.format(host=exc.host)
    if isinstance(exc, AddressNotFoundError):
        return S.SERVER_ADDRESS_NOT_FOUND.format(host=exc.host)
    if isinstance(exc, PortNotAllowedError):
        return S.SERVER_PORT_NOT_ALLOWED.format(port=exc.port)
    return str(exc)
