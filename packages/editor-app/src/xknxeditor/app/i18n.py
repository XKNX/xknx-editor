"""Current language and gettext translations for all domains."""

import gettext
import threading
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

_current_locale: str = "en"
# A language this thread shows its texts in instead of the current one (see in_english).
_thread = threading.local()


def set_locale(locale: str) -> None:
    global _current_locale
    _current_locale = locale


def get_locale() -> str:
    return _current_locale


def shown_locale() -> str:
    """The language this thread shows its texts in now: the current one, but for in_locale."""
    return getattr(_thread, "locale", None) or _current_locale


@contextmanager
def in_english() -> Generator[None]:
    """The texts read inside in English (their msgids), in this thread only: e.g. to search
    settings by their English names as well."""
    with in_locale("en"):
        yield


@contextmanager
def in_locale(locale: str) -> Generator[None]:
    """Use a captured UI language on this thread while formatting a result."""
    before = getattr(_thread, "locale", None)
    _thread.locale = locale
    try:
        yield
    finally:
        _thread.locale = before


class Translator:
    """The texts of a domain in the current language: ``_(text)``, and
    ``_.plural(singular, plural, count)`` for a text with a count, in the form the language uses
    for ``count`` (gettext plural forms: some languages have one form, some three or four)."""

    def __init__(self, domain: str, locale_dir: Path) -> None:
        self._domain = domain
        self._locale_dir = locale_dir
        # Cache the translation object per locale. gettext.translation() runs gettext.find(), which
        # stats the filesystem for .mo files on every call; a panel's render() reads dozens of S.*
        # strings each frame, so without this cache the UI spends most of its time stat-ing locale
        # dirs. gettext itself caches the parsed catalog, but only after find() has already walked
        # the filesystem.
        self._cache: dict[str, gettext.NullTranslations] = {}

    def _translation(self) -> gettext.NullTranslations:
        locale = shown_locale()
        trans = self._cache.get(locale)
        if trans is None:
            trans = gettext.translation(
                self._domain, self._locale_dir, languages=[locale], fallback=True
            )
            self._cache[locale] = trans
        return trans

    def __call__(self, text: str) -> str:
        return self._translation().gettext(text)

    def plural(self, singular: str, plural: str, count: int) -> str:
        """``singular`` or ``plural`` (in English), or the language's form for ``count``."""
        return self._translation().ngettext(singular, plural, count)


def create_translator(domain: str, locale_dir: Path) -> Translator:
    return Translator(domain, locale_dir)
