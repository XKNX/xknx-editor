"""The code pages offered for selection (of a project, and of a table that is not Unicode), their
names, and the one assumed for such a table."""

from __future__ import annotations

from xknxeditor.app.i18n import get_locale
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.prod.parser_v2.text_encoding import (
    ANSI_CODE_PAGES,
    DEFAULT_ANSI,
    PROJECT_CODE_PAGES,
    ansi_code_page,
    known_ansi_code_page,
    system_code_page,
)

__all__ = [
    "ANSI_CODE_PAGES",
    "PROJECT_CODE_PAGES",
    "ansi_code_page_text",
    "assumed_code_page",
    "checked_code_page",
    "code_page_text",
]


def assumed_code_page() -> str:
    """The code page a table that is not Unicode most likely has: the one of the system language.
    When that is the Western European one, which is also what a system without a language gives,
    the one of the editor's language."""
    system = system_code_page()
    return ansi_code_page(get_locale()) if system == DEFAULT_ANSI else system


def checked_code_page(name: str) -> str:
    """The code page ``name`` as one of :data:`ANSI_CODE_PAGES`. Raises ``ValueError`` for
    another."""
    code_page = known_ansi_code_page(name)
    if code_page is None:
        raise ValueError(
            f"unknown encoding {name!r}; use one of {', '.join(ANSI_CODE_PAGES)}, or none for a "
            "Unicode file, which is recognized"
        )
    return code_page


def ansi_code_page_text(code_page: str) -> str:
    """The name of one of :data:`ANSI_CODE_PAGES`."""
    return {
        "cp1250": S.CODE_PAGE_WINDOWS_1250,
        "cp1251": S.CODE_PAGE_WINDOWS_1251,
        "cp1252": S.CODE_PAGE_WINDOWS_1252,
        "cp1253": S.CODE_PAGE_WINDOWS_1253,
        "cp1254": S.CODE_PAGE_WINDOWS_1254,
        "cp1255": S.CODE_PAGE_WINDOWS_1255,
        "cp1256": S.CODE_PAGE_WINDOWS_1256,
        "cp1257": S.CODE_PAGE_WINDOWS_1257,
        "cp1258": S.CODE_PAGE_WINDOWS_1258,
        "cp874": S.CODE_PAGE_WINDOWS_874,
        "cp932": S.CODE_PAGE_WINDOWS_932,
        "cp936": S.CODE_PAGE_WINDOWS_936,
        "cp949": S.CODE_PAGE_WINDOWS_949,
        "cp950": S.CODE_PAGE_WINDOWS_950,
    }[code_page]


def code_page_text(code_page: str | None) -> str:
    """The name of a project ``CodePage``; ``None`` is the system language. A value that is valid
    in a project file but not offered for selection (``us-ascii``, ``utf-8``) shows as it is."""
    names = {
        None: S.CODE_PAGE_SYSTEM,
        "iso-8859-1": S.CODE_PAGE_ISO_8859_1,
        "iso-8859-2": S.CODE_PAGE_ISO_8859_2,
        "iso-8859-3": S.CODE_PAGE_ISO_8859_3,
        "iso-8859-4": S.CODE_PAGE_ISO_8859_4,
        "iso-8859-5": S.CODE_PAGE_ISO_8859_5,
        "iso-8859-6": S.CODE_PAGE_ISO_8859_6,
        "iso-8859-7": S.CODE_PAGE_ISO_8859_7,
        "iso-8859-8": S.CODE_PAGE_ISO_8859_8,
        "iso-8859-9": S.CODE_PAGE_ISO_8859_9,
        "iso-8859-10": S.CODE_PAGE_ISO_8859_10,
        "iso-8859-13": S.CODE_PAGE_ISO_8859_13,
        "iso-8859-15": S.CODE_PAGE_ISO_8859_15,
    }
    return names.get(code_page) or (code_page or "").upper()
