import re

_MINOR_WORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "as",
        "at",
        "but",
        "by",
        "for",
        "from",
        "in",
        "into",
        "nor",
        "of",
        "on",
        "or",
        "per",
        "the",
        "to",
        "via",
        "vs",
        "with",
    ]
)


def title_case(text: str) -> str:
    """``text`` as a title: major words capitalized, short minor words lower case except
    first; ``SceneNumber`` is split into words, abbreviations (``DHW``) are kept."""
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text).split()
    result: list[str] = []
    for index, word in enumerate(words):
        if any(c.isupper() for c in word) or (index and word.lower() in _MINOR_WORDS):
            result.append(word)
        else:
            result.append(word[:1].upper() + word[1:])
    return " ".join(result)
