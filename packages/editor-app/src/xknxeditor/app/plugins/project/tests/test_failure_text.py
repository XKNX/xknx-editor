"""What the window of a plug-in shows for an exception, and what the log gets."""

import pytest
import structlog

from xknxeditor.app.plugins.connection.service import SHOWN_IN_WINDOW
from xknxeditor.app.plugins.project.failure_text import failure
from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.proj import ProjectWriteError, WriteProblem


@pytest.mark.parametrize("kind", [ValueError, OSError, DaliCommissioningError])
def test_a_refusal_is_shown_as_it_is_and_not_logged(kind: type[Exception]) -> None:
    with structlog.testing.capture_logs() as logs:
        assert failure(kind("Not allowed")) == "Not allowed"
    assert not logs


def test_an_error_of_the_plug_in_is_named_and_logged() -> None:
    error = KeyError("row")
    with structlog.testing.capture_logs() as logs:
        assert failure(error) == "The change could not be made: KeyError: 'row'"
    # The window shows the text, so the entry makes no message of its own.
    (entry,) = logs
    assert (entry["log_level"], entry["exc_info"]) == ("error", error)
    assert entry["shown"] == SHOWN_IN_WINDOW


def test_a_change_that_was_not_saved_keeps_its_text_and_is_logged() -> None:
    error = ProjectWriteError(WriteProblem.FULL, "The disk is full")
    with structlog.testing.capture_logs() as logs:
        assert failure(error) == "The disk is full"
    (entry,) = logs
    assert (entry["event"], entry["exc_info"]) == ("change not saved", error)
    assert entry["shown"] == SHOWN_IN_WINDOW
