"""What was sent from the command bar of the Group Monitor, for the Up and Down keys. It is kept
only while the editor runs and only for the open project."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from editor_gui.widgets.dpt_value import KeptValue

# How many sent commands are kept.
LIMIT = 50


@dataclass(frozen=True)
class Command:
    """What the command bar held: the address as text and its 16 bits (None: no group address),
    the data point type counting for it, and the value entered for that type."""

    text: str
    raw: int | None
    token: str | None = None
    value: KeptValue | None = None

    def same(self, other: Command) -> bool:
        """Whether both are the same address (however it is written), type and value."""
        if (self.raw, self.token) != (other.raw, other.token):
            return False
        if self.raw is None and self.text != other.text:
            return False
        if self.value is None or other.value is None:
            return self.value is other.value
        return self.value.same(other.value)


class CommandHistory:
    """The commands sent last, and the place in them the keys went to."""

    def __init__(self) -> None:
        self._sent: deque[Command] = deque(maxlen=LIMIT)
        self.clear()

    def clear(self) -> None:
        self._sent.clear()
        self._leave()

    def _leave(self) -> None:
        # None: not in the list, the command bar holds what the user entered.
        self._place: int | None = None
        # What was entered but not sent, for the way back.
        self._unsent: Command | None = None
        # What the command bar held after the last step.
        self._shown: Command | None = None

    def sent(self, command: Command) -> None:
        """Remember ``command``; the same one twice in a row counts once."""
        if not self._sent or not self._sent[-1].same(command):
            self._sent.append(command)
        self._leave()

    def step(self, older: bool, entered: Command) -> Command | None:
        """The command to show for Up (``older``) or Down, None when there is none. ``entered`` is
        what the command bar holds now: changed since the last step, it is what Down after the
        newest one brings back."""
        if self._place is None or self._shown is None or not self._shown.same(entered):
            self._unsent = entered
        place = self._place
        if place is None:
            place = len(self._sent)
            # What was just sent is still in the command bar: Up goes to the one before.
            if older and self._sent and self._sent[-1].same(entered):
                place -= 1
        place += -1 if older else 1
        if place < 0 or place > len(self._sent):
            return None
        if place == len(self._sent):
            unsent = self._unsent
            self._leave()
            return unsent
        self._place = place
        return self._sent[place]

    def shown(self, command: Command) -> None:
        """What the command bar holds now that it shows the command of :meth:`step`: another one
        when the type of the address changed since."""
        self._shown = command
