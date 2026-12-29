"""What the window says when an interface refuses a connection, for every KNXnet/IP error code."""

from __future__ import annotations

import pytest
from xknx.exceptions import CommunicationError, IPSecureError, RequestResponseError
from xknx.knxip.error_code import ErrorCode

from xknxeditor.app.plugins.connection.connect_errors import connect_failure_reason
from xknxeditor.app.plugins.connection.messages import S

_OWN_SENTENCE = {
    ErrorCode.E_NO_MORE_CONNECTIONS: "All tunnels of the interface are in use.",
    ErrorCode.E_NO_MORE_UNIQUE_CONNECTIONS: (
        "The interface has no free tunnel with a unique individual address. "
        "Check the tunnel addresses of the interface."
    ),
    ErrorCode.E_CONNECTION_IN_USE: (
        "The requested tunnel of the interface is already in use."
    ),
    ErrorCode.E_AUTHORISATION_ERROR: (
        "The passwords used do not allow access to the requested tunnel. "
        "Check that the project or keyring matches the interface."
    ),
    ErrorCode.E_NO_TUNNELLING_ADDRESS: (
        "The requested address is not a tunnel address of the interface. "
        "Check that the project or keyring matches the interface."
    ),
}


def _refused(cause: BaseException) -> CommunicationError:
    """A failed connect as xknx raises it: what went wrong is the cause."""
    error = CommunicationError("Tunnel connection could not be established")
    error.__cause__ = cause
    return error


@pytest.mark.parametrize("code", ErrorCode, ids=lambda code: code.name)
def test_every_refusal_says_what_is_wrong(code: ErrorCode) -> None:
    reason = connect_failure_reason(_refused(RequestResponseError("", error_code=code)))
    assert reason == _OWN_SENTENCE.get(
        code, f"The interface refused the connection ({code.name})."
    )


@pytest.mark.parametrize(
    ("cause", "reason"),
    [
        (IPSecureError("wrong password"), S.CONNECT_SECURE_REFUSED),
        (RequestResponseError("no answer"), S.CONNECT_NOT_REACHED),
        (OSError(), S.CONNECT_NOT_REACHED),
        (ValueError(), None),
    ],
    ids=["passwords", "no answer", "unreachable", "other"],
)
def test_failures_without_an_error_code(
    cause: BaseException, reason: str | None
) -> None:
    assert connect_failure_reason(_refused(cause)) == reason
