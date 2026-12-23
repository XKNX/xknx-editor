"""What a panel keeps between frames belongs to the project it comes from: database ids start
again in every project, so an id kept over a switch would mean another element there.

The session is a number from the project service: another one after a project was opened or
closed, the same one after Save As, which goes on with the same project and the same ids."""

from __future__ import annotations

from collections.abc import Callable

# Gives the session of the open project.
GetSession = Callable[[], int]


def one_session() -> int:
    """The session where projects are never switched."""
    return 0


class SessionWatch:
    """Notices for a panel that another project was opened (the same one again counts too) or
    the project closed."""

    def __init__(self, get_session: GetSession) -> None:
        self._get_session = get_session
        self._seen = get_session()

    def switched(self) -> bool:
        """Whether the session changed since the last call."""
        session = self._get_session()
        if session == self._seen:
            return False
        self._seen = session
        return True
