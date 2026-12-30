"""Why a connection to an interface could not be opened, as the window says it."""

from __future__ import annotations

from xknx.exceptions import IPSecureError, RequestResponseError
from xknx.knxip.error_code import ErrorCode

from xknxeditor.app.plugins.connection.messages import S
from xknxeditor.app.plugins.connection.secured import UnsecuredConnectionError


def connect_failure_reason(error: BaseException) -> str | None:
    """Why the connect failed with ``error``, None when that error says it itself. xknx raises
    the same error for every tunnel that could not be opened; what went wrong is its cause."""
    if isinstance(error, UnsecuredConnectionError):
        return str(error)
    cause = error.__cause__
    if isinstance(cause, IPSecureError):
        return S.CONNECT_SECURE_REFUSED
    if isinstance(cause, RequestResponseError) and cause.error_code is not None:
        return _refusal(cause.error_code)
    if isinstance(cause, (OSError, RequestResponseError)):
        return S.CONNECT_NOT_REACHED
    return None


def _refusal(code: ErrorCode) -> str:
    """What the interface's answer ``code`` to the Connect request means."""
    match code:
        case ErrorCode.E_NO_MORE_CONNECTIONS:
            return S.CONNECT_NO_FREE_TUNNEL
        case ErrorCode.E_NO_MORE_UNIQUE_CONNECTIONS:
            return S.CONNECT_NO_UNIQUE_ADDRESS
        case ErrorCode.E_CONNECTION_IN_USE:
            return S.CONNECT_TUNNEL_IN_USE
        case ErrorCode.E_AUTHORISATION_ERROR:
            return S.CONNECT_TUNNEL_NOT_ALLOWED
        case ErrorCode.E_NO_TUNNELLING_ADDRESS:
            return S.CONNECT_NO_TUNNEL_ADDRESS
        case _:
            return S.CONNECT_REFUSED.format(code=code.name)
