"""Searches with the regular expressions of products, kept from running without an end.

Neither Python's ``re`` nor the script engine can stop a search that has begun, and both hold the
interpreter lock meanwhile, so that every thread of the program waits. How long a search takes
depends on the expression: most need a few steps per character, some twice as many with every
further character.

:func:`harmless_length` tells from the expression alone up to which length of the text a search
is certain to be short. Those searches, nearly all, just run. Any other one runs in a helper
process first (:func:`find`, :func:`scan`), which is ended when it takes longer than
:data:`TIME_LIMIT`. The process starts with the first such search and is kept for the next ones.
Where it cannot start, those searches are refused, and the next one tries to start it again.
"""

from __future__ import annotations

import contextlib
import faulthandler
import logging
import multiprocessing
import os
import re
import threading
import time
from collections.abc import Callable
from functools import lru_cache
from multiprocessing.connection import Connection
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from multiprocessing.context import SpawnProcess

logger = logging.getLogger(__name__)

# How long a search may take in the helper process, in seconds.
TIME_LIMIT = 2.0
# How long the helper process may take to start, in seconds.
_START_LIMIT = 15.0
# How often a wait looks whether it was cancelled, in seconds.
_POLL = 0.1
# How long a failed start is not tried again, in seconds.
_RETRY_AFTER = 30.0
# A scan returns what it has found after this time, in seconds.
_SCAN_SLICE = 0.1

# The steps of a search that always runs directly: some hundredths of a second.
_STEPS = 1_000_000
_LONGEST = 1 << 24
_DEEPEST = 50
_QUANTIFIER = re.compile(r"([*+?])|\{(?=[0-9,])([0-9]*)(?:(,)([0-9]*))?\}")
_GROUP = re.compile(r"\((?:\?(?:P?<[A-Za-z_]\w*>|<?[=!]|>|[aimsuL]*(?:-[ims]+)?:))?")


class SearchTooLong(Exception):
    """A search was stopped at :data:`TIME_LIMIT`."""


class SearchUnavailable(SearchTooLong):
    """A search was not run: the helper process that would limit it does not start."""


class SearchCancelled(Exception):
    """The caller did not want to wait for the search any longer."""


# ---- how long a search can take ------------------------------------------------------------


# The most ways a part of an expression can match at one place, by the length of the text.
type _Ways = Callable[[int], int]


class _Unknown(ValueError):
    """An expression :class:`_Parser` does not follow."""


def _one(_length: int) -> int:
    return 1


def _any_length(length: int) -> int:
    return length + 1


def _sequence(parts: list[_Ways]) -> _Ways:
    def ways(length: int) -> int:
        product = 1
        for part in parts:
            product *= part(length)
            if product > _STEPS:
                break
        return product

    return ways


def _choice(branches: list[_Ways]) -> _Ways:
    return lambda length: sum(branch(length) for branch in branches)


def _repeat(part: _Ways, least: int, most: int | None) -> _Ways:
    def ways(length: int) -> int:
        # A repetition that matches nothing ends the loop, once it ran as often as it has to.
        count = least + length + 1
        if most is not None:
            count = min(count, most)
        each = part(length)
        if each == 1:
            return count + 1
        total = power = 1
        for _ in range(count):
            power *= each
            total += power
            if total > _STEPS:
                break
        return total

    return ways


