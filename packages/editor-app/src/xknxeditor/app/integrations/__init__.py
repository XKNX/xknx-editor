"""Programs the editor works with."""

from typing import ClassVar


class Integration:
    """An integration called on the main thread."""

    name: ClassVar[str]
    label: ClassVar[str]

    def poll(self) -> None:
        """Called once per frame."""

    def uses(self) -> frozenset[int]:
        """Raw group addresses in use. Return the same set until it changes."""
        return frozenset()

    def senders(self) -> frozenset[int]:
        """Raw group addresses the integration sends to."""
        return frozenset()
