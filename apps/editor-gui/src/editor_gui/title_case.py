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


def field_title(name: str) -> str:
    """A field name of xknx (``step_code``) as a label (``Step Code``)."""
    return title_case(name.replace("_", " ").strip())


def value_text(text: str) -> str:
    """A value or option text starting upper case (``not accepted`` -> ``Not accepted``);
    the rest is kept as it is."""
    text = text.strip()
    return text[:1].upper() + text[1:]


def option_text(name: str) -> str:
    """An option value of xknx (``no_day``) as shown (``No day``)."""
    return value_text(name.replace("_", " "))