class _Parser:
    """Counts the ways through an expression, as Python and JavaScript write them. Where they
    differ it takes the reading with more ways, or gives up."""

    def __init__(self, source: str) -> None:
        self.source = source
        self.at = 0

    def run(self) -> _Ways:
        ways = self._choice(0)
        if self.at < len(self.source):
            raise _Unknown
        return ways

    def _choice(self, depth: int) -> _Ways:
        if depth > _DEEPEST:
            raise _Unknown
        branches = [self._sequence(depth)]
        while self.source.startswith("|", self.at):
            self.at += 1
            branches.append(self._sequence(depth))
        return branches[0] if len(branches) == 1 else _choice(branches)

    def _sequence(self, depth: int) -> _Ways:
        source = self.source
        parts: list[_Ways] = []
        while self.at < len(source) and source[self.at] not in "|)":
            part = self._atom(depth)
            while (found := _QUANTIFIER.match(source, self.at)) is not None:
                self.at = found.end()
                least, most = _bounds(found)
                part = _repeat(part, least, most)
                if source.startswith(("?", "+"), self.at):  # lazy, possessive
                    self.at += 1
            if part is not _one:
                parts.append(part)
        return _sequence(parts) if parts else _one

    def _atom(self, depth: int) -> _Ways:
        source = self.source
        char = source[self.at]
        if char == "(":
            return self._group(depth)
        if char == "[":
            self._skip_class()
            return _one
        if char == "\\":
            following = source[self.at + 1 : self.at + 2]
            self.at += 2
            # A reference to a group compares as many characters as the group has.
            return _any_length if following and following in "123456789k" else _one
        if char in "*+?":
            raise _Unknown
        self.at += 1
        return _one

    def _group(self, depth: int) -> _Ways:
        source = self.source
        reference = re.compile(r"\(\?P=\w+\)").match(source, self.at)
        if reference is not None:
            self.at = reference.end()
            return _any_length
        start = _GROUP.match(source, self.at)
        if start is None or source.startswith("?", start.end()):
            raise _Unknown
        self.at = start.end()
        ways = self._choice(depth + 1)
        if not source.startswith(")", self.at):
            raise _Unknown
        self.at += 1
        return ways

    def _skip_class(self) -> None:
        source = self.source
        self.at += 2 if source.startswith("[^", self.at) else 1
        # An empty class in JavaScript, a "]" in the class in Python.
        if source.startswith("]", self.at):
            raise _Unknown
        while self.at < len(source):
            char = source[self.at]
            self.at += 2 if char == "\\" else 1
            if char == "]":
                return
        raise _Unknown


def _bounds(quantifier: re.Match[str]) -> tuple[int, int | None]:
    """The least and most repetitions. The most are never 0: what one engine repeats no times
    may be text to the other (``{,0}``), and then the part before it counts."""
    sign, least, comma, most = quantifier.groups()
    if sign is not None:
        return {"*": (0, None), "+": (1, None), "?": (0, 1)}[sign]
    low = min(int(least or 0), _LONGEST)
    if comma is None:
        return low, max(low, 1)
    return low, min(max(int(most), 1), _LONGEST) if most else None


@lru_cache(maxsize=1024)
def harmless_length(expression: str) -> int:
    """The longest text a search with ``expression`` is certain to be short in; -1 when that is
    not known, or not even true for an empty text. ``expression`` is in the syntax of Python or JavaScript."""
    try:
        ways = _Parser(expression).run()
    except ValueError:  # also a number with too many digits
        return -1
    per_way = 1 + len(expression) // 256

    def is_short(length: int) -> bool:
        # A search may begin at every character.
        return ways(length) * (length + 1) * per_way <= _STEPS

    if not is_short(0):
        return -1
    low, high = 0, 1
    while high < _LONGEST and is_short(high):
        low, high = high, high * 2
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (middle, high) if is_short(middle) else (low, middle)
    return low


# ---- the helper process --------------------------------------------------------------------


# Runs the searches a script would run one after the other, and returns the positions they begin
# at: those are known to be short then.
_SCAN = """(function (q) {
  var re = new RegExp(q.source, q.flags), at = q.at, begins = [at], end = Date.now() + q.slice;
  re.lastIndex = at;
  for (;;) {
    var m = re.exec(q.text);
    if (m === null || !re.global || Date.now() >= end) return begins;
    if (m[0].length === 0) re.lastIndex = m.index + 1;
    begins.push(re.lastIndex);
  }
})(dukpy.q)"""


def _answer(kind: str, request: tuple[Any, ...], interpreter: list[Any]) -> Any:
    if kind == "find":
        expression, text = request
        return re.compile(expression).search(text) is not None
    if not interpreter:
        from .script.sandbox import interpreter_class

        interpreter.append(interpreter_class()())
    source, flags, text, at = request
    return interpreter[0].evaljs(
        _SCAN,
        q={
            "source": source,
            "flags": flags,
            "text": text,
            "at": at,
            "slice": _SCAN_SLICE * 1000,
        },
    )


