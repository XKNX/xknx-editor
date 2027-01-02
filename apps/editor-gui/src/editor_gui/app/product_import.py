from __future__ import annotations

import re
import threading
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from imgui_bundle import imgui
from imgui_bundle import portable_file_dialogs as pfd

from editor_gui import file_dialogs, web
from editor_gui.app._declared import Declared
from editor_gui.app.updates import _link  # pyright: ignore[reportPrivateUsage]
from editor_gui.left_out import left_out_text
from editor_gui.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.dialog import (
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
    focus_when_appearing,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.tables import (
    begin_data_table,
    data_table_headers,
    text_table_height,
)
from editor_gui.widgets.text_util import text_clipped_tooltip
from xknxeditor.app.device_info import application_version_text
from xknxeditor.app.error_text import error_text
from xknxeditor.app.kept_products import kept_products_text
from xknxeditor.app.local_time import date_text
from xknxeditor.catalog import DifferingProgram, ProductSummary
from xknxeditor.prod.app_id import parse_app_id
from xknxeditor.prod.errors import (
    ArchiveError,
    ImportCancelled,
    NotAProductFile,
    PasswordRequired,
    check_cancelled,
)

if TYPE_CHECKING:
    from xknxeditor.app.plugins.catalog.import_ahead import ListedFile
    from xknxeditor.app.plugins.catalog.product_files import ProductFile
    from xknxeditor.prod.loader import ParsedMembers
    from xknxeditor.prod.vd import LeftOut


def _github_release_api_url(url: str) -> str | None:
    """Map a GitHub *release page* URL to the REST API endpoint for that release, or ``None`` if the
    URL is not a GitHub release page (a direct asset URL / non-GitHub URL is returned unchanged by
    the caller). Handles ``/releases/tag/<tag>``, ``/releases/latest``, ``/releases`` and a bare
    ``owner/repo`` URL (both resolve to the latest release)."""

    m = re.match(r"^https?://github\.com/([^/]+)/([^/]+)/releases/tag/([^/?#]+)", url)
    if m:
        owner, repo, tag = m.groups()
        return f"https://api.github.com/repos/{owner}/{repo}/releases/tags/{tag}"
    m = re.match(
        r"^https?://github\.com/([^/]+)/([^/]+)(?:/releases(?:/latest)?)?/?(?:[?#].*)?$",
        url,
    )
    if m and "/releases/download/" not in url:
        owner, repo = m.group(1), m.group(2)
        return f"https://api.github.com/repos/{owner}/{repo}/releases/latest"
    return None


def _pick_release_asset(assets: list[dict[str, str]]) -> str:
    """Choose the importable asset's download URL from a GitHub release's assets. Prefers a
    ``.knxprod``, else a ``.zip``. Raises when there is none, or several to choose between (so the
    user pastes the specific asset link)."""
    candidates = [a for a in assets if a["name"].lower().endswith(".knxprod")] or [
        a for a in assets if a["name"].lower().endswith(".zip")
    ]
    if not candidates:
        raise ValueError("release has no .knxprod or .zip asset")
    if len(candidates) > 1:
        names = ", ".join(a["name"] for a in candidates)
        raise ValueError(
            f"release has several assets ({names}); paste the direct link to the one you want"
        )
    return candidates[0]["browser_download_url"]


def _import_summary(count: int, new: int, name: str) -> str:
    """The line above the imported product versions: how many there are and how many are new."""
    if new == count:
        return S.KNXPROD_IMPORT_ALL_NEW(count).format(count=count, name=name)
    if new == 0:
        return S.KNXPROD_IMPORT_NONE_NEW(count).format(count=count, name=name)
    return S.KNXPROD_IMPORT_SOME_NEW.format(
        versions=S.KNXPROD_IMPORT_VERSIONS(count).format(count=count),
        name=name,
        new=S.KNXPROD_IMPORT_NEW_OF_THEM(new).format(count=new),
    )


def _reason(error: Exception) -> str:
    """Why an import failed, for the result window: the error's text, with its type where the
    text alone says too little (a ``KeyError`` is only its key)."""
    from xknxeditor.app.plugins.catalog.product_files import ZipContentError, ZipProblem

    if isinstance(error, ZipContentError):
        return {
            ZipProblem.PROJECT: S.ZIP_HOLDS_PROJECT,
            ZipProblem.NESTED: S.ZIP_IN_ZIP,
            ZipProblem.TOO_LARGE: S.ZIP_TOO_LARGE,
            ZipProblem.PASSWORD: S.ZIP_PASSWORD,
        }[error.problem]
    if isinstance(error, OSError):
        return error.strerror or str(error) or type(error).__name__
    if isinstance(error, ArchiveError | ValueError | RuntimeError) and str(error):
        return str(error)
    return f"{type(error).__name__}: {error}"


def _is_unrelated(path: Path, error: Exception) -> bool:
    """Whether ``path``, whose import failed with ``error``, is an intact .zip or .xml file that
    simply holds no product, as a folder may have many."""
    import zipfile
    from xml.etree import ElementTree

    if not isinstance(error, NotAProductFile):
        return False
    suffix = path.suffix.lower()
    if suffix == ".zip":
        # One with a product file inside does not fail as a whole.
        return zipfile.is_zipfile(path)
    if suffix != ".xml":
        return False
    try:
        for _, element in ElementTree.iterparse(path):
            element.clear()
    except (OSError, ElementTree.ParseError):
        return False
    return True


def _resolve_download_url(url: str, *, timeout: float = 30.0) -> str:
    """Resolve a GitHub release *page* URL to its asset download URL; pass any other URL through."""
    api_url = _github_release_api_url(url)
    if api_url is None:
        return url
    import json
    import urllib.request

    req = urllib.request.Request(
        api_url,
        headers={"User-Agent": "xknx-editor", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        release = json.loads(resp.read())
    return _pick_release_asset(release.get("assets", []))


# Bytes a product download reads at a time, between looks whether it was cancelled.
_DOWNLOAD_CHUNK = 256 * 1024
_DOWNLOAD_INCOMPLETE = "the connection ended before the whole file was downloaded"


def _log_url(url: str) -> str:
    """``url`` for the log: without a user name and password, and without its query, where links to
    private files carry a token."""
    head, sep, rest = url.partition("://")
    if not sep:  # "https://" was forgotten
        head, rest = "", url
    path, query, _ = rest.partition("?")
    server, slash, path = path.partition("/")
    server = server.rpartition("@")[2]
    return f"{head}{sep}{server}{slash}{path}" + ("?<redacted>" if query else "")


def _without_credentials(text: str, url: str) -> str:
    """``text`` (of an error) without the password or the query of ``url``: Python names a part of
    ``user:password@server`` as an invalid port."""
    rest = url.partition("://")[2] or url
    path, _, query = rest.partition("?")
    credentials = path.partition("/")[0].rpartition("@")[0]
    for secret in (query, credentials, credentials.partition(":")[2]):
        if secret:
            text = text.replace(secret, "<redacted>")
    return text


def _download_bytes(
    url: str,
    *,
    timeout: float = 60.0,
    max_bytes: int = 200 * 1024 * 1024,
    cancel: threading.Event | None = None,
) -> bytes:
    """Download ``url`` to bytes. Only http(s) is allowed; the response is capped at ``max_bytes``
    (OpenKNX release ZIPs are a few MB). Follows redirects (GitHub release assets redirect to a CDN).
    A connection that ends before the whole file arrived is a ``ValueError``. Setting ``cancel``
    stops the download with ``ImportCancelled``."""
    import urllib.request
    from http.client import IncompleteRead
    from urllib.parse import urlparse

    if urlparse(url).scheme not in ("http", "https"):
        raise ValueError("only http(s) URLs are supported")
    req = urllib.request.Request(url, headers={"User-Agent": "xknx-editor"})
    data = bytearray()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        while len(data) <= max_bytes:
            check_cancelled(cancel)
            try:
                chunk = resp.read(min(_DOWNLOAD_CHUNK, max_bytes + 1 - len(data)))
            except IncompleteRead as e:
                raise ValueError(_DOWNLOAD_INCOMPLETE) from e
            if not chunk:
                break
            data += chunk
        # What the server announced and did not send: reading in parts ends without an error.
        missing = getattr(resp, "length", None)
    if len(data) > max_bytes:
        raise ValueError("download exceeds the size limit")
    if missing:
        raise ValueError(_DOWNLOAD_INCOMPLETE)
    return bytes(data)


# A public reference documenting the fixed .vd archive password, shown in the password dialog.
_VD_PASSWORD_HINT_URL = "https://github.com/christoph2/knx/blob/72b6732322cc2f46df0379719148fb45210e23da/knxReTk/catalogue/vd_exporter.py#L439"


def _version_key(product: ProductSummary) -> tuple[str, str]:
    """What tells a product version apart: its product and its hardware program."""
    return (product.product_ref_id, product.hardware2program_ref_id)


@dataclass(frozen=True)
class _ProductRow:
    """One row of the product-import result table: pre-formatted cells for one product version."""

    manufacturer: str
    product: str
    order: str
    application: str
    version: str
    mask: str
    hardware: str
    registered: str
    # Whether the import added it (else it was in the catalog already).
    new: bool = False
    # Whether its application program could not be converted, and whether the catalog has the
    # product at all then.
    no_program: bool = False
    imported: bool = True


def _product_status(row: _ProductRow) -> str:
    """Whether the import added ``row`` or it was in the catalog already, and whether its program
    is missing."""
    if not row.imported:
        status = S.KNXPROD_STATUS_NOT_IMPORTED
    else:
        status = S.KNXPROD_STATUS_NEW if row.new else S.KNXPROD_STATUS_EXISTING
    return f"{status}  ·  {S.KNXPROD_STATUS_NO_PROGRAM}" if row.no_program else status


def _joined(*messages: str | None) -> str | None:
    """The messages there are, below each other."""
    return "\n\n".join(m for m in messages if m) or None


_PRODUCT_PATTERNS = "*.knxprod *.vd1 *.vd2 *.vd3 *.vd4 *.vd5 *.zip"


# What to import: each file (or its content) with its name for the user.
type _Sources = Iterable[tuple[str, Path | bytes]]


@dataclass
class _ProductImport:
    """An import of product files and what came of it so far: a password asked for in between
    continues it, so that there is one result."""

    name: str
    """Of all the files together, for the summary."""
    progress: str
    empty: str
    """The message when there was nothing to import."""
    failed: Callable[[str], str]
    """The message when the import as a whole failed, for the reason."""
    log_name: str | None = None
    """For the log, when it must not show ``name``."""
    alone: bool = False
    """One file was given: unless it is a ZIP with several, no message has to name it."""
    asks_password: bool = False
    unrelated: Callable[[Path, Exception], bool] | None = None
    """For files nobody chose one by one: whether one that failed is not worth a word."""
    project: str | None = None
    """An ETS project chosen beside the product files: imported after them."""
    in_zip: bool = False
    imported: int = 0
    added: dict[tuple[str, str], ProductSummary] = field(
        default_factory=dict[tuple[str, str], ProductSummary]
    )
    new: set[tuple[str, str]] = field(default_factory=set[tuple[str, str]])
    left_out: dict[tuple[str, LeftOut], None] = field(
        default_factory=dict[tuple[str, "LeftOut"], None]
    )
    skipped: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])
    """The files not imported: name and reason."""
    locked: list[ProductFile] = field(default_factory=list["ProductFile"])
    """The product databases that wait for their password."""
    differing: set[DifferingProgram] = field(default_factory=set[DifferingProgram])
    """The hardware programs the catalog has from a project with other product data."""

    @property
    def names_files(self) -> bool:
        return not self.alone or self.in_zip

    def message(self) -> str | None:
        """What was not imported or lacks a part, below the products."""
        left_out = [
            (name if self.names_files else "", part) for name, part in self.left_out
        ]
        not_imported = None
        if self.skipped and not self.names_files:
            not_imported = self.failed(self.skipped[0][1])
        elif self.skipped:
            lines = (f"{name}: {reason}" for name, reason in self.skipped)
            not_imported = "\n".join(
                [S.KNXPROD_IMPORT_SKIPPED.format(count=len(self.skipped)), *lines]
            )
        nothing = (
            self.empty
            if not self.added and not self.skipped and not self.names_files
            else None
        )
        return _joined(
            nothing, not_imported, left_out_text(left_out) if left_out else None
        )


def _product_columns() -> tuple[
    tuple[str, Callable[[_ProductRow], str], bool, float], ...
]:
    """The columns of the product-import table: (label, cell text, stretch, the widest a
    fixed column gets in unscaled pixels)."""
    return (
        (S.KNXPROD_COL_STATUS, _product_status, False, 0.0),
        (S.KNXPROD_COL_MANUFACTURER, lambda r: r.manufacturer, False, 170.0),
        (S.KNXPROD_COL_PRODUCT, lambda r: r.product, True, 0.0),
        (S.KNXPROD_COL_ORDER, lambda r: r.order, False, 150.0),
        (S.KNXPROD_COL_APPLICATION, lambda r: r.application, True, 0.0),
        (S.KNXPROD_COL_VERSION, lambda r: r.version, False, 70.0),
        (S.KNXPROD_COL_MASK, lambda r: r.mask, False, 90.0),
        (S.KNXPROD_COL_HARDWARE, lambda r: r.hardware, True, 0.0),
        (S.KNXPROD_COL_REGISTERED, lambda r: r.registered, False, 190.0),
    )


class ProductImportMixin(Declared):
    def _render_url_prompt_modal(self) -> None:
        # In the browser UI a folder would be one on the server, so product files are uploaded.
        files = web.active_hub is not None
        title = S.URL_PROMPT_TITLE_FILES if files else S.URL_PROMPT_TITLE
        if self._url_prompt_requested:
            imgui.open_popup(title)
            self._url_prompt_requested = False
        if not begin_dialog(title, width=560.0):
            return
        imgui.text_wrapped(S.URL_PROMPT_HINT)
        imgui.spacing()
        imgui.set_next_item_width(-1)
        submitted, self._url_input = imgui.input_text(
            "##load-url", self._url_input, imgui.InputTextFlags_.enter_returns_true
        )
        url = self._url_input.strip()
        imgui.spacing()
        if files:
            imgui.text_wrapped(S.URL_PROMPT_FILES_HINT)
            if imgui.button(S.URL_PROMPT_CHOOSE_FILES):
                imgui.close_current_popup()
                self._files.ask(
                    file_dialogs.open_file(
                        S.FILES_IMPORT_TITLE,
                        "",
                        [
                            S.FILES_IMPORT_FILTER,
                            f"{_PRODUCT_PATTERNS} *.xml",
                            S.FILE_DIALOG_ALL_FILES,
                            "*",
                        ],
                        pfd.opt.multiselect,
                    ),
                    self._start_files_import,
                    about="product files",
                )
        else:
            imgui.text_wrapped(S.URL_PROMPT_FOLDER_HINT)
            if imgui.button(S.URL_PROMPT_BROWSE_FOLDER):
                imgui.close_current_popup()
                self._files.ask(
                    file_dialogs.select_folder(S.FOLDER_IMPORT_TITLE),
                    self._start_folder_import,
                    about="product folder",
                )
        imgui.spacing()
        clicked = dialog_buttons(S.URL_PROMPT_LOAD, S.URL_PROMPT_CANCEL)
        load = clicked == 0 or submitted
        cancel = clicked == 1
        if load and url:
            imgui.close_current_popup()
            self._start_url_import(url)
        elif cancel:
            imgui.close_current_popup()
        end_dialog()

    def _start_url_import(self, url: str) -> None:
        """Download ``url`` on a worker thread and import it as product files (behind the progress
        modal): a .knxprod, a .vd1-.vd5 product database, an OpenKNX release, a KNX product XML,
        or a ZIP with product files."""
        job = _ProductImport(
            url,
            S.URL_DOWNLOADING,
            S.KNXPROD_IMPORT_NO_PRODUCTS.format(name=url),
            lambda reason: S.URL_IMPORT_FAILED.format(error=reason),
            log_name=_log_url(url),
            alone=True,
        )
        cancel = threading.Event()

        def worker() -> None:
            try:
                data = _download_bytes(_resolve_download_url(url), cancel=cancel)
            except ImportCancelled:
                self._log.info("load from url cancelled", url=_log_url(url))
                self._knxprod_result = S.IMPORT_CANCELLED
                return
            except Exception as e:
                self._log.error(
                    "load from url failed",
                    url=_log_url(url),
                    error=_without_credentials(error_text(e), url),
                )
                self._knxprod_result = S.URL_IMPORT_FAILED.format(error=_reason(e))
                return
            self._log.info("loaded from url", url=_log_url(url), size=len(data))
            # Without the address, which may carry a password or a token.
            name = _log_url(url).partition("?")[0].rstrip("/").rpartition("/")[2]
            self._import_product_files(job, [(name, data)], cancel)

        self._run_bg(S.URL_DOWNLOADING, worker, cancel=cancel)

    def _kept_text(
        self, products: Sequence[ProductSummary], programs: Collection[DifferingProgram]
    ) -> str | None:
        """Which products from a project differ from the file (see :func:`kept_products_text`),
        named by the imported ``products`` or, those of other hardware, by the catalog's."""
        if not programs:
            return None
        return kept_products_text(
            [*products, *self._catalog_service.get_products()], programs
        )

    def _start_folder_import(self, folder: str) -> None:
        """Import every supported product file found under ``folder`` on a worker thread: a
        .knxprod, a .vd1-.vd5 product database, an OpenKNX release, a KNX product XML, or a ZIP
        with product files. A file that cannot be imported is skipped and named with the reason,
        except an intact .zip or .xml file that has nothing to do with products."""

        def candidates() -> _Sources:
            from xknxeditor.prod.vd import is_vd_file

            return [
                (str(p.relative_to(folder)), p)
                for p in sorted(Path(folder).rglob("*"))
                if p.is_file()
                and (
                    p.suffix.lower() in (".knxprod", ".zip", ".xml")
                    or is_vd_file(p.name)
                )
            ]

        self._start_product_import(
            _ProductImport(
                folder,
                S.FOLDER_IMPORTING,
                S.FOLDER_IMPORT_EMPTY,
                lambda reason: S.FOLDER_IMPORT_FAILED.format(error=reason),
                unrelated=_is_unrelated,
            ),
            candidates,
        )

    def _start_files_import(self, paths: list[str]) -> None:
        """Import the product files chosen in the browser UI (uploaded, or in its file folder) on a
        worker thread, as :meth:`_start_folder_import` does for a folder's files."""
        self._start_product_import(
            _ProductImport(
                ", ".join(Path(p).name for p in paths),
                S.FILES_IMPORTING,
                S.FILES_IMPORT_EMPTY,
                lambda reason: S.FILES_IMPORT_FAILED.format(error=reason),
            ),
            lambda: [(Path(p).name, Path(p)) for p in paths],
        )

    def _start_product_import(
        self, job: _ProductImport, sources: Callable[[], _Sources]
    ) -> None:
        """Import the files ``sources()`` lists on a worker thread (see
        :meth:`_import_product_files`)."""
        cancel = threading.Event()

        def worker() -> None:
            try:
                listed = sources()
            except OSError as e:
                self._product_import_failed(job, e)
                return
            self._import_product_files(job, listed, cancel)

        self._run_bg(job.progress, worker, cancel=cancel)

    def _import_product_files(
        self, job: _ProductImport, sources: _Sources, cancel: threading.Event
    ) -> None:
        """Import each of ``sources`` on this (worker) thread, and each product file inside a ZIP;
        ones that cannot be imported are skipped. The application programs of several files are
        read at the same time before (see ``CatalogService.read_ahead``). The product versions are
        listed afterwards, the skipped files with the reason below them. Cancel stops before the
        next file (and within a file's import, which then stores nothing); the files imported
        before are kept and listed."""
        for listed, parsed in self._catalog_service.read_ahead(
            self._listed_files(sources, cancel),
            cancel=cancel,
            parsed_share=self._parsed_share,
        ):
            if listed.error is not None:
                self._skip_product_file(job, listed.file, listed.error)
            else:
                self._import_product_file(job, listed.file, cancel, parsed)
        self._end_product_import(job, cancel)

    @staticmethod
    def _listed_files(
        sources: _Sources, cancel: threading.Event
    ) -> Iterator[ListedFile]:
        """The product files of ``sources``, and those that cannot be looked into."""
        # Loads the reader of product databases, which the start does without.
        from xknxeditor.app.plugins.catalog.import_ahead import ListedFile
        from xknxeditor.app.plugins.catalog.product_files import (
            ProductFile,
            product_files,
        )

        for name, source in sources:
            if cancel.is_set():
                return
            try:
                files = product_files(source, name)
            except Exception as e:
                yield ListedFile(ProductFile(name, source), e)
                continue
            for file in files:
                yield ListedFile(file)

    def _import_product_file(
        self,
        job: _ProductImport,
        file: ProductFile,
        cancel: threading.Event,
        parsed: ParsedMembers | None = None,
    ) -> None:
        job.in_zip = job.in_zip or file.in_zip
        try:
            # The import holds the shared IO lock while it writes (per-frame catalog reads bail
            # meanwhile), not while it converts.
            imported = self._catalog_service.import_knxprod_contents(
                file,
                cancel=cancel,
                progress=self._conversion_progress,
                parsed_share=self._parsed_share,
                parsed=parsed,
            )
        except ImportCancelled:
            cancel.set()
            return
        except PasswordRequired as e:
            if not job.asks_password:
                self._skip_product_file(job, file, e)
                return
            self._log.info("product database needs a password", file=file.name)
            job.locked.append(file)
            return
        except Exception as e:
            # Also a product-parser bug on an odd .knxprod (e.g. AssertionError/KeyError).
            self._skip_product_file(job, file, e)
            return
        job.imported += 1
        for product in imported.products:
            job.added.setdefault(_version_key(product), product)
        job.new |= imported.new
        job.differing |= imported.differing
        job.left_out |= dict.fromkeys((file.name, part) for part in imported.left_out)
        if not imported.products and job.unrelated is None and job.names_files:
            job.skipped.append((file.name, S.KNXPROD_IMPORT_NONE_INSIDE))

    def _skip_product_file(
        self, job: _ProductImport, file: ProductFile, error: Exception
    ) -> None:
        if (
            job.unrelated is not None
            and not file.in_zip
            and isinstance(file.source, Path)
            and job.unrelated(file.source, error)
        ):
            self._log.debug("no product file", file=file.name)
            return
        job.skipped.append((file.name, _reason(error)))
        self._log.warning(
            "skipped file in product import",
            file=file.name,
            error=f"{type(error).__name__}: {error}",
        )

    def _end_product_import(self, job: _ProductImport, cancel: threading.Event) -> None:
        """After the files of ``job`` (on the worker thread): ask for the password some wait for,
        else show the result."""
        try:
            if job.imported:
                # Devices of the open project that lacked a product load now.
                self._project_service.refresh_catalog_resolution(rebuild=True)
        except Exception as e:
            self._product_import_failed(job, e)
            return
        if job.locked and not cancel.is_set():
            self._ask_vd_password(
                lambda: self._retry_locked_files(job),
                lambda: self._give_up_locked_files(job),
                [file.name for file in job.locked] if job.names_files else [],
            )
            return
        self._show_product_import(job, cancelled=cancel.is_set())

    def _product_import_failed(self, job: _ProductImport, error: Exception) -> None:
        self._log.error(
            "product import failed",
            source=job.log_name or job.name,
            error=f"{type(error).__name__}: {error}",
        )
        self._knxprod_result = job.failed(_reason(error))
        self._after_product_import(job)

    def _retry_locked_files(self, job: _ProductImport) -> None:
        """Import the product databases of ``job`` that wait for a password with the one entered
        now; the other files are done."""
        cancel = threading.Event()

        def worker() -> None:
            locked, job.locked = job.locked, []
            for index, file in enumerate(locked):
                if cancel.is_set():
                    job.locked += locked[index:]
                    break
                self._import_product_file(job, file, cancel)
            self._end_product_import(job, cancel)

        self._run_bg(S.PROGRESS_CONVERT_VD, worker, cancel=cancel)

    def _give_up_locked_files(self, job: _ProductImport) -> None:
        """No password was entered: show what came of the other files."""
        if not job.names_files:
            self._after_product_import(job)
            return
        for file in job.locked:
            job.skipped.append((file.name, S.KNXPROD_IMPORT_NO_PASSWORD))
        job.locked = []
        self._run_bg(
            job.progress, lambda: self._show_product_import(job, cancelled=False)
        )

    def _show_product_import(self, job: _ProductImport, *, cancelled: bool) -> None:
        """Hand the result of ``job`` to the result window (from the worker thread)."""
        self._log.info(
            "imported products",
            source=job.log_name or job.name,
            versions=len(job.added),
            new=len(job.new),
            skipped=len(job.skipped),
            cancelled=cancelled,
        )
        message = job.message()
        if job.added:
            added = list(job.added.values())
            new = len(job.new & job.added.keys())
            try:
                message = _joined(message, self._kept_text(added, job.differing))
                rows = self._product_import_rows(
                    added, job.new, [part for _name, part in job.left_out]
                )
            except Exception as e:
                self._product_import_failed(job, e)
                return
            self._knxprod_result = message
            self._import_rows_result = _import_summary(len(added), new, job.name), rows
        elif cancelled:
            self._knxprod_result = S.IMPORT_CANCELLED
        else:
            self._knxprod_result = message or job.empty
        self._after_product_import(job)

    def _after_product_import(self, job: _ProductImport) -> None:
        if (project := job.project) is not None:
            self._after_bg(lambda: self._prompt_import_dest(project))

    def _ask_vd_password(
        self,
        retry: Callable[[], None],
        given_up: Callable[[], None] | None = None,
        files: Sequence[str] = (),
    ) -> None:
        """Ask for a product database's password; ``retry`` runs once it is entered, ``given_up``
        when it is not. ``files`` names the ones it is for, where it is not clear."""
        self._vd_password_retry = retry
        self._vd_password_given_up = given_up
        self._vd_password_files = "\n".join(files)
        self._vd_password_requested = True

    def _render_vd_password_modal(self) -> None:
        title = f"{S.VD_PASSWORD_TITLE}###vd-password"
        # Opened once the import's worker (and its progress modal) is gone.
        if self._vd_password_requested and self._bg_thread is None:
            imgui.open_popup(title)
            self._vd_password_requested = False
        if not begin_dialog(title, width=440.0):
            return
        imgui.text_wrapped(S.VD_PASSWORD_PROMPT)
        if self._vd_password_files:
            lines = min(4, self._vd_password_files.count("\n") + 1)
            height = lines * imgui.get_text_line_height_with_spacing() + px(8.0)
            if imgui.begin_child("##vd_password_files", imgui.ImVec2(0.0, height)):
                imgui.text_wrapped(self._vd_password_files)
            imgui.end_child()
        imgui.set_next_item_width(-1)
        focus_when_appearing()
        submitted, self._vd_password = imgui.input_text(
            "##vd-password",
            self._vd_password,
            imgui.InputTextFlags_.password | imgui.InputTextFlags_.enter_returns_true,
        )
        from xknxeditor.app.plugins.catalog.service import (
            use_vd_password,
            wrong_vd_password_entered,
        )

        # A password entered before was tried: asked again, it was not the right one.
        if wrong_vd_password_entered():
            imgui.text_colored(status_color("error"), S.IMPORT_PASSWORD_WRONG)
        imgui.spacing()
        imgui.push_text_wrap_pos(0.0)
        imgui.text_disabled(S.VD_PASSWORD_HINT)
        imgui.pop_text_wrap_pos()
        _link(_VD_PASSWORD_HINT_URL)
        clicked = dialog_buttons(S.BTN_OK, S.BTN_CANCEL)
        retry = self._vd_password_retry
        if (clicked == 0 or submitted) and self._vd_password:
            use_vd_password(self._vd_password)
            self._vd_password = ""
            self._vd_password_retry = None
            imgui.close_current_popup()
            if retry is not None:
                retry()
        elif clicked == 1:
            self._vd_password = ""
            self._vd_password_retry = None
            imgui.close_current_popup()
            if (given_up := self._vd_password_given_up) is not None:
                self._vd_password_given_up = None
                given_up()
        end_dialog()

    def _product_import_rows(
        self,
        added: list[ProductSummary],
        new: frozenset[tuple[str, str]] | set[tuple[str, str]],
        left_out: Sequence[LeftOut] = (),
    ) -> list[_ProductRow]:
        """One pre-formatted table row per imported product version, with its technical facts
        (order number, application + real version, mask, KNX Secure, size, bus current, media,
        registration) and whether it is new (its product and hardware program in ``new``);
        the new ones first, each part sorted for reading. Before them the products whose program
        is among ``left_out``, also the ones that were not imported because of it."""

        def is_new(p: ProductSummary) -> bool:
            return _version_key(p) in new

        listed = {_version_key(p) for p in added}
        # The versions without their program: in the catalog, or not imported at all.
        no_program: set[tuple[str, str | None]] = set()
        absent: dict[_ProductRow, None] = {}
        for part in left_out:
            for lacking in part.products:
                key = (lacking.product_ref_id, lacking.hardware2program_ref_id)
                no_program.add(key)
                if key not in listed:
                    row = _ProductRow(
                        manufacturer=lacking.manufacturer_name,
                        product=lacking.name or lacking.product_ref_id,
                        order=lacking.order_number,
                        application=part.name,
                        version="",
                        mask="",
                        hardware="",
                        registered="",
                        no_program=True,
                        imported=False,
                    )
                    absent[row] = None
        rows = sorted(
            absent, key=lambda r: (r.manufacturer.lower(), r.product.lower(), r.order)
        )
        for product in sorted(
            added,
            key=lambda p: (
                _version_key(p) not in no_program,
                not is_new(p),
                (p.manufacturer_name or "").lower(),
                (p.name or "").lower(),
                p.order_number or "",
            ),
        ):
            facts = self._catalog_service.product_facts(product.hardware2program_ref_id)
            application = product.application_name or ""
            if facts and facts.is_secure:
                application = (
                    f"{application}  ·  {S.KNXPROD_DETAIL_SECURE}"
                    if application
                    else S.KNXPROD_DETAIL_SECURE
                )
            parsed = parse_app_id(product.application_id or "")
            if parsed is not None:
                version = application_version_text(parsed.version)
            elif product.application_version is not None:
                version = application_version_text(product.application_version)
            else:
                version = ""
            hardware = [
                part
                for part in (
                    (
                        S.KNXPROD_DETAIL_RAIL
                        if product.is_rail_mounted
                        else S.KNXPROD_DETAIL_FLUSH
                    )
                    if product.is_rail_mounted is not None
                    else "",
                    f"{product.width_mm:g} mm" if product.width_mm else "",
                    f"{product.bus_current:g} mA" if product.bus_current else "",
                    "/".join(facts.mediums) if facts and facts.mediums else "",
                )
                if part
            ]
            registered = [
                part
                for part in (
                    facts.registration_number if facts else None,
                    date_text(facts.registration_date)
                    if facts and facts.registration_date
                    else None,
                )
                if part
            ]
            rows.append(
                _ProductRow(
                    manufacturer=product.manufacturer_name or product.manufacturer_id,
                    product=product.name
                    or product.application_name
                    or product.product_ref_id,
                    order=product.order_number or "",
                    application=application,
                    version=version,
                    mask=facts.mask_version if facts and facts.mask_version else "",
                    hardware="  ·  ".join(hardware),
                    registered="  ·  ".join(registered),
                    new=is_new(product),
                    no_program=_version_key(product) in no_program,
                )
            )
        return rows

    def _load_product(self, *paths: str) -> None:
        """Import the files chosen in the product file dialog into the catalog."""
        # A .knxproj is a full project archive, not a product catalog. The file filter is only
        # advisory on macOS, so a .knxproj can be picked in the "Load .knxprod" dialog; route it
        # to the project importer (as "Open Project" already does) so its devices get built.
        # Importing it as a catalog would only extract the embedded product XMLs and then show an
        # empty device tree, which looks like the project loaded but has "no devices".
        projects = [p for p in paths if p.lower().endswith(".knxproj")]
        products = [p for p in paths if p not in projects]
        if len(paths) == 1 and projects:
            self._prompt_import_dest(projects[0])
            return
        from xknxeditor.prod.vd import is_vd_file

        name = ", ".join(Path(p).name for p in products or projects)
        job = _ProductImport(
            name,
            # A .vd1-.vd5 product database is converted first, which takes a while for a big one.
            S.PROGRESS_CONVERT_VD
            if any(is_vd_file(p) for p in products)
            else S.PROGRESS_LOAD_KNXPROD,
            S.KNXPROD_IMPORT_NO_PRODUCTS.format(name=name),
            lambda reason: S.KNXPROD_IMPORT_FAILED.format(name=name, error=reason),
            alone=len(paths) == 1,
            asks_password=True,
            # One project is imported at a time: the first one, after the products.
            project=projects[0] if projects else None,
            skipped=[(Path(p).name, S.ZIP_HOLDS_PROJECT) for p in projects[1:]],
        )
        self._start_product_import(
            job, lambda: [(Path(p).name, Path(p)) for p in products]
        )

    def _conversion_progress(self, done: int, total: int) -> None:
        """Progress of a product database conversion (application programs converted, all); once
        it is done, the import of the result follows."""
        if done >= total:
            self.set_progress(None, S.PROGRESS_LOAD_KNXPROD)
            return
        self.set_progress(
            done / total, S.PROGRESS_APPLICATION_PROGRAMS.format(done=done, total=total)
        )

    def _parsed_share(self, share: float) -> None:
        """Progress of a product import: the share of its application programs parsed; the
        rest of the import (storing them in the catalog) follows."""
        self.set_progress(share if share < 1 else None, S.PROGRESS_LOAD_KNXPROD)

    def _choose_product_file(self) -> None:
        """Choose product files to import into the catalog."""
        if not self._can_launch_file_dialog():
            return
        self._files.ask(
            file_dialogs.open_file(
                S.FILE_DIALOG_PRODUCT_TITLE,
                "",
                [
                    S.FILE_DIALOG_PRODUCT_FILTER,
                    _PRODUCT_PATTERNS,
                    S.FILE_DIALOG_ALL_FILES,
                    "*",
                ],
                pfd.opt.multiselect,
            ),
            lambda files: self._load_product(*files),
            about="products",
        )

    def _render_knxprod_result_modal(self) -> None:
        # A finished catalog import shows a modal: a detailed product table on success (and below it
        # the files that could not be imported), else a short message ("nothing new" / error). The
        # worker hands the result over via _knxprod_result / _import_rows_result; latch both into
        # _knxprod_msg / _import_rows once it ended, which stay set until OK.
        if self._bg_thread is None and (
            self._knxprod_result is not None or self._import_rows_result is not None
        ):
            self._knxprod_msg, self._knxprod_result = self._knxprod_result, None
            self._import_rows, self._import_rows_result = self._import_rows_result, None
        if closed_by_error(S.KNXPROD_IMPORT_TITLE):
            self._knxprod_msg = self._import_rows = None
        if self._knxprod_msg is None and self._import_rows is None:
            return
        if not imgui.is_popup_open(S.KNXPROD_IMPORT_TITLE):
            # Don't steal the stage from another modal (e.g. an auto-update prompt at the same popup
            # depth) — opening ours there would dismiss it. Wait until no popup is open, then raise
            # ours. If ours was itself displaced, this re-opens it once the other closes, so the
            # result is never silently lost.
            if imgui.is_popup_open("", imgui.PopupFlags_.any_popup):
                return
            imgui.open_popup(S.KNXPROD_IMPORT_TITLE)
        # As wide as the product table's content (within limits; a narrow screen gets the width
        # there is, the table scrolls sideways there).
        width = (
            min(
                max(1000.0, self._product_table_width(self._import_rows[1]) + 40.0),
                1400.0,
            )
            if self._import_rows is not None
            else 560.0
        )
        if not begin_dialog(S.KNXPROD_IMPORT_TITLE, width=width):
            return
        if self._import_rows is not None:
            header, product_rows = self._import_rows
            imgui.text_wrapped(header)
            imgui.spacing()
            self._render_product_table(product_rows)
        if self._knxprod_msg is not None:
            if self._import_rows is not None:
                imgui.spacing()
            line_h = imgui.get_text_line_height_with_spacing()
            lines = self._knxprod_msg.count("\n") + 1
            most = px(380.0 if self._import_rows is None else 140.0)
            height = min(most, lines * line_h + px(8.0))
            if imgui.begin_child("##knxprod_result_body", imgui.ImVec2(0.0, height)):
                imgui.push_text_wrap_pos(0.0)
                imgui.text_unformatted(self._knxprod_msg)
                imgui.pop_text_wrap_pos()
            imgui.end_child()
        if dialog_buttons(S.BTN_OK) == 0:
            self._knxprod_msg = None
            self._import_rows = None
            imgui.close_current_popup()
        end_dialog()

    def _render_product_table(self, rows: list[_ProductRow]) -> None:
        """The imported product versions as a one-row-per-product table, each first with whether
        it is new or was in the catalog already. The columns are as wide as their content: a short
        one exactly (up to a limit), the free-text ones share the rest of the dialog by their
        content; where the dialog is narrower than that (a phone), the table scrolls sideways.
        Overflow in any cell is clipped with a hover tooltip."""
        columns = _product_columns()
        widths = self._product_column_widths(rows)
        flags = (
            imgui.TableFlags_.borders_inner
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.reorderable
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.no_saved_settings
        )
        table_width = self._product_table_width(rows)
        height = min(px(380.0), text_table_height(len(rows), table_width))
        # Its own table per import result: the widths follow each one's content.
        if not begin_data_table(
            f"##product_import_{id(rows)}",
            len(columns),
            flags,
            imgui.ImVec2(0.0, height),
            min_width=table_width,
        ):
            return
        for (label, _get, stretch, cap), width in zip(columns, widths, strict=True):
            if stretch:
                imgui.table_setup_column(
                    label, imgui.TableColumnFlags_.width_stretch, width
                )
            else:
                imgui.table_setup_column(
                    label,
                    imgui.TableColumnFlags_.width_fixed,
                    min(width, px(cap)) if cap else width,
                )
        data_table_headers()
        new_color = status_color("success")
        for row in rows:
            imgui.table_next_row()
            imgui.table_set_column_index(0)
            if row.no_program:
                imgui.text_colored(status_color("warning"), _product_status(row))
            elif row.new:
                imgui.text_colored(new_color, _product_status(row))
            else:
                imgui.text_disabled(_product_status(row))
            for index, (_label, get, _stretch, _cap) in enumerate(columns[1:], 1):
                imgui.table_set_column_index(index)
                text_clipped_tooltip(get(row))
        imgui.end_table()

    def _product_column_widths(self, rows: list[_ProductRow]) -> list[float]:
        """The width of the widest text of each column (its header or a cell), made once per
        import result and font size."""
        key = (id(rows), imgui.get_font_size())
        if self._product_widths[0] != key:
            self._product_widths = (
                key,
                [
                    max(
                        imgui.calc_text_size(text).x
                        for text in (label, *(get(row) for row in rows))
                    )
                    for label, get, _stretch, _cap in _product_columns()
                ],
            )
        return self._product_widths[1]

    def _product_table_width(self, rows: list[_ProductRow]) -> float:
        """The width (unscaled pixels) the product table needs to show its texts unclipped: the
        short columns up to their limit, the free-text ones whole."""
        pad = 2 * imgui.get_style().cell_padding.x
        total = sum(
            (min(width, px(cap)) if cap else width) + pad
            for (_label, _get, _stretch, cap), width in zip(
                _product_columns(), self._product_column_widths(rows), strict=True
            )
        )
        return total / px(1.0)
