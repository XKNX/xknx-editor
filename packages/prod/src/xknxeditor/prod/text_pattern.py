"""The ``Pattern`` of a text parameter: a .NET regular expression, checked like ``Regex.IsMatch``.

A value matches when the expression matches anywhere in it (anchors in the pattern decide the
rest). The expression is translated to Python's ``re`` once per pattern:

- ``\\z`` (end of the text) is ``\\Z``; ``\\Z`` (end, or before a final line break) is a look-ahead;
  ``\\G`` (where the match began: the start of the text for ``IsMatch``) is ``\\A``.
- ``\\e`` and ``\\cX`` are the characters they name.
- ``(?<name>…)`` and ``(?'name'…)`` are named groups; ``\\k<name>`` and ``\\k'name'`` refer to them.
- ``\\p{…}`` and ``\\P{…}`` take a Unicode general category (``L``, ``Lu``, ``Nd``, …), from the
  characters a .NET string holds (UTF-16 code units).
- Options inside the expression (``(?i)``, ``(?-i)``, ``(?n)``) apply to the rest of their
  group, all of its alternatives; ``n`` (explicit capture) changes no match and is left out.
  Comments (``(?#…)``, and ``#`` to the end of the line with option ``x``) are kept as they are.
- ``{,n}`` is the literal text, as in .NET; so are ``[``, ``&``, ``|`` and ``~`` in a character class.

An expression this cannot translate (a Unicode block, character class subtraction, a balancing
group) or that does not compile is not checked: every value matches. Neither is one whose search
takes too long (see :mod:`~xknxeditor.prod.regex_guard`), from the first such value on.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from functools import cache, lru_cache

from .regex_guard import SearchTooLong, SearchUnavailable, find, harmless_length

logger = logging.getLogger(__name__)

# The general categories .NET knows, and the one-letter groups of them.
_CATEGORIES = frozenset(
    re.findall("..", "LuLlLtLmLoMnMcMeNdNlNoZsZlZpCcCfCsCoCnPcPdPsPePiPfPoSmScSkSo")
)
_GROUPS = frozenset("LMNZCPS")
# The patterns not checked any more because a search took too long.
_TOO_SLOW: set[str] = set()
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[0-9]+")


class _Unsupported(ValueError):
    """A construct without an equivalent in Python's ``re``."""


def is_match(pattern: str, value: str) -> bool:
    """Whether ``value`` matches the text pattern ``pattern`` as ``Regex.IsMatch`` checks it.

    A pattern that cannot be translated or compiled lets every value through, and so does one
    whose search takes too long or cannot be limited."""
    compiled = compile_pattern(pattern)
    if compiled is None or pattern in _TOO_SLOW:
        return True
    if len(value) <= harmless_length(compiled.pattern):
        return compiled.search(value) is not None
    try:
        return _find(compiled.pattern, value)
    except SearchUnavailable:
        return True
    except SearchTooLong:
        logger.warning("text pattern %r not checked: it takes too long", pattern)
        _TOO_SLOW.add(pattern)
        return True


@lru_cache(maxsize=4096)
def _find(expression: str, value: str) -> bool:
    return find(expression, value)


@lru_cache(maxsize=1024)
def compile_pattern(pattern: str) -> re.Pattern[str] | None:
    """The .NET expression ``pattern`` compiled for Python, or ``None`` when it can't be."""
    try:
        return re.compile(translate(pattern))
    except (_Unsupported, re.error) as exc:
        logger.warning("text pattern %r not checked: %s", pattern, exc)
        return None


def translate(pattern: str) -> str:
    """The .NET expression ``pattern`` in Python's ``re`` syntax.

    Raises ``ValueError`` for a construct ``re`` has no equivalent of."""
    return _Translator(pattern).run()


