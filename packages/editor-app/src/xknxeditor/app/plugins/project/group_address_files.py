"""Importing group address files: what an import gave, the headings of a table in every language of
the editor, and why a table could not be read, in the language of the window."""

from __future__ import annotations

import functools
import xml.etree.ElementTree as ET
from collections.abc import Generator
from contextlib import contextmanager
from typing import TYPE_CHECKING, NamedTuple

from xknxeditor.app.i18n import in_locale
from xknxeditor.app.languages import LANGUAGES
from xknxeditor.app.plugins.project.code_page import ANSI_CODE_PAGES
from xknxeditor.app.plugins.project.messages import S

if TYPE_CHECKING:
    from xknxeditor.app.plugins.health.type_sizes import SizeMismatch
    from xknxeditor.proj.core.ga_export import CsvColumn, CsvHeadings

# The longest text of a cell a message quotes.
_VALUE_LENGTH = 60


class GroupAddressFileError(ValueError):
    """A table that could not be read. ``code_page`` is the one it was read with when it is not
    Unicode: with another one it may be readable."""

    def __init__(self, message: str, encoding: str | None) -> None:
        super().__init__(message)
        self.code_page = code_page_of(encoding)


def code_page_of(encoding: str | None) -> str | None:
    """The code page in the ``encoding`` a group address file was read with; ``None`` for a
    Unicode file, which names its encoding or can be told by its content."""
    return encoding if encoding in ANSI_CODE_PAGES else None


class Renamed(NamedTuple):
    """A group or group address of the project that an import gave the name of the file.
    ``address`` is its number as shown ("1", "1/0", "1/0/1"), or the first and last address of a
    group without one (free style)."""

    id: int
    address: str
    old_name: str
    new_name: str


class GroupAddressImport(NamedTuple):
    """What an import into the open project gave: three counts, the addresses left out because they
    are not valid, the addresses that are in the file more than once, the headings of the columns
    not taken over (``#5`` for the fifth column when it has none), the texts that are no
    datapoint type, the addresses left out because of a stray quotation mark, how many groups
    that were in the project got another description, and the group objects that do not fit a
    datapoint type the file changed. ``encoding`` is the one a CSV was read with and ``sample`` a
    name that shows whether it is right (see ``GaExport``). ``groups_renamed`` and
    ``addresses_renamed`` are those that were in the project and got another name."""

    added: int
    updated: int
    skipped: int
    invalid: list[str]
    repeated: list[str]
    left_out_columns: list[str]
    unknown_types: list[str]
    swallowed: list[str]
    groups_described: int
    size_mismatches: list[SizeMismatch]
    encoding: str | None
    sample: str | None
    groups_renamed: list[Renamed]
    addresses_renamed: list[Renamed]


def _texts() -> dict[CsvColumn, tuple[str, ...]]:
    """The words for each column a header line can name, in the current language."""
    return {
        "name": (S.GA_CSV_NAME,),
        "address": (S.GA_ADDRESS, S.PANEL_GROUP_ADDRESS),
        "description": (S.GA_CSV_DESCRIPTION,),
        "datapoint_type": (S.GA_DATA_TYPE, S.ML_COL_DPT),
    }


@functools.cache
def csv_headings() -> CsvHeadings:
    """The words for each column in all languages: a file may come from somebody else."""
    words: dict[CsvColumn, set[str]] = {}
    for language in LANGUAGES:
        with in_locale(language.code):
            for column, texts in _texts().items():
                words.setdefault(column, set()).update(texts)
    return words


def _column_names() -> dict[CsvColumn, str]:
    """The columns of a file read by position, in their order, in the current language."""
    return {
        "name": S.GA_CSV_NAME,
        "address": S.GA_ADDRESS,
        "central": S.GA_CENTRAL,
        "unfiltered": S.GA_UNFILTERED,
        "description": S.GA_CSV_DESCRIPTION,
        "datapoint_type": S.GA_DATA_TYPE,
        "security": S.GA_SECURITY,
    }


@contextmanager
def explaining_csv() -> Generator[None]:
    """Around reading a group address file: the ``ValueError`` for a CSV with other columns names
    the expected ones, and a damaged XML raises one too."""
    from xknxeditor.proj.core.ga_export import GaCsvMisfit, GaCsvNoAddresses

    try:
        yield
    except ET.ParseError as exc:
        raise ValueError(str(exc)) from exc
    except GaCsvNoAddresses as exc:
        raise GroupAddressFileError(
            S.GA_IMPORT_NO_ADDRESSES.format(
                name=S.GA_CSV_NAME,
                address=S.GA_ADDRESS,
                description=S.GA_CSV_DESCRIPTION,
                data_type=S.GA_DATA_TYPE,
            ),
            exc.encoding,
        ) from exc
    except GaCsvMisfit as exc:
        names = _column_names()
        value = exc.value
        if len(value) > _VALUE_LENGTH:
            value = value[: _VALUE_LENGTH - 1] + "…"
        raise GroupAddressFileError(
            S.GA_IMPORT_MISFIT.format(
                value=value,
                column=names[exc.column],
                columns=", ".join(names.values()),
            ),
            exc.encoding,
        ) from exc
