"""The log of a failed download tells the reason the operations history shows, in English, next to
the technical error."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import Future
from typing import Any

import pytest
from xknx.exceptions import (
    ConfirmationError,
    ManagementConnectionError,
    ManagementConnectionRefused,
    ManagementConnectionTimeout,
)
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import PropertyValueWrite

from xknxeditor.app.i18n import get_locale, set_locale
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.connection.lost_connection import InterfaceConnectionLost
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogRecord, LogService
from xknxeditor.download.errors import CompareMismatch, PartialDownloadError

_ENDED = (
    "The device ended the connection. Another program may be connected to it. Try again "
    "in a moment."
)
_KEY = bytes.fromhex("0123456789abcdef0123456789abcdef")


@pytest.fixture(autouse=True)
def german() -> Iterator[None]:
    """The log stays English, whatever language the editor shows."""
    before = get_locale()
    set_locale("de")
    yield
    set_locale(before)


def _logged(error: Exception) -> list[LogRecord]:
    logs = LogService()
    service = ConnectionService()
    service.set_logger(Logger(logs, "connection"))
    future: Future[Any] = Future()
    future.set_exception(error)
    service._log_program_result(future)  # pyright: ignore[reportPrivateUsage]
    assert service.program_notice() is False
    return [r for r in logs.get_records() if r.plugin == "connection"]


def _caused(error: Exception, cause: Exception) -> Exception:
    error.__cause__ = cause
    return error


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (ManagementConnectionRefused("disconnected"), _ENDED),
        (ManagementConnectionTimeout("No ACK"), "The device did not respond."),
        (
            _caused(
                ManagementConnectionError("error sending sequence 13"),
                ConfirmationError("confirmation timed out"),
            ),
            "The interface did not confirm sending in time.",
        ),
    ],
    ids=["ended", "silent", "not confirmed"],
)
def test_the_log_tells_the_reason_of_a_failed_download(
    error: Exception, reason: str
) -> None:
    (record,) = _logged(error)
    assert (record.level, record.event) == ("error", "Programming failed")
    assert record.payload["error"] == str(error)
    assert record.payload["reason"] == reason
    assert type(error).__name__ in record.payload["traceback"]


def test_a_download_that_had_begun_to_write_tells_its_cause() -> None:
    failed, left = _logged(
        _caused(
            PartialDownloadError("failed after writing"),
            ManagementConnectionRefused("disconnected"),
        )
    )
    assert failed.payload["error"] == "disconnected"
    assert failed.payload["reason"] == _ENDED
    assert "partially loaded" in left.event


def test_an_error_without_a_text_is_logged_as_it_is() -> None:
    (record,) = _logged(RuntimeError("Verification failed"))
    assert record.payload["error"] == "Verification failed"
    assert "reason" not in record.payload


def test_a_lost_connection_is_still_told_on_its_own() -> None:
    _, lost = _logged(
        _caused(
            ManagementConnectionError("Error while sending Telegram"),
            InterfaceConnectionLost("not connected"),
        )
    )
    assert lost.event.startswith("The connection to the KNX interface was lost")


@pytest.mark.parametrize(
    "error",
    [
        CompareMismatch(
            "Tool Key differs",
            object_index=5,
            property_id=56,
            expected=_KEY,
            read=_KEY[::-1],
        ),
        RuntimeError(
            str(
                Telegram(
                    IndividualAddress("1.1.9"),
                    payload=PropertyValueWrite(
                        object_index=5, property_id=56, data=_KEY
                    ),
                )
            )
        ),
    ],
    ids=["mismatch", "telegram"],
)
def test_no_key_reaches_the_log(error: Exception) -> None:
    for failure in (error, _caused(PartialDownloadError("failed"), error)):
        text = "\n".join(r.full_text for r in _logged(failure)).lower()
        for key in (_KEY, _KEY[::-1]):
            assert key.hex() not in text
            assert key.hex(" ") not in text
