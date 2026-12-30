"""The keys the monitors show KNX Data Secure group telegrams with, with or without a connection."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping


class GroupKeys:
    """The group keys (raw group address -> key) of the open project, else of the loaded keyring.

    Telegrams are decoded on any thread, so what they are decoded with is a finished copy that is
    only exchanged as a whole. It is read where the project may be read (:meth:`refresh`)."""

    def __init__(
        self,
        stamp: Callable[[], object | None],
        read: Callable[[], Mapping[int, bytes] | None],
    ) -> None:
        """``read`` gives the keys. ``stamp`` is another one whenever they can have changed. Both
        give None while the keys cannot be read now."""
        self._stamp = stamp
        self._read = read
        self._seen: object | None = None
        self._lock = threading.Lock()
        self._keys: Mapping[int, bytes] = {}
        self._version = 0

    @property
    def version(self) -> int:
        """Grows with every change of the keys. Once a new one is seen, so are its keys."""
        return self._version

    def current(self) -> Mapping[int, bytes]:
        return self._keys

    def refresh(self) -> None:
        """Take over what has changed. Call on the main thread; cheap while nothing has."""
        stamp = self._stamp()
        if stamp is None or stamp == self._seen:
            return
        # Before it is read: what cannot be read is not tried again in every frame.
        self._seen = stamp
        keys = self._read()
        if keys is None:
            self._seen = None
            return
        self.use(keys)

    def use(self, keys: Mapping[int, bytes]) -> None:
        """Decode with a copy of ``keys`` from now on."""
        with self._lock:
            if keys == self._keys:
                return
            self._keys = dict(keys)
            # After the keys (see version).
            self._version += 1

    def forget(self) -> None:
        """Decode with none until the next :meth:`refresh`, e.g. while their project closes."""
        self._seen = None
        self.use({})
