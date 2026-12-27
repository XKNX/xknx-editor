"""What a canceled bus operation, or one that failed, may have left behind."""

from __future__ import annotations


class CanceledWithHint(Exception):
    """A bus operation was canceled and could not tidy up: ``str()`` tells the user what may be
    left and what helps. Raised instead of the cancellation, which cannot carry a text."""


def gira_lock_hint(error: BaseException) -> str:
    """The sentence to add to ``error`` when it left a line of a Gira DALI gateway possibly
    locked, else ""."""
    from xknxeditor.app.plugins.project.messages import S
    from xknxeditor.dali.gira import line_may_be_locked

    return S.GIRA_DALI_MAY_BE_LOCKED if line_may_be_locked(error) else ""
