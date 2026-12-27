"""The words of a filter: each has to be somewhere in a row, in any order and any case."""

import pytest

from xknxeditor.app.word_search import (
    has_words,
    matches,
    missing_words,
    search_text,
    search_words,
)


@pytest.mark.parametrize(
    ("query", "found"),
    [
        ("", True),
        ("  ", True),
        ("kitchen light", True),
        ("LIGHT kit", True),
        (" light\tkitchen ", True),
        ("strasse", True),
        ("STRAßE light", True),
        ("kitchen garage", False),
        # Not across the end of one text and the start of the next one.
        ("ceilingkitchen", False),
    ],
)
def test_every_word_is_in_one_of_the_texts(query: str, found: bool) -> None:
    texts = ("Light Ceiling", "Kitchen", "", "Straße 1")
    assert matches(query, texts) is found
    assert has_words(search_words(query), search_text(texts)) is found


def test_what_a_group_lacks_is_left_for_what_is_in_it() -> None:
    words = search_words("Light kitchen CEILING")
    assert missing_words(words, search_text(("Kitchen", ""))) == ("light", "ceiling")
    assert missing_words(words, search_text(())) == words
    assert missing_words((), search_text(("Kitchen",))) == ()
