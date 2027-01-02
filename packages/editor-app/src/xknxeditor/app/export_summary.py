"""What the user is told once a ``.knxproj`` file was written: the facts about the file, and what
may keep ETS from opening it. Whether ETS opens it says :mod:`xknxeditor.app.export_outcome`."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from xknxeditor.app.export_outcome import ExportTarget
from xknxeditor.app.file_size import human_size
from xknxeditor.app.messages import S
from xknxeditor.proj.core.knxproj_export import CertificateSigner, ExportResult

# How many of the texts with control characters are listed (the log has them all).
_TEXTS_LISTED = 200


@dataclass(frozen=True)
class ExportSummary:
    """A ``.knxproj`` file that was written, with what it takes to write it again."""

    result: ExportResult
    path: str
    # Date and time, as shown.
    exported_at: str
    target: ExportTarget
    # The session of the project (``ProjectService.download_generation``) that was exported.
    session: int
    # Given when a certificate was asked for.
    signer: CertificateSigner | None
    # The devices whose product data the chosen ETS cannot read, and those missing in the file.
    incompatible: tuple[str, ...]
    left_out: tuple[str, ...]
    # The manufacturers (``M-XXXX``) a file without the incompatible devices has to leave out.
    leave_out: tuple[str, ...]

    def can_leave_out(self, open_session: int) -> bool:
        """Whether to offer the export without the incompatible devices: only while the exported
        project is the open one."""
        return bool(self.incompatible) and self.session == open_session


@dataclass(frozen=True)
class Notice:
    """Something the user should know about the file."""

    # "note": nothing is wrong with the file.
    kind: Literal["error", "warning", "note"]
    text: str
    # The files, devices or texts it is about, None for a notice about the file as a whole.
    items: tuple[str, ...] | None = None


def _format_name(schema: str) -> str:
    return {
        "14": "ETS4",
        "20": "ETS5/6 (project/20)",
        "22": "ETS6",
        "23": "ETS6 (project/23)",
    }.get(schema, f"project/{schema}")


def summary_rows(summary: ExportSummary) -> list[tuple[str, str]]:
    """The facts about the file, each with its label."""
    result = summary.result
    yes, no = S.EXPORT_SUMMARY_YES, S.EXPORT_SUMMARY_NO
    signed = result.signed and not result.placeholder_key
    return [
        (S.EXPORT_SUMMARY_PROJECT, result.project_name),
        (S.EXPORT_SUMMARY_FILE_SIZE, human_size(result.file_size)),
        # The schema that was written. It follows the product data of the devices, so it can be
        # another one than the one chosen.
        (S.EXPORT_SUMMARY_FORMAT, _format_name(result.schema)),
        (S.EXPORT_SUMMARY_MASTER_VERSION, str(result.master_version)),
        (S.EXPORT_SUMMARY_EXPORTED_AT, summary.exported_at),
        (S.EXPORT_SUMMARY_DEVICES, str(result.device_count)),
        (S.EXPORT_SUMMARY_TOPOLOGY, f"{result.area_count} / {result.line_count}"),
        (S.EXPORT_SUMMARY_BUILDINGS, str(result.building_count)),
        (S.EXPORT_SUMMARY_FLOORS_ROOMS, f"{result.floor_count} / {result.room_count}"),
        (S.EXPORT_SUMMARY_GROUP_ADDRESSES, str(result.group_address_count)),
        (S.EXPORT_SUMMARY_GROUP_OBJECT_LINKS, str(result.com_object_link_count)),
        (S.EXPORT_SUMMARY_FUNCTIONS, str(result.function_count)),
        (S.EXPORT_SUMMARY_MANUFACTURERS, str(result.manufacturer_count)),
        (S.EXPORT_SUMMARY_SIGNED, yes if signed else no),
        (S.EXPORT_SUMMARY_CERTIFICATE, yes if result.certificate else no),
    ]


def summary_notices(summary: ExportSummary, open_session: int) -> list[Notice]:
    """What to tell about the file below the facts, in this order. ``open_session`` is that of the
    project open now (see :meth:`ExportSummary.can_leave_out`)."""
    result = summary.result
    notices: list[Notice] = []
    if result.placeholder_key and summary.target is not ExportTarget.EDITOR:
        text = S.EXPORT_SUMMARY_NO_KEY.format(place=S.SIGNING_KEY_PLACE)
        notices.append(Notice("error", text))
    if result.unverifiable_folders:
        text = S.EXPORT_SUMMARY_UNSIGNED
        if summary.signer is not None and not result.certificate:
            text += f" {S.EXPORT_SUMMARY_NOT_CERTIFIED}"
        notices.append(Notice("error", text, tuple(result.unverifiable_files)))
    if summary.left_out:
        text = S.EXPORT_SUMMARY_LEFT_OUT(len(summary.left_out))
        notices.append(Notice("warning", text, summary.left_out))
    if result.missing_products:
        text = S.EXPORT_SUMMARY_NO_PRODUCT(len(result.missing_products))
        notices.append(
            Notice("warning", text, tuple(map(str, result.missing_products)))
        )
    if result.cleaned_texts:
        names = [str(text) for text in result.cleaned_texts[:_TEXTS_LISTED]]
        if len(result.cleaned_texts) > _TEXTS_LISTED:
            names.append("…")
        notices.append(Notice("note", S.EXPORT_CLEANED_TEXTS, tuple(names)))
    if result.schema_incompatible_products:
        text = S.EXPORT_SUMMARY_INCOMPAT
        if summary.can_leave_out(open_session):
            count = len(summary.incompatible)
            text += f" {S.EXPORT_SUMMARY_INCOMPAT_LEAVE_OUT(count)}"
        notices.append(Notice("error", text, summary.incompatible))
    return notices
