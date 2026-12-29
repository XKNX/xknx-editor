"""Whether ETS will open a ``.knxproj`` export, as far as the editor can know it. The window before
the export, the summary after it and MCP all say it with these words."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from xknxeditor.app.messages import S
from xknxeditor.app.settings import load_settings
from xknxeditor.proj.core.knxproj_export import ExportResult


class ExportTarget(StrEnum):
    """What an exported file is for."""

    ETS6 = "ets6"
    ETS5 = "ets5"
    # The editor itself, or passing the project on: written in the format of ETS 6.
    EDITOR = "editor"

    @property
    def ets_name(self) -> str:
        return "ETS 5" if self is ExportTarget.ETS5 else "ETS 6"


class Opens(StrEnum):
    YES = "yes"
    NO = "no"
    UNKNOWN = "unknown"
    # Not known either, and not asked for: the file is not meant for ETS.
    NOT_FOR_ETS = "not_for_ets"


class Reason(StrEnum):
    # ETS rejects the file.
    NO_SIGNING_KEY = "no_signing_key"
    MISSING_PRODUCT_DATA = "missing_product_data"
    NEWER_PRODUCT_DATA = "newer_product_data"
    # ETS may reject it.
    MISSING_PRODUCT = "missing_product"
    FILE_NAMES = "file_names"
    LONG_NAMES = "long_names"
    NO_CERTIFICATE = "no_certificate"
    PROJECT_SIZE = "project_size"

    @property
    def text(self) -> str:
        return {
            Reason.NO_SIGNING_KEY: S.EXPORT_REASON_NO_KEY,
            Reason.MISSING_PRODUCT_DATA: S.EXPORT_REASON_MISSING_DATA,
            Reason.MISSING_PRODUCT: S.EXPORT_REASON_MISSING_PRODUCT,
            Reason.NEWER_PRODUCT_DATA: S.EXPORT_REASON_NEWER_DATA,
            Reason.FILE_NAMES: S.EXPORT_REASON_FILE_NAMES,
            Reason.LONG_NAMES: S.EXPORT_REASON_LONG_NAMES,
            Reason.NO_CERTIFICATE: S.EXPORT_REASON_NO_CERTIFICATE,
            Reason.PROJECT_SIZE: S.EXPORT_REASON_PROJECT_SIZE,
        }[self]


@dataclass(frozen=True)
class ExportOutcome:
    target: ExportTarget
    opens: Opens
    reasons: tuple[Reason, ...] = ()

    @property
    def text(self) -> str:
        """The answer and its reasons, in the user's language."""
        answer = {
            Opens.YES: S.EXPORT_OPENS,
            Opens.NO: S.EXPORT_REJECTED,
            Opens.UNKNOWN: S.EXPORT_OPENS_UNKNOWN,
            Opens.NOT_FOR_ETS: S.EXPORT_NOT_FOR_ETS,
        }[self.opens].format(ets=self.target.ets_name)
        return " ".join([answer, *(reason.text for reason in self.reasons)])


def export_target(schema: str, for_editor: bool) -> ExportTarget:
    if for_editor:
        return ExportTarget.EDITOR
    return ExportTarget.ETS5 if schema == "20" else ExportTarget.ETS6


def stored_for_editor() -> bool:
    """Whether the last export was not meant for ETS (its format is that of ETS 6 then)."""
    settings = load_settings("app")
    return (
        settings.get("export_for_editor") is True
        and settings.get("export_schema") != "20"
    )


def through_ets(target: ExportTarget) -> ExportOutcome:
    """An export that ETS itself writes, or that the user copies in ETS."""
    return ExportOutcome(target, Opens.YES)


def file_outcome(
    target: ExportTarget,
    *,
    signing_key: bool,
    certificate: bool,
    result: ExportResult | None = None,
) -> ExportOutcome:
    """The outcome of a file the editor writes. Without ``result`` it is the one before the export,
    when only the signature and the certificate are known."""
    if target is ExportTarget.EDITOR:
        return ExportOutcome(target, Opens.NOT_FOR_ETS)
    rejected: list[Reason] = []
    unsure: list[Reason] = []
    if not signing_key:
        rejected.append(Reason.NO_SIGNING_KEY)
    if result is not None:
        if result.missing_references:
            rejected.append(Reason.MISSING_PRODUCT_DATA)
        if result.schema_incompatible_products:
            rejected.append(Reason.NEWER_PRODUCT_DATA)
        if result.missing_products:
            unsure.append(Reason.MISSING_PRODUCT)
        if result.unverifiable_folders:
            unsure.append(Reason.FILE_NAMES)
        if result.long_texts:
            unsure.append(Reason.LONG_NAMES)
    if target is ExportTarget.ETS5:
        unsure.append(Reason.PROJECT_SIZE)
    elif not certificate:
        unsure.append(Reason.NO_CERTIFICATE)
    if rejected:
        return ExportOutcome(target, Opens.NO, tuple(rejected))
    if unsure:
        return ExportOutcome(target, Opens.UNKNOWN, tuple(unsure))
    return ExportOutcome(target, Opens.YES)


def result_outcome(target: ExportTarget, result: ExportResult) -> ExportOutcome:
    """The outcome of a file that was written."""
    return file_outcome(
        target,
        signing_key=not result.placeholder_key,
        certificate=result.certificate,
        result=result,
    )