def _serve(connection: Connection, limit: float) -> None:
    """Helper process: answer searches until the process that started it is gone."""
    interpreter: list[Any] = []
    with contextlib.suppress(EOFError, OSError), open(os.devnull, "w") as nowhere:
        connection.send(None)
        while True:
            kind, request = connection.recv()
            # Ends this process if the search goes on although nobody waits for it any more.
            faulthandler.dump_traceback_later(limit * 2 + 1, exit=True, file=nowhere)
            try:
                answer = True, _answer(kind, request, interpreter)
            except Exception as exc:
                answer = False, str(exc)
            faulthandler.cancel_dump_traceback_later()
            connection.send(answer)


class _Helper:
    """The helper process, started when it is needed and again after it was ended."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._process: SpawnProcess | None = None
        self._connection: Connection | None = None
        self._retry_at = 0.0

    def ask(
        self,
        kind: str,
        request: tuple[Any, ...],
        cancelled: Callable[[], bool] | None = None,
    ) -> tuple[bool, Any]:
        """Whether the search ran, and its result or error.

        Raises :class:`SearchTooLong` or :class:`SearchCancelled`."""
        with self._lock:
            connection = self._start()
            done = False
            try:
                connection.send((kind, request))
                end = time.monotonic() + TIME_LIMIT
                while not connection.poll(max(0.0, min(_POLL, end - time.monotonic()))):
                    if cancelled is not None and cancelled():
                        raise SearchCancelled
                    if time.monotonic() >= end:
                        raise SearchTooLong
                answer = connection.recv()
                done = True
                return answer
            except (EOFError, OSError) as exc:
                # The search ended the process, as it would have ended the editor.
                raise SearchTooLong from exc
            finally:
                if not done:
                    self._stop()

    def stop(self) -> None:
        with self._lock:
            self._stop()

    def _start(self) -> Connection:
        if (
            self._connection is not None
            and self._process is not None
            and self._process.is_alive()
        ):
            return self._connection
        self._stop()
        if time.monotonic() < self._retry_at:
            raise SearchUnavailable
        try:
            context = multiprocessing.get_context("spawn")
            ours, theirs = context.Pipe()
            self._connection = ours
            process = context.Process(
                target=_serve,
                args=(theirs, TIME_LIMIT),
                name="regex-guard",
                daemon=True,
            )
            process.start()
            self._process = process
            theirs.close()
            if not ours.poll(_START_LIMIT):
                raise TimeoutError("no answer")
            ours.recv()
        except (AssertionError, EOFError, OSError, RuntimeError, ValueError) as exc:
            logger.warning("the process for searches of products fails: %s", exc)
            self._retry_at = time.monotonic() + _RETRY_AFTER
            self._stop()
            raise SearchUnavailable from exc
        return ours

    def _stop(self) -> None:
        process, connection = self._process, self._connection
        self._process = self._connection = None
        if connection is not None:
            connection.close()
        if process is not None:
            process.kill()
            process.join(_START_LIMIT)


_helper = _Helper()


def find(expression: str, text: str) -> bool:
    """Whether Python's ``re`` finds ``expression`` in ``text``.

    Raises :class:`SearchTooLong`."""
    if len(text) <= harmless_length(expression):
        return re.search(expression, text) is not None
    ran, result = _helper.ask("find", (expression, text))
    if not ran:  # such as too little memory
        raise SearchTooLong(result)
    return result


def scan(
    source: str,
    flags: str,
    text: str,
    at: int,
    cancelled: Callable[[], bool] | None = None,
) -> list[int]:
    """Where searches of a script for the JavaScript expression ``source`` in ``text`` may begin
    because they are short: ``at``, and with the flag ``g`` the places that follow from it.

    Raises :class:`SearchTooLong`, or :class:`SearchCancelled` when ``cancelled`` says so."""
    ran, begins = _helper.ask("scan", (source, flags, text, at), cancelled)
    if not ran:
        raise SearchTooLong(begins)
    return begins
