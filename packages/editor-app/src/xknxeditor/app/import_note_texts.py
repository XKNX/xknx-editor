"""What the import-loss notes of a project (see :mod:`xknxeditor.proj.core.import_notes`) say to the
user: in the window after an import or export, and in the results of the MCP tools."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from xknxeditor.app.messages import S
from xknxeditor.proj.core import import_notes
from xknxeditor.proj.core.import_counts import CountDifference
from xknxeditor.proj.core.import_notes import ImportLoss


def note_text(note: ImportLoss) -> str:
    """Localized, human-readable line for one import-loss note (code -> message)."""
    # Their detail is part of the sentence.
    if note.code == import_notes.NEWER_PROJECT_SCHEMA:
        return S.IMPORT_NOTE_NEWER_PROJECT_SCHEMA.format(
            version=note.detail, supported=import_notes.NEWEST_SCHEMA
        )
    if note.code == import_notes.NEWER_PRODUCT_SCHEMA:
        return S.IMPORT_NOTE_NEWER_PRODUCT_SCHEMA.format(version=note.detail)
    if note.code == import_notes.SKIPPED_INSTALLATIONS:
        return S.IMPORT_NOTE_SKIPPED_INSTALLATIONS(note.count).format(
            count=note.count, files=note.detail
        )
    if note.code == import_notes.SKIPPED_DEVICES:
        return S.IMPORT_NOTE_SKIPPED_DEVICES(note.count).format(
            count=note.count, devices=note.detail
        )
    if note.code == import_notes.INCOMPLETE_DEVICES:
        return S.IMPORT_NOTE_INCOMPLETE_DEVICES(note.count).format(
            count=note.count, devices=note.detail
        )
    if note.code == import_notes.UNREADABLE_PRODUCTS:
        return S.IMPORT_NOTE_UNREADABLE_PRODUCTS(note.count).format(
            count=note.count, products=note.detail
        )
    if note.code == import_notes.MISSING_FUNCTION_ADDRESSES:
        return S.IMPORT_NOTE_MISSING_FUNCTION_ADDRESSES(note.count).format(
            count=note.count, functions=note.detail
        )
    if note.code == import_notes.UNKNOWN_SPACE_TYPES:
        return S.IMPORT_NOTE_UNKNOWN_SPACE_TYPES(note.count).format(
            count=note.count, parts=note.detail
        )
    if note.code == import_notes.MISSING_LINK_ADDRESSES:
        return S.IMPORT_NOTE_MISSING_LINK_ADDRESSES(note.count).format(
            count=note.count, objects=_first_ones(note)
        )
    if note.code == import_notes.DAMAGED_PRODUCT_FILES:
        return S.IMPORT_NOTE_DAMAGED_PRODUCT_FILES(note.count).format(
            count=note.count, files=_first_ones(note)
        )
    if note.code == import_notes.UNUSABLE_CERTIFICATES:
        return S.IMPORT_NOTE_UNUSABLE_CERTIFICATES(note.count).format(
            count=note.count, serials=note.detail
        )
    if (
        note.code == import_notes.DIFFERENT_COUNTS
        and (difference := CountDifference.parse(note.detail)) is not None
    ):
        return S.IMPORT_NOTE_DIFFERENT_COUNTS.format(
            kind=S.IMPORT_NOTE_COUNTED_KINDS.get(difference.kind, difference.kind),
            in_file=difference.in_file,
            stored=difference.stored,
        )
    template = {
        import_notes.MULTIPLE_INSTALLATIONS: S.IMPORT_NOTE_MULTIPLE_INSTALLATIONS,
        import_notes.UNASSIGNED_DEVICES: S.IMPORT_NOTE_UNASSIGNED_DEVICES,
        import_notes.COM_OBJECT_TEXT_OVERRIDES: S.IMPORT_NOTE_COM_OBJECT_TEXT_OVERRIDES,
        import_notes.IP_CONFIG: S.IMPORT_NOTE_IP_CONFIG,
        import_notes.MULTI_SEGMENT: S.IMPORT_NOTE_MULTI_SEGMENT,
        import_notes.DROPPED_DUPLICATE_LINES: S.IMPORT_NOTE_DROPPED_DUPLICATE_LINES,
    }.get(note.code)
    if template is None:
        # Unknown code (forward-compat): fall back to the raw code + count so nothing is hidden.
        return f"{note.code} ({note.count})"
    text = template(note.count).format(count=note.count)
    if note.detail:
        return f"{text} {S.IMPORT_NOTE_EXAMPLES.format(examples=note.detail)}"
    return text


def _first_ones(note: ImportLoss) -> str:
    """What the detail of ``note`` names, and how many more there are."""
    if not note.more:
        return note.detail
    return S.IMPORT_NOTE_AND_MORE(note.more).format(items=note.detail, count=note.more)


def _data_missing(notes: Sequence[ImportLoss]) -> bool:
    return any(note.code in import_notes.MISSING_DATA for note in notes)


def notes_title(notes: Sequence[ImportLoss]) -> str:
    """The title of the window with ``notes``."""
    return (
        S.IMPORT_NOTES_TITLE_MISSING if _data_missing(notes) else S.IMPORT_NOTES_TITLE
    )


def notes_intro(notes: Sequence[ImportLoss], *, exported: bool) -> str:
    """The text above ``notes``, after an import or (``exported``) an export. Empty when an export
    only tells of segments: they are no details the editor left out of an imported file."""
    if exported and all(note.code == import_notes.MULTI_SEGMENT for note in notes):
        return ""
    if _data_missing(notes):
        return (
            S.IMPORT_NOTES_INTRO_EXPORT_MISSING
            if exported
            else S.IMPORT_NOTES_INTRO_IMPORT_MISSING
        )
    return S.IMPORT_NOTES_INTRO_EXPORT if exported else S.IMPORT_NOTES_INTRO_IMPORT


def notes_as_text(notes: Sequence[ImportLoss], intro: str) -> str:
    """``notes`` below ``intro`` as plain text to copy, a line for each."""
    return "\n".join(
        [*([intro, ""] if intro else []), *(f"- {note_text(note)}" for note in notes)]
    )


def notes_data(notes: Sequence[ImportLoss]) -> list[dict[str, Any]]:
    """``notes`` as the MCP tools return them."""
    return [
        {
            "code": note.code,
            "count": note.count,
            "detail": note.detail,
            "message": note_text(note),
        }
        for note in notes
    ]
