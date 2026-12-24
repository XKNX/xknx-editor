"""How the filters of trees and tables find a row: each word of the filter has to be somewhere in
it, in any order and ignoring case. In a tree the groups the row is in count too: they take the
words found in them (:func:`missing_words`), and the rows below need only the rest."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

# The words of a filter, from :func:`search_words`; empty while nothing is searched.
type Words = tuple[str, ...]


def search_words(query: str) -> Words:
    return tuple(query.casefold().split())


def search_text(texts: Iterable[str]) -> str:
    """The ``texts`` of a row as :func:`has_words` and :func:`missing_words` take them. A line
    break, which no word has, stands between them, so none is found across two of them."""
    return "\n".join(texts).casefold()


def missing_words(words: Words, text: str) -> Words:
    """The ``words`` that are not in ``text`` (from :func:`search_text`)."""
    return tuple([word for word in words if word not in text])


def has_words(words: Words, text: str) -> bool:
    """Whether every one of ``words`` is in ``text`` (from :func:`search_text`)."""
    for word in words:  # noqa: SIM110 - a loop is faster, for thousands of rows
        if word not in text:
            return False
    return True


def matches(query: str, texts: Sequence[str]) -> bool:
    """Whether every word of ``query`` is in one of ``texts`` (ignoring case)."""
    return has_words(search_words(query), search_text(texts))
