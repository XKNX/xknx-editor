"""Why a connection to an interface could not be opened, as the window says it."""

from __future__ import annotations

from xknx.exceptions import IPSecureError, RequestResponseError

from xknxeditor.app.plugins.connection.busmonitor import rejection_reason
from xknxeditor.app.plugins.connection.messages import S


def connect_failure_reason(error: BaseException) -> str | None:
    """Why the connect failed with ``error``, None when that error says it itself. xknx raises
    the same error for every tunnel that could not be opened; what went wrong is its cause."""
    cause = error.__cause__
    if isinstance(cause, IPSecureError):
        return S.CONNECT_SECURE_REFUSED
    if isinstance(cause, RequestResponseError) and cause.error_code is not None:
        if rejection_reason(cause.error_code) == "busy":
            return S.CONNECT_NO_FREE_TUNNEL
        return S.CONNECT_REFUSED.format(code=cause.error_code.name)
    if isinstance(cause, (OSError, RequestResponseError)):
        return S.CONNECT_NOT_REACHED
    return None