class _Translator:
    def __init__(self, pattern: str) -> None:
        self.source = pattern
        self.at = 0
        self.out: list[str] = []
        # Per open group (the outermost is the whole expression): the scoped option groups
        # opened inside it, which close with it and are closed and opened again around a "|".
        self.scoped: list[list[str]] = [[]]
        # Per open group: whether white space and "#" comments are ignored (option x).
        self.extended: list[bool] = [False]

    def run(self) -> str:
        source = self.source
        while self.at < len(source):
            char = source[self.at]
            if char == "\\":
                self.out.append(self._escape(in_class=False))
            elif char == "[":
                self.out.append(self._class())
            elif char == "(":
                self._open()
            elif char == ")":
                self._close()
            elif char == "|":
                # The options set before it apply to the next alternative too.
                opened = self.scoped[-1]
                self.out.append(self._closing(len(opened)) + "|" + "".join(opened))
                self.at += 1
            elif char == "#" and self.extended[-1]:
                end = source.find("\n", self.at)
                end = len(source) if end < 0 else end
                self.out.append(source[self.at : end])
                self.at = end
            elif char == "{" and re.match(r"\{,\d*\}", source[self.at :]):
                self.out.append("\\{")
                self.at += 1
            else:
                self.out.append(char)
                self.at += 1
        if len(self.scoped) != 1:
            raise _Unsupported("unbalanced parenthesis")
        self.out.append(self._closing(len(self.scoped[0])))
        return "".join(self.out)

    def _closing(self, count: int) -> str:
        """``count`` closing parentheses, on a new line when a comment may run up to here."""
        if not count:
            return ""
        return ("\n" if self.extended[-1] else "") + ")" * count

    def _escape(self, *, in_class: bool) -> str:
        source = self.source
        if self.at + 1 >= len(source):
            raise _Unsupported("pattern ends with a backslash")
        char = source[self.at + 1]
        self.at += 2
        if char in "pP":
            body = _category(self._braced())
            if in_class:
                if char == "P":
                    raise _Unsupported("\\P{…} inside a character class")
                return body
            return f"[{'^' if char == 'P' else ''}{body}]"
        if char == "e":
            return "\\x1b"
        if char == "c":
            if self.at >= len(source) or not source[self.at].isascii():
                raise _Unsupported("incomplete \\c escape")
            control = ord(source[self.at].upper()) - 64
            self.at += 1
            if not 0 <= control < 32:
                raise _Unsupported("invalid \\c escape")
            return f"\\x{control:02x}"
        if in_class:
            return "\\" + char
        if char == "z":
            return "\\Z"
        if char == "Z":
            return "(?=\\n?\\Z)"
        if char == "G":
            return "\\A"
        if char == "k":
            return f"(?P={self._group_name()})"
        return "\\" + char

    def _braced(self) -> str:
        match = re.match(r"\{([^}]*)\}", self.source[self.at :])
        if match is None:
            raise _Unsupported("\\p without {name}")
        self.at += match.end()
        return match[1]

    def _group_name(self) -> str:
        source = self.source
        if self.at >= len(source) or source[self.at] not in "<'":
            raise _Unsupported("\\k without a group name")
        end = source.find(">" if source[self.at] == "<" else "'", self.at + 1)
        name = source[self.at + 1 : end] if end > 0 else ""
        if _NAME.fullmatch(name) is None:
            raise _Unsupported(f"invalid group name {name!r}")
        self.at = end + 1
        return name

    def _class(self) -> str:
        source = self.source
        parts = ["["]
        self.at += 1
        if source.startswith("^", self.at):
            parts.append("^")
            self.at += 1
        first = True
        while self.at < len(source):
            char = source[self.at]
            if char == "]" and not first:
                self.at += 1
                parts.append("]")
                return "".join(parts)
            if char == "\\":
                parts.append(self._escape(in_class=True))
            elif char == "-" and source.startswith("[", self.at + 1):
                raise _Unsupported("character class subtraction")
            elif char in "[&~|":
                # Literal in .NET; Python reserves doubled ones for set operations.
                parts.append("\\" + char)
                self.at += 1
            else:
                parts.append(char)
                self.at += 1
            first = False
        raise _Unsupported("unterminated character class")

    def _open(self) -> None:
        source = self.source
        rest = source[self.at :]
        if rest.startswith("(?#"):
            end = source.find(")", self.at)
            if end < 0:
                raise _Unsupported("unterminated comment")
            self.out.append(source[self.at : end + 1])
            self.at = end + 1
            return
        options = re.match(r"\(\?([imnsx]*)(?:-([imnsx]*))?([:)])", rest)
        if options is not None and (options[1] or options[2] is not None):
            on = options[1].replace("n", "")
            off = (options[2] or "").replace("n", "")
            flags = on + (f"-{off}" if off else "")
            extended = "x" in on or (self.extended[-1] and "x" not in off)
            self.at += options.end()
            if options[3] == ":":
                self.out.append(f"(?{flags}:" if flags else "(?:")
                self._push(extended)
            elif flags:
                # Applies to the rest of the enclosing group.
                self.out.append(f"(?{flags}:")
                self.scoped[-1].append(f"(?{flags}:")
                self.extended[-1] = extended
            return
        named = re.match(r"\(\?(?:<([^>=!]*)>|'([^']*)')", rest)
        if named is not None:
            name = named[1] if named[1] is not None else named[2]
            if _NAME.fullmatch(name) is None:
                raise _Unsupported(f"group name {name!r} (balancing groups)")
            if name.isdigit():
                self.out.append("(")
            else:
                self.out.append(f"(?P<{name}>")
            self.at += named.end()
            self._push(self.extended[-1])
            return
        self.out.append("(")
        self.at += 1
        self._push(self.extended[-1])

    def _push(self, extended: bool) -> None:
        self.scoped.append([])
        self.extended.append(extended)

    def _close(self) -> None:
        if len(self.scoped) == 1:
            raise _Unsupported("unbalanced parenthesis")
        self.out.append(self._closing(len(self.scoped.pop())) + ")")
        self.extended.pop()
        self.at += 1


@cache
def _category(name: str) -> str:
    """The characters of the Unicode general category ``name`` as character class ranges."""
    if name in _GROUPS:
        wanted = {category for category in _CATEGORIES if category[0] == name}
    elif name in _CATEGORIES:
        wanted = {name}
    else:
        raise _Unsupported(f"unknown Unicode category or block {name!r}")
    ranges: list[str] = []
    start = -1
    # A .NET string holds UTF-16 code units: the BMP, with surrogates as their own category.
    for code in range(0x10001):
        inside = code <= 0xFFFF and unicodedata.category(chr(code)) in wanted
        if inside and start < 0:
            start = code
        elif not inside and start >= 0:
            end = code - 1
            ranges.append(
                f"\\u{start:04x}" if start == end else f"\\u{start:04x}-\\u{end:04x}"
            )
            start = -1
    if not ranges:
        raise _Unsupported(f"empty Unicode category {name!r}")
    return "".join(ranges)
