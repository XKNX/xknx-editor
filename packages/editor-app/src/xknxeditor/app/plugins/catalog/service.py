"""GUI adapter: caching, path-based import, online catalog, and new-product reporting."""

from __future__ import annotations

import contextlib
import logging
import os
import tempfile
import threading
from collections.abc import Generator
from dataclasses import dataclass, replace
from functools import cached_property, partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from xknxeditor.app.concurrency import io_guarded
from xknxeditor.app.languages import product_language, product_text_languages
from xknxeditor.app.plugins.catalog.filters import OnlineFilters, OnlineHits
from xknxeditor.prod import Application
from xknxeditor.prod.application import ApplicationSource

logger = logging.getLogger(__name__)

# The settings file the download language was stored in (see _forget_stored_language).
_CATALOG_SETTINGS = "catalog"

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator

    from xknxeditor.app.plugins.catalog.alternative import AlternativeCatalogClient
    from xknxeditor.app.plugins.catalog.import_ahead import ListedFile
    from xknxeditor.app.plugins.catalog.online_catalog import (
        OnlineCatalogClient,
        OnlineCatalogItem,
        OnlineIndexStatus,
        OnlineManufacturer,
    )
    from xknxeditor.app.plugins.catalog.product_files import ProductFile
    from xknxeditor.catalog import (
        CatalogUnusableError,
        DifferingProgram,
        ProductDeletion,
        ProductFacts,
        ProductSummary,
        ProgramSummary,
        StoreTakenIn,
    )
    from xknxeditor.catalog.core.hardware import FactoryData
    from xknxeditor.prod.loader import ParsedMembers
    from xknxeditor.prod.registry import ApplicationFacts
    from xknxeditor.prod.vd import LeftOut


def _version_key(product: ProductSummary) -> tuple[str, str]:
    """What tells a product version apart: its product and its hardware program."""
    return (product.product_ref_id, product.hardware2program_ref_id)


@dataclass(frozen=True)
class ImportedProducts:
    """The product versions an imported file provides, and the ones that were new."""

    products: list[ProductSummary]
    # the version keys (product, hardware program) the catalog didn't have before
    new: frozenset[tuple[str, str]]
    # what the conversion of a product database could not convert
    left_out: tuple[LeftOut, ...] = ()
    # the hardware programs the catalog has from a project with other product data than the file
    differing: frozenset[DifferingProgram] = frozenset()

    def is_new(self, product: ProductSummary) -> bool:
        """Whether ``product`` was added by the import."""
        return _version_key(product) in self.new


def _stored_strings(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [p for p in cast("list[object]", raw) if isinstance(p, str) and p]


# Product-database passwords entered since the start that have opened no file yet: kept in memory
# only, so a wrong one is never stored.
_entered_vd_passwords: list[str] = []


def stored_vd_passwords() -> list[bytes]:
    """Product-database passwords that opened a file before, kept in the catalog settings."""
    from xknxeditor.app.settings import load_settings

    raw = load_settings(_CATALOG_SETTINGS).get("vd_passwords", [])
    return [p.encode() for p in _stored_strings(raw)]


def use_vd_password(password: str) -> None:
    """Try ``password`` for the product databases imported from now on. It is stored once it has
    opened one."""
    if password and password not in _entered_vd_passwords:
        _entered_vd_passwords.append(password)


def _store_entered_vd_password(password: bytes) -> None:
    """Store ``password``, which opened a product database, in the catalog settings for later
    imports, unless it was not entered (stored already, or built in)."""
    from xknxeditor.app.settings import load_settings, save_settings

    # A built-in password need not be UTF-8.
    entered = next((p for p in _entered_vd_passwords if p.encode() == password), None)
    if entered is None:
        return
    data = load_settings(_CATALOG_SETTINGS)
    kept = _stored_strings(data.get("vd_passwords"))
    if entered not in kept:
        data["vd_passwords"] = [*kept, entered]
        save_settings(_CATALOG_SETTINGS, data)
    # Settings that cannot be written lose nothing until the editor ends.
    if password in stored_vd_passwords():
        _entered_vd_passwords.remove(entered)


@contextlib.contextmanager
def _asking_again_after_a_wrong_vd_password() -> Generator[None]:
    """Around the reading of a product database. When a password only seemed to fit it, the
    entered ones are forgotten and the import fails: the file may be damaged as well, so asking at
    once could go on forever, but the next import asks for the password. Without an entered one,
    the ``PasswordRequired`` stays, so the user is asked right away."""
    from xknxeditor.prod.errors import ArchiveError, DamagedOrWrongPassword

    try:
        yield
    except DamagedOrWrongPassword as exc:
        if not _entered_vd_passwords:
            raise
        _entered_vd_passwords.clear()
        raise ArchiveError(str(exc)) from exc


def wrong_vd_password_entered() -> bool:
    """Whether a password was entered since the start that has opened no product database."""
    return bool(_entered_vd_passwords)


def known_vd_passwords() -> list[bytes]:
    """The product-database passwords to try: the ones entered, then the stored ones."""
    return [*(p.encode() for p in _entered_vd_passwords), *stored_vd_passwords()]


def _master_xml() -> bytes:
    """The app's master data, for product files that come without it."""
    from xknxeditor.app.master_data import master_xml_bytes
    from xknxeditor.prod.errors import ArchiveError

    master = master_xml_bytes()
    if master is None:
        raise ArchiveError(
            "KNX master data unavailable (offline and not cached): connect to the internet once "
            "so it can be downloaded, then retry"
        )
    return master


def _converted(
    data: bytes,
    *,
    master_xml: bytes | None = None,
    cancel: threading.Event | None = None,
    progress: Callable[[int, int], None] | None = None,
    left_out: Callable[[LeftOut], None] | None = None,
) -> bytes:
    """``data`` of any supported kind as ``.knxprod`` bytes (see ``knxprod_from_source``). The
    app's master data (or ``master_xml``) is only asked for when the file needs it: a ``.knxprod``
    is imported without internet."""
    from xknxeditor.prod import knxprod_from_source

    with _asking_again_after_a_wrong_vd_password():
        return knxprod_from_source(
            data,
            _master_xml if master_xml is None else master_xml,
            passwords=known_vd_passwords() or None,
            opened=_store_entered_vd_password,
            cancel=cancel,
            progress=progress,
            left_out=left_out,
        )


def _as_knxprod(
    data: bytes,
    *,
    cancel: threading.Event | None = None,
    progress: Callable[[int, int], None] | None = None,
    left_out: Callable[[LeftOut], None] | None = None,
) -> bytes:
    """``data`` as ``.knxprod`` bytes (see :func:`_converted`). What is no product file is
    returned as is: the loader reports it."""
    import zipfile

    from xknxeditor.prod.errors import NotAProductFile

    try:
        return _converted(data, cancel=cancel, progress=progress, left_out=left_out)
    except (NotAProductFile, zipfile.BadZipFile):
        return data


def _forget_stored_language() -> None:
    """Remove the download language earlier versions let the user choose and stored: the
    editor's language decides it now. Its file goes when nothing else is in it."""
    from xknxeditor.app.settings import config_dir, load_settings, save_settings

    data = load_settings(_CATALOG_SETTINGS)
    if "language" not in data:
        return
    del data["language"]
    if data:
        save_settings(_CATALOG_SETTINGS, data)
        return
    with contextlib.suppress(OSError):
        (config_dir() / f"{_CATALOG_SETTINGS}.json").unlink()


def _capability_name(value: object) -> str | None:
    """The XML name of an RF capability enum value."""
    if value is None:
        return None
    return str(getattr(value, "value", value))


def _unusable_text(error: CatalogUnusableError) -> str:
    from xknxeditor.app.messages import S

    return S.CATALOG_NOT_USABLE_NOW.format(error=error.detail)


class CatalogService:
    def __init__(
        self,
        catalog_path: Path,
        io_lock: threading.RLock | None = None,
        parse_cache_dir: Path | None = None,
        *,
        snapshot_language: str | None = None,
    ) -> None:
        from xknxeditor.app.settings import SettingsProblem, report_problem
        from xknxeditor.catalog import CatalogService as _CatalogService
        from xknxeditor.catalog import CatalogUnusableError

        # Holds an empty catalog for this run when the user's cannot be opened.
        self._substitute: tempfile.TemporaryDirectory[str] | None = None
        try:
            self._service = _CatalogService(catalog_path, parse_cache_dir)
        except CatalogUnusableError as exc:
            if snapshot_language is not None:
                raise
            report_problem(
                SettingsProblem("catalog_unusable", catalog_path, detail=exc.detail)
            )
            self._substitute = tempfile.TemporaryDirectory(
                prefix="xknx-editor-catalog-", ignore_cleanup_errors=True
            )
            self._service = _CatalogService(
                Path(self._substitute.name) / catalog_path.name, parse_cache_dir
            )
        self._service.unusable_text = _unusable_text
        self._catalog_path = catalog_path
        self._snapshot_language = snapshot_language
        # Filling a new catalog from the stored product files (see tend).
        self._fill_wanted = False
        self._filling: threading.Thread | None = None
        self._stop_filling = threading.Event()
        self._filled: StoreTakenIn | None = None
        # Called on the worker thread once a new catalog is filled.
        self.on_filled: Callable[[], None] | None = None
        # Older versions stored a project's product data with the whole project: rewrite those
        # archives (once), and remove store files nothing refers to.
        if snapshot_language is None:
            self._fill_wanted = self._service.tidy_store().not_taken_in
        self._products: list[ProductSummary] | None = None
        self._product_index: dict[str, ProductSummary] | None = None
        # The products as shown in a language, with it and the generation they are of.
        self._shown: list[ProductSummary] | None = None
        self._shown_for: tuple[str, int] | None = None
        self._programs: dict[str, list[ProgramSummary]] = {}
        self._replaces: dict[str, list[int]] = {}
        # Product files by hardware program id (the device page asks every frame for its help).
        self._sources: dict[str, tuple[str, str] | None] = {}
        self._product_sources: dict[tuple[str, str], tuple[str, str] | None] = {}
        # What is known of hardware programs and their hardware, see _fact.
        self._facts: dict[tuple[str, str], Any] = {}
        # Counts the changes of the catalog's products, for caches of what is read from them.
        self.generation = 0
        # Factory images (``LoadedImage`` and ``CheckSums``) by hardware program id, read once.
        self._factory_images: dict[str, FactoryData | None] = {}
        # Second application programs (PEI programs) by hardware program id, read once.
        self._second_applications: dict[str, Application | None] = {}
        self._rf_capabilities: dict[str, tuple[str | None, str | None]] = {}
        # Shared with the project service so a background import can hold both while it writes.
        self._io_lock = io_lock or threading.RLock()
        # A download language chosen for this session (over MCP), else the editor's languages.
        self._language: str | None = None
        # The online products last listed per manufacturer, for their text languages on download.
        self._browsed: dict[int, list[OnlineCatalogItem]] = {}
        if snapshot_language is None:
            _forget_stored_language()

    # --- a damaged catalog ------------------------------------------------

    def tend(self) -> None:
        """Every frame, on the main thread: have the user told of a damaged catalog that was
        replaced, and fill the new one from the stored product files in the background."""
        from xknxeditor.app.settings import SettingsProblem, report_problem
        from xknxeditor.catalog import take_damaged

        for found in take_damaged():
            report_problem(
                SettingsProblem("catalog_damaged", found.path, kept=found.kept)
            )
            self._forget_products()
            self._fill_wanted = True
        if self._fill_wanted and not self.filling:
            self._fill_wanted = False
            self._start_filling()

    @property
    def filling(self) -> bool:
        """Whether a new catalog is being filled from the stored product files."""
        return self._filling is not None and self._filling.is_alive()

    def take_filled(self) -> StoreTakenIn | None:
        """What filling a new catalog came to, once."""
        filled, self._filled = self._filled, None
        return filled

    def stop_filling(self, timeout: float = 5.0) -> None:
        """The editor ends: the next start goes on with the files left."""
        self._stop_filling.set()
        if (thread := self._filling) is not None:
            thread.join(timeout)

    def _start_filling(self) -> None:
        from xknxeditor.app import running_tasks
        from xknxeditor.app.messages import S

        self._filling = running_tasks.start(
            S.FILLING_CATALOG,
            self._fill,
            name="catalog-filling",
            asks=False,
            cancel=self._stop_filling.set,
        )

    def _fill(self) -> None:
        """Without the IO lock, as the import of a download: the user goes on meanwhile."""
        from xknxeditor.prod.errors import ImportCancelled

        try:
            filled = self._service.take_in_store(
                cancel=self._stop_filling, taken_in=self._forget_products
            )
            if filled.taken or filled.failed:
                self._filled = filled
            if filled.taken and self.on_filled is not None:
                self.on_filled()
        except ImportCancelled:
            logger.info("filling the new catalog stopped; the next start goes on")
        except Exception:
            logger.warning("the new catalog was not filled", exc_info=True)
        finally:
            self._forget_products()

    # The clients of the online and the alternative catalog are made when first used: a snapshot
    # session (the project data worker) uses neither, and does not read their settings.

    @cached_property
    def _online_client(self) -> OnlineCatalogClient:
        """Manufacturer list from the KNX online catalog service (cached next to the db), named
        from the app's own master data."""
        from xknxeditor.app.master_data import master_xml_bytes
        from xknxeditor.app.plugins.catalog.online_catalog import OnlineCatalogClient

        return OnlineCatalogClient(
            self._catalog_path.parent, master_xml=master_xml_bytes
        )

    @cached_property
    def online_filters(self) -> OnlineFilters:
        """The market and product language the online catalog shows products for."""
        return OnlineFilters(self._online_client)

    @cached_property
    def alternative(self) -> AlternativeCatalogClient:
        from xknxeditor.app.plugins.catalog.alternative import AlternativeCatalogClient

        return AlternativeCatalogClient(self._catalog_path.parent)

    def import_alternative_product(
        self,
        data: bytes,
        *,
        differing: Callable[[DifferingProgram], None] | None = None,
    ) -> list[ProductSummary]:
        """Import verified download bytes on the UI thread; returns new product versions.
        ``differing`` as in :meth:`import_knxprod_data`.
        Refuse while a background project open/import is using the shared session."""
        if not self._io_lock.acquire(blocking=False):
            raise ValueError("catalog busy; an import or project open is in progress")
        try:
            return self.import_knxprod_data(data, differing=differing)
        finally:
            self._io_lock.release()

    @property
    def online_languages(self) -> list[str]:
        """The languages products are downloaded in (KNX language ids such as ``de-DE``): the
        preferred product language first, then the editor's languages."""
        from xknxeditor.app.i18n import get_locale
        from xknxeditor.app.plugins.catalog.online_catalog import download_languages

        if self._language:
            return [self._language]
        # The preferred product language first, then the editor's languages.
        first = product_language()
        return [first, *(c for c in download_languages(get_locale()) if c != first)]

    @property
    def online_language(self) -> str:
        """The first download language (KNX language id, e.g. ``de-DE``)."""
        return self.online_languages[0]

    def set_online_language(self, code: str) -> None:
        """Download in ``code`` only, for the rest of the session."""
        self._language = code

    def online_manufacturers(self) -> list[OnlineManufacturer] | None:
        """The cached online manufacturer list, or None when the cache is empty.

        Never touches the network: the panel reads this every frame."""
        return self._online_client.cached_manufacturers()

    def refresh_online_manufacturers(self) -> list[OnlineManufacturer]:
        """Download the manufacturer list now; raises OnlineCatalogError on failure."""
        return self._online_client.refresh_manufacturers()

    @property
    def io_lock(self) -> threading.RLock:
        """The re-entrant lock a background import holds while writing catalog + project data."""
        return self._io_lock

    @io_guarded(list)
    def get_products(self) -> list[ProductSummary]:
        """Cached product list for the browse panel, with the names in the product language. The
        same list until the catalog or the product language changes."""
        generation = self.generation
        wanted = (self.product_languages(), generation)
        if self._shown is not None and self._shown_for == wanted:
            return self._shown
        products = self._products
        if products is None:
            products = self._service.list_products()
            # A download is imported without the lock: a list read meanwhile may lack its products.
            if generation != self.generation:
                return self._in_language(products)
            self._products = products
        self._shown, self._shown_for = self._in_language(products), wanted
        self._product_index = None
        return self._shown

    def _in_language(self, products: list[ProductSummary]) -> list[ProductSummary]:
        """``products`` with their names in the product language, else their main names."""
        language = self.product_languages()
        return [product.in_language(language) for product in products]

    def find_product(self, product_ref_id: str) -> ProductSummary | None:
        """The catalog product ``product_ref_id`` (any of its versions), or ``None``."""
        products = self.get_products()
        if self._shown is not products:
            # The catalog is busy: what was read before, else try again next time.
            return (self._product_index or {}).get(product_ref_id)
        if self._product_index is None:
            index: dict[str, ProductSummary] = {}
            for product in products:
                index.setdefault(product.product_ref_id, product)
            self._product_index = index
        return self._product_index.get(product_ref_id)

    # The imports below take ``cancel``: once it is set, they stop with ``ImportCancelled`` before
    # anything is stored. ``progress`` reports the conversion of a product database (application
    # programs done, all).

    def import_knxprod(
        self, path: Path, *, cancel: threading.Event | None = None
    ) -> list[ProductSummary]:
        """Import a .knxprod file or a .vd1-.vd5 product database (converted with the app's master
        data); returns the newly added product versions."""
        data = _as_knxprod(path.read_bytes(), cancel=cancel)
        return self._import_knxprod_bytes(data, cancel=cancel)

    @staticmethod
    def knxprod_bytes(
        data: bytes,
        *,
        cancel: threading.Event | None = None,
        progress: Callable[[int, int], None] | None = None,
        left_out: Callable[[LeftOut], None] | None = None,
    ) -> bytes:
        """``data`` as ``.knxprod`` bytes: a ``.vd1``-``.vd5`` product database, an OpenKNX release
        and a KNX product XML are converted with the app's master data, a ``.knxprod`` is returned
        as is. Converting a big database takes
        minutes: call it on a worker thread, without the IO lock. ``left_out`` is called with each
        part that could not be converted."""
        return _as_knxprod(data, cancel=cancel, progress=progress, left_out=left_out)

    def import_knxprod_data(
        self,
        data: bytes,
        *,
        cancel: threading.Event | None = None,
        differing: Callable[[DifferingProgram], None] | None = None,
    ) -> list[ProductSummary]:
        """Import ``.knxprod`` bytes; returns the newly added product versions. ``differing``
        hears the hardware programs the catalog has from a project with other product data than
        ``data``."""
        return self._import_knxprod_bytes(data, cancel=cancel, differing=differing)

    def import_project_products(
        self,
        path: Path,
        *,
        cancel: threading.Event | None = None,
        progress: Callable[[int, int], None] | None = None,
        parsed_share: Callable[[float], None] | None = None,
        parsed: ParsedMembers | None = None,
        unreadable: Callable[[str], None] | None = None,
    ) -> list[ProductSummary]:
        """Ingest the product data embedded in a ``.knxproj`` (which omits ``Catalog.xml``), so the
        imported project's devices resolve their applications (see :meth:`import_project_archive`).
        ``parsed`` is what :meth:`parse_project_products` returned for it. An application
        program that cannot be read is left out: ``unreadable`` hears the hardware programs missing
        for it. Returns the newly added product versions."""
        return self.import_project_archive(
            path.read_bytes(),
            cancel=cancel,
            progress=progress,
            parsed_share=parsed_share,
            parsed=parsed,
            unreadable=unreadable,
        )

    def parse_project_products(
        self,
        path: Path,
        *,
        cancel: threading.Event | None = None,
        progress: Callable[[int, int], None] | None = None,
        parsed_share: Callable[[float], None] | None = None,
    ) -> ParsedMembers:
        """Parse the application programs of a ``.knxproj`` that the catalog lacks in helper
        processes, for :meth:`import_project_products` to store them later. The catalog does not
        change, so this needs no IO lock and may run beside other work (any thread)."""
        return self._service.parse_ahead(
            path.read_bytes(),
            cancel=cancel,
            progress=progress,
            parsed_share=parsed_share,
        )

    def import_project_archive(
        self,
        data: bytes,
        *,
        cancel: threading.Event | None = None,
        progress: Callable[[int, int], None] | None = None,
        parsed_share: Callable[[float], None] | None = None,
        parsed: ParsedMembers | None = None,
        unreadable: Callable[[str], None] | None = None,
    ) -> list[ProductSummary]:
        """Ingest product data a project carries (a ``.knxproj``, or the archive of an ``.xknx``
        project's product data): only programs the catalog lacks, or whose product file is gone,
        are added, and ``Catalog.xml`` may be missing. ``progress`` hears the application programs
        parsed, out of how many, ``parsed_share`` the share (0 to 1) of their XML parsed.
        ``unreadable`` hears the hardware programs missing because their application program cannot
        be read. Returns the newly added product versions."""
        return self._import_knxprod_bytes(
            data,
            require_catalog=False,
            cancel=cancel,
            progress=progress,
            parsed_share=parsed_share,
            parsed=parsed,
            unreadable=unreadable,
        )

    def read_ahead(
        self,
        files: Iterable[ListedFile],
        *,
        cancel: threading.Event,
        parsed_share: Callable[[float], None] | None = None,
    ) -> Iterator[tuple[ListedFile, ParsedMembers]]:
        """``files`` in their order, each with what :meth:`import_knxprod_contents` takes as
        ``parsed``: the application programs of several are read at the same time in helper
        processes (see :func:`.import_ahead.read_ahead`). The catalog does not change, and this
        needs no IO lock."""
        from xknxeditor.app.plugins.catalog.import_ahead import read_ahead

        return read_ahead(
            files, self._service, cancel=cancel, parsed_share=parsed_share
        )

    def import_knxprod_contents(
        self,
        source: Path | ProductFile,
        *,
        cancel: threading.Event | None = None,
        progress: Callable[[int, int], None] | None = None,
        parsed_share: Callable[[float], None] | None = None,
        parsed: ParsedMembers | None = None,
    ) -> ImportedProducts:
        """Import one product file (see :meth:`import_product_source_contents`; the files inside a
        ZIP: ``product_files``) and return every product version it provides, new or already in
        the catalog. Unlike :meth:`import_knxprod` (which returns only the newly added versions),
        this lets a re-import still list the file's products instead of dead-ending at "nothing
        new"."""
        return self.import_product_source_contents(
            source.read_bytes(),
            cancel=cancel,
            progress=progress,
            parsed_share=parsed_share,
            parsed=parsed,
        )

    def import_product_source_contents(
        self,
        data: bytes,
        master_xml: bytes | None = None,
        *,
        cancel: threading.Event | None = None,
        progress: Callable[[int, int], None] | None = None,
        parsed_share: Callable[[float], None] | None = None,
        parsed: ParsedMembers | None = None,
    ) -> ImportedProducts:
        """Ingest product data from any supported source: a ``.knxprod``, an OpenKNX release ZIP, a
        ``.vd1``-``.vd5`` product database, or a raw monolithic KNX product XML (OpenKNXproducer
        output). ``master_xml`` supplies the ``knx_master.xml`` the others do not embed, else the
        app's own. Returns every product version the source provides (new or already present).
        ``progress`` hears the conversion, ``parsed_share`` the share (0 to 1) of the application
        XML parsed. ``parsed`` is what :meth:`read_ahead` gave for the same file."""
        left_out: list[LeftOut] = []
        # Converted outside the lock (a product database takes long), stored under it.
        knxprod = _converted(
            data,
            master_xml=master_xml,
            cancel=cancel,
            progress=progress,
            left_out=left_out.append,
        )
        imported = self._import_contents(
            knxprod, cancel=cancel, parsed_share=parsed_share, parsed=parsed
        )
        return replace(imported, left_out=tuple(left_out))

    def _import_contents(
        self,
        data: bytes,
        *,
        cancel: threading.Event | None,
        parsed_share: Callable[[float], None] | None = None,
        parsed: ParsedMembers | None = None,
    ) -> ImportedProducts:
        """Store ``.knxprod`` bytes; every product version they provide (also the ones the catalog
        has from another file), and which are new."""
        differing: set[DifferingProgram] = set()
        with self._io_lock:
            # Asked of the file, not of the catalog's list: a version without a catalog item
            # (a product database converted without catalog entries) is in no list.
            try:
                products, new = self._service.import_knxprod_contents(
                    data,
                    cancel=cancel,
                    parsed_share=parsed_share,
                    parsed=parsed,
                    differing=differing.add,
                )
            finally:
                # Also after an error: it can come when the products are stored already.
                self._catalog_changed()
        # A version several catalog items name (each with its own text) is one version.
        products = list({_version_key(p): p for p in reversed(products)}.values())[::-1]
        products = self._in_language(products)
        return ImportedProducts(products, new, differing=frozenset(differing))

    def _import_knxprod_bytes(
        self,
        data: bytes,
        *,
        require_catalog: bool = True,
        cancel: threading.Event | None = None,
        progress: Callable[[int, int], None] | None = None,
        parsed_share: Callable[[float], None] | None = None,
        parsed: ParsedMembers | None = None,
        unreadable: Callable[[str], None] | None = None,
        differing: Callable[[DifferingProgram], None] | None = None,
    ) -> list[ProductSummary]:
        """Each product version (product and hardware program) new in the catalog."""
        if require_catalog:
            # Asked of the file, not of the catalog's list: that is empty while another thread
            # holds the lock, has what is imported beside this, and lacks a version without a
            # catalog item (a product database converted without catalog entries).
            try:
                products, new = self._service.import_knxprod_contents(
                    data,
                    cancel=cancel,
                    progress=progress,
                    parsed_share=parsed_share,
                    differing=differing,
                )
            finally:
                # Also after an error: it can come when the products are stored already.
                self._catalog_changed()
            return self._new_versions(self._in_language(products), new)
        known = {_version_key(p) for p in self.get_products()}
        try:
            self._service.import_knxprod(
                data,
                require_catalog=False,
                cancel=cancel,
                progress=progress,
                parsed_share=parsed_share,
                parsed=parsed,
                unreadable=unreadable,
            )
        finally:
            self._catalog_changed()
        products = self.get_products()
        return self._new_versions(products, {_version_key(p) for p in products} - known)

    @staticmethod
    def _new_versions(
        products: list[ProductSummary], new: Collection[tuple[str, str]]
    ) -> list[ProductSummary]:
        """Those of ``products`` whose version is among ``new``, each version once."""
        added: dict[tuple[str, str], ProductSummary] = {}
        for product in products:
            if (key := _version_key(product)) in new:
                added.setdefault(key, product)
        return [added[key] for key in sorted(added)]

    @io_guarded(lambda: None)
    def plan_delete_product(
        self,
        product_ref_id: str,
        hardware_program_id: str | None = None,
        *,
        needed: Collection[str] = (),
    ) -> ProductDeletion | None:
        """What deleting ``product_ref_id`` would remove, without changing anything; ``needed``
        as in :meth:`delete_product`."""
        return self._service.plan_product_deletion(
            product_ref_id, hardware_program_id, needed=needed
        )

    def delete_product(
        self,
        product_ref_id: str,
        hardware_program_id: str | None = None,
        *,
        needed: Collection[str] = (),
    ) -> ProductDeletion | None:
        """Delete a product from the local catalog, holding :attr:`io_lock` while it writes. One
        that came with a project without a catalog item only leaves the list while its hardware
        program or application program is among ``needed`` (``product_data_in_use`` of the
        project service)."""
        with self._io_lock:
            deletion = self._service.delete_product(
                product_ref_id, hardware_program_id, needed=needed
            )
            self._catalog_changed()
        return deletion

    def online_catalog_items(self, manufacturer_id: int) -> list[OnlineCatalogItem]:
        """Downloadable products a manufacturer offers in the online catalog (hits the network)."""
        items = self._online_client.catalog_items(manufacturer_id)
        self._browsed[manufacturer_id] = items
        return items

    def online_index(self) -> dict[int, list[OnlineCatalogItem]] | None:
        """The full cached product index (all manufacturers), or None if never built. No network."""
        return self._online_client.cached_index()

    def online_index_status(self) -> OnlineIndexStatus:
        """How many manufacturers/products are in the cached index, and when it was built."""
        return self._online_client.index_status()

    def online_index_progress(self) -> tuple[int, int] | None:
        """(done, total) manufacturers of the fetch of the index that runs now, or None."""
        return self._online_client.index_build_progress()

    def build_online_index(
        self,
        progress_cb: Callable[[int, int], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> OnlineIndexStatus:
        """Fetch the full product index anew (about 62 MB), or go on with one that was canceled or
        failed in part. Meant to run on a worker thread; see
        :meth:`OnlineCatalogClient.refresh_index`."""
        return self._online_client.refresh_index(progress_cb, should_cancel, renew=True)

    def search_online_products(
        self,
        query: str,
        limit: int | None = 300,
        show_hidden: bool = False,
        *,
        manufacturer_id: int | None = None,
    ) -> OnlineHits:
        """Flat cross-manufacturer product search over the cached index, of the products the
        market and language filters show, with how many they hide; with ``show_hidden`` of all.
        With ``manufacturer_id`` only among that manufacturer's; ``limit`` None gives every hit."""
        index = self._online_client.cached_index()
        if index and manufacturer_id is not None:
            index = {manufacturer_id: index.get(manufacturer_id, [])}
        if not index:
            return OnlineHits([], 0)
        return self.online_filters.search(index, query, limit, show_hidden=show_hidden)

    def download_online_products(
        self,
        catalog_item_ids: list[str],
        language_ids: list[str] | None = None,
        *,
        on_failure: Callable[[str, Exception], None] | None = None,
        requesting: Callable[
            [], contextlib.AbstractContextManager[None]
        ] = contextlib.nullcontext,
        differing: Callable[[DifferingProgram], None] | None = None,
    ) -> list[ProductSummary]:
        """Download a ``.knxprod`` for the given catalog items and import it; returns the new
        product versions.

        Defaults to the editor's languages (:attr:`online_languages`), with the variants of them
        the products offer (a manufacturer may label its texts "de" or "es-MX").

        The service refuses (400 Bad Request) a request that bundles a product without an
        application, such as a power supply, with any other product, although it hands out each of
        them on its own. A refused request for several items is therefore repeated per item. An
        item that fails on its own, in the download or in the import, is logged with its id, given
        to ``on_failure`` and skipped, so the others still arrive; the error is raised only when
        none of the items arrived. Each request to the service is made in a ``requesting``
        block, so a caller can let go of a lock meanwhile. ``differing`` as in
        :meth:`import_knxprod_data`."""
        from xknxeditor.app.plugins.catalog.online_catalog import (
            OnlineCatalogHTTPError,
            with_variants,
        )

        if language_ids is None:
            language_ids = with_variants(
                self.online_languages, self._offered_languages(catalog_item_ids)
            )
        try:
            with requesting():
                data = self._online_client.download_product(
                    catalog_item_ids, language_ids
                )
        except OnlineCatalogHTTPError as exc:
            if exc.http_status != 400 or len(catalog_item_ids) < 2:
                raise
            return self._download_item_by_item(
                catalog_item_ids, language_ids, on_failure, requesting, differing
            )
        return self._import_knxprod_bytes(data, differing=differing)

    def _download_item_by_item(
        self,
        catalog_item_ids: list[str],
        language_ids: list[str],
        on_failure: Callable[[str, Exception], None] | None,
        requesting: Callable[[], contextlib.AbstractContextManager[None]],
        differing: Callable[[DifferingProgram], None] | None,
    ) -> list[ProductSummary]:
        """Download and import each item on its own, skipping (and logging) the ones that fail."""
        added: list[ProductSummary] = []
        arrived = 0
        first_error: Exception | None = None
        for item_id in catalog_item_ids:
            try:
                with requesting():
                    data = self._online_client.download_product([item_id], language_ids)
                added += self._import_knxprod_bytes(data, differing=differing)
            except Exception as exc:  # a broken archive raises errors of many kinds
                logger.warning(
                    "Online catalog item %s could not be downloaded: %s", item_id, exc
                )
                if on_failure is not None:
                    on_failure(item_id, exc)
                first_error = first_error or exc
                continue
            arrived += 1
        if not arrived and first_error is not None:
            raise first_error
        return added

    def online_order_number(self, item_id: str) -> str:
        """The order number of an online product, as the products listed while browsing or the
        cached index give it; empty when they do not. No network."""
        listed = [
            *self._browsed.values(),
            *(self._online_client.cached_index() or {}).values(),
        ]
        return next(
            (
                item.order_number
                for items in listed
                for item in items
                if item.id == item_id
            ),
            "",
        )

    def _offered_languages(self, catalog_item_ids: list[str]) -> list[str]:
        """The text languages of the given catalog items, as the cached index or the products
        listed while browsing give them."""
        wanted = set(catalog_item_ids)
        offered: list[str] = []
        listed = [
            *(self._online_client.cached_index() or {}).values(),
            *self._browsed.values(),
        ]
        for items in listed:
            for item in items:
                if item.id in wanted:
                    offered += [c for c in item.languages if c not in offered]
        return offered

    @io_guarded(list)
    def hardware_programs(self, hardware_id: str) -> list[ProgramSummary]:
        """Every program of a hardware with the application it loads (cached)."""
        programs = self._programs.get(hardware_id)
        if programs is None:
            programs = self._service.list_hardware_programs(hardware_id)
            self._programs[hardware_id] = programs
        return programs

    @io_guarded(list)
    def replaces_versions(self, program_id: str) -> list[int]:
        """The application versions the program's application can update (cached)."""
        versions = self._replaces.get(program_id)
        if versions is None:
            versions = self._service.get_replaces_versions(program_id)
            self._replaces[program_id] = versions
        return versions

    @io_guarded(lambda: None)
    def get_program_application_id(self, program_id: str) -> str | None:
        """The application id a hardware program loads, whether or not a catalog item lists it."""
        return self._service.get_program_application_id(program_id)

    @io_guarded(lambda: False)
    def is_program_without_application(self, program_id: str) -> bool:
        """Whether a known hardware program loads no application (e.g. a power supply's)."""
        known = self._fact(
            "application", program_id, self._service.get_program_application_id
        )
        # Not kept without one: another editor can add it to the same catalog.
        return known is None and self._service.is_program_without_application(
            program_id
        )

    @io_guarded(lambda: "")
    def program_resolution_hint(self, program_ref: str) -> str:
        """A one-line diagnostic (for logs) on why a device program did not resolve: whether its
        manufacturer's product data is in the catalog and how many programs it holds - telling
        'not ingested' apart from an id mismatch."""
        mid = program_ref.split("_", 1)[0]
        present, count = self._service.manufacturer_catalog_status(mid)
        if not present:
            return f"manufacturer {mid} not in catalog (product data not ingested)"
        return (
            f"manufacturer {mid} present with {count} hardware program(s), "
            "none matching this ref (id mismatch)"
        )

    @io_guarded(lambda: None)
    def product_facts(self, hardware2program_ref_id: str) -> ProductFacts | None:
        """Mask version, KNX Secure flag, registration number/date and media of a product version
        (by its ``hardware2program_ref_id``); ``None`` while a background import holds the lock."""
        return self._service.product_facts(hardware2program_ref_id)

    def product_name(self, product: ProductSummary) -> str:
        """The name of ``product`` in the product language, where its file has a translation into
        it; else its main name. A new device shows it until it is renamed."""
        if text := product.translated_name(self.product_languages()):
            return text
        # The catalog may not have read the names of the file yet.
        # Not while a background import holds the catalog: the add does not wait for it.
        if self._io_lock.acquire(blocking=False):
            try:
                text = self._service.product_text(
                    product.hardware2program_ref_id,
                    product.product_ref_id,
                    product_text_languages(),
                )
            finally:
                self._io_lock.release()
            if text:
                return text
        return product.main_name or product.name or ""

    @io_guarded(lambda: None)
    def get_application(self, application_id: str) -> Application | None:
        # Localize device labels (parameter/tab/block names) to the preferred product language,
        # else the UI language, when the .knxprod ships it.
        return self._service.get_application(application_id, self.product_languages())

    def product_languages(self) -> str:
        """The ordered product languages, fixed for an isolated project snapshot."""
        return (
            self._snapshot_language
            if self._snapshot_language is not None
            else product_text_languages()
        )

    def snapshot_catalog(self) -> Callable[[], CatalogService]:
        """Capture a factory for a worker-owned catalog with independent sessions and lock."""
        return partial(
            CatalogService,
            self._service.path,
            parse_cache_dir=self._service.parse_cache_dir,
            snapshot_language=self.product_languages(),
        )

    def close_snapshot_catalog(self) -> None:
        """Release the worker catalog's pooled connections."""
        self._service.close()

    @io_guarded(lambda: None)
    def application_source(self, application_id: str) -> str | None:
        """What ``application_id`` is read from, in the current language; ``None`` when it is not
        in the catalog."""
        source = self._service.application_source(application_id)
        return None if source is None else f"{source}|{self.product_languages()}"

    @io_guarded(lambda: None)
    def _application_facts(self, application_id: str) -> ApplicationFacts | None:
        return self._service.application_facts(application_id)

    def unloaded_application(
        self, application_id: str, name: str, version: str, manufacturer_id: str
    ) -> Application:
        """``application_id`` known by its name and versions, parsed in the current language when
        first used (on any thread)."""
        language = self.product_languages()
        source = self._service.application_source(application_id)

        def load() -> Application:
            return self._service.load_application(application_id, language)

        return Application.unloaded(
            application_id,
            name,
            version,
            manufacturer_id,
            load,
            facts=partial(self._application_facts, application_id),
            source=ApplicationSource(
                Path(source.split("|", 1)[0]).stem,
                language,
                self._service.parse_cache_dir,
            )
            if source is not None
            else None,
        )

    @io_guarded(list)
    def find_products_for_application(
        self,
        *,
        manufacturer_id: str,
        application_number: int,
        application_version: int | None = None,
        mask_version: str | None = None,
    ) -> list[ProductSummary]:
        """Catalog products matching an application id read off a device (for recover)."""
        return self._service.find_products_for_application(
            manufacturer_id=manufacturer_id,
            application_number=application_number,
            application_version=application_version,
            mask_version=mask_version,
        )

    @io_guarded(lambda: False)
    def requires_download_plugin(self, hardware2program_id: str) -> bool:
        """Whether a product's hardware may only be programmed with the manufacturer's plugin."""
        return self._hardware(hardware2program_id)[0]

    def factory_image(self, hardware2program_id: str) -> FactoryData | None:
        """The image devices of a hardware program leave the factory with (its
        ``LoadedImage``) and its stamp, or ``None`` when the product has no image. Not skipped while an import
        runs: a download must not go without it."""
        images = self._factory_images  # an import puts a new dict in its place
        if hardware2program_id not in images:
            images[hardware2program_id] = self._service.get_factory_image(
                hardware2program_id
            )
        return images[hardware2program_id]

    def second_application(self, hardware2program_id: str) -> Application | None:
        """The second application program of a hardware program (its PEI program, loaded with
        the application), or ``None`` when it has none. Not skipped while an import runs: a
        download must not go without it."""
        applications = self._second_applications  # as in factory_image
        if hardware2program_id not in applications:
            applications[hardware2program_id] = self._service.get_second_application(
                hardware2program_id
            )
        return applications[hardware2program_id]

    @io_guarded(lambda: False)
    def hardware_is_ip_enabled(self, hardware2program_id: str) -> bool:
        """Whether a product's hardware is an IP device (``IsIPEnabled``)."""
        return self._hardware(hardware2program_id)[1]

    @io_guarded(lambda: None)
    def product_text(self, hardware2program_id: str, product_ref_id: str) -> str | None:
        """The product's own text (``Product/@Text`` of its hardware data), which can differ
        from the name of its catalog entry; ``None`` when the product file lacks it."""
        from xknxeditor.prod import parse_hardware_xml
        from xknxeditor.prod.archive import Archive

        source = self.get_product_source(product_ref_id, hardware2program_id)
        if source is None:
            return None
        path, manufacturer = source
        with Archive(path, require_catalog=False) as archive:
            hardware = parse_hardware_xml(archive.get_hardware_xml(manufacturer))
        product = hardware.products.get(product_ref_id)
        return product.name if product is not None else None

    def hardware_is_powerline_repeater(self, hardware2program_id: str) -> bool:
        """Read the repeater capability from the program's original hardware data."""
        from xknxeditor.prod import parse_hardware_xml
        from xknxeditor.prod.archive import Archive

        source = self.get_program_source(hardware2program_id)
        if source is None:
            raise ValueError("Powerline hardware data is missing")
        path, manufacturer = source
        with Archive(path, require_catalog=False) as archive:
            hardware = parse_hardware_xml(archive.get_hardware_xml(manufacturer))
        for hardware_id, programs in hardware.hardware_to_program.items():
            if hardware2program_id in programs:
                return hardware.hardware[hardware_id].raw.is_power_line_repeater
        raise ValueError("Powerline hardware program is missing")

    @io_guarded(lambda: (None, None))
    def rf_capabilities(
        self, hardware2program_id: str
    ) -> tuple[str | None, str | None]:
        """The KNX RF capabilities of a hardware program, as its ``RFTxCapabilities`` and
        ``RFRxCapabilities`` name them (e.g. ``Ready``, ``ReadyFastSlow``); ``None`` when it has
        none or the catalog lacks it. Read from the product's archive, cached."""
        cached = self._rf_capabilities.get(hardware2program_id)
        if cached is not None:
            return cached
        from xknxeditor.prod import parse_hardware_xml
        from xknxeditor.prod.archive import Archive

        result: tuple[str | None, str | None] = (None, None)
        source = self.get_program_source(hardware2program_id)
        if source is not None:
            path, manufacturer = source
            with Archive(path, require_catalog=False) as archive:
                hardware = parse_hardware_xml(archive.get_hardware_xml(manufacturer))
            program = hardware.programs.get(hardware2program_id)
            if program is not None:
                raw = program.raw
                result = (
                    _capability_name(raw.rftx_capabilities),
                    _capability_name(raw.rfrx_capabilities),
                )
        self._rf_capabilities[hardware2program_id] = result
        return result

    @io_guarded(lambda: None)
    def ip_config(self, hardware2program_id: str) -> str | None:
        """Who sets the IP configuration of a product's application: "Tool" or "Custom"
        (``IPConfig``); ``None`` when the catalog lacks it."""
        return self._service.get_ip_config(hardware2program_id)

    @io_guarded(lambda: set[str]())
    def coupler_capabilities(self, hardware2program_id: str) -> set[str]:
        """The coupler capabilities of a hardware program (e.g. ``SecurityProxy``)."""

        def read(program_id: str) -> set[str] | None:
            if self.program_media(program_id) is None:
                return None
            return self._service.coupler_capabilities(program_id)

        return set(self._fact("coupler_capabilities", hardware2program_id, read) or ())

    @io_guarded(lambda: None)
    def program_media(self, hardware2program_id: str) -> tuple[set[str], bool] | None:
        """The media a hardware program supports and whether it is a coupler; None when the
        catalog lacks the program."""
        found = self._fact("media", hardware2program_id, self._service.program_media)
        return None if found is None else (set(found[0]), found[1])

    @io_guarded(dict)
    def program_roles(
        self, hardware2program_ids: list[str]
    ) -> dict[str, tuple[bool, str]]:
        """Per hardware program the catalog has: whether its hardware is a coupler, and the
        mask version of its application."""
        return self._facts_of(
            "roles",
            hardware2program_ids,
            self._service.program_roles,
            # Without a mask version: another editor can add the application.
            complete=lambda role: bool(role[1]),
        )

    @io_guarded(dict)
    def program_power(
        self, hardware2program_ids: list[str]
    ) -> dict[str, tuple[float | None, bool, bool]]:
        """Per hardware program the catalog has: its hardware's bus current (mA, None for
        none), whether it is a power supply, and whether it is a coupler."""
        return self._facts_of(
            "power", hardware2program_ids, self._service.program_power
        )

    @io_guarded(lambda: False)
    def has_application(self, application_id: str) -> bool:
        """Whether a hardware program in the catalog loads ``application_id``."""
        return self._service.has_application(application_id)

    @io_guarded(lambda: None)
    def get_program_source(self, program_id: str) -> tuple[str, str] | None:
        """Return ``(knxprod_path, manufacturer_id)`` for a hardware program id, or ``None``
        (cached)."""
        if program_id not in self._sources:
            self._sources[program_id] = self._service.get_program_source(program_id)
        return self._sources[program_id]

    @io_guarded(lambda: None)
    def get_product_source(
        self, product_id: str, program_id: str
    ) -> tuple[str, str] | None:
        """As :meth:`get_program_source`, but the file that has the product itself: a variant
        (e.g. a color) can come in another file than its hardware program (cached)."""
        key = (product_id, program_id)
        if key not in self._product_sources:
            self._product_sources[key] = self._service.get_product_source(*key)
        return self._product_sources[key]

    @io_guarded(lambda: False)
    def has_product(self, product_id: str) -> bool:
        """Whether the catalog has the product itself, not only its hardware program."""
        return self._service.has_product(product_id)

    @io_guarded(lambda: False)
    def has_product_file(self, program_id: str) -> bool:
        """Whether the catalog has a hardware program and its product file is there."""
        source = self.get_program_source(program_id)
        return source is not None and os.path.exists(source[0])

    @io_guarded(lambda: None)
    def product_archive(
        self, program_id: str, product_id: str | None = None
    ) -> bytes | None:
        """A ``.knxprod`` with the product data of a hardware program (its manufacturer's and its
        application program's), ``None`` for an unknown program; with ``product_id`` from the
        file that has this product. Raises :class:`OSError` or
        :class:`~xknxeditor.prod.errors.ArchiveError` when none can be made, a
        :class:`~xknxeditor.catalog.core.product_members.NoCatalogError` when the product data
        comes from a project without ``Catalog.xml``."""
        return self._service.product_archive(program_id, product_id)

    def refresh(self) -> None:
        self._catalog_changed()

    def _catalog_changed(self) -> None:
        """Products were added, replaced or deleted."""
        self._factory_images = {}
        self._second_applications = {}
        self._forget_products()

    def _forget_products(self) -> None:
        """Read the products anew. What a download was given stays while a damaged catalog is
        filled again, which lacks the product meanwhile."""
        # (copies: a download on another thread may add to them meanwhile)
        images, applications = (
            self._factory_images.copy(),
            self._second_applications.copy(),
        )
        self._factory_images = {k: v for k, v in images.items() if v}
        self._second_applications = {k: v for k, v in applications.items() if v}
        self._products = None
        self._shown = None
        self._product_index = None
        self._programs = {}
        self._replaces = {}
        self._sources = {}
        self._product_sources = {}
        self._rf_capabilities = {}
        self._facts = {}
        # Last: what is read for the new count is not from before.
        self.generation += 1

    def _fact[T](
        self,
        kind: str,
        key: str,
        read: Callable[[str], T | None],
        complete: Callable[[T], bool] = lambda _fact: True,
    ) -> T | None:
        """What ``read`` gives for ``key`` (a hardware program), read once until the catalog
        changes: the views ask after every edit of the project, for every product in it. None,
        for one the catalog lacks, and what is not ``complete`` is not kept: another editor can
        add the rest to the same catalog."""
        # The import of a download, which runs without the lock, puts a new dict in its place:
        # an answer from before it ends in the old one.
        facts = self._facts
        fact = facts.get((kind, key))
        if fact is None and (fact := read(key)) is not None and complete(fact):
            facts[kind, key] = fact
        return cast("T | None", fact)

    def _hardware(self, hardware2program_id: str) -> tuple[bool, bool]:
        """Whether a product's hardware needs the manufacturer's plugin for a download, and
        whether it is an IP device."""

        def read(hardware_id: str) -> tuple[bool, bool] | None:
            hardware = self._service.get_hardware(hardware_id)
            if hardware is None:
                return None
            return bool(hardware.no_download_without_plugin), bool(
                hardware.is_ip_enabled
            )

        hardware_id = hardware2program_id.split("_HP-", 1)[0]
        return self._fact("hardware", hardware_id, read) or (False, False)

    def _facts_of[T](
        self,
        kind: str,
        program_ids: list[str],
        read: Callable[[list[str]], dict[str, T]],
        complete: Callable[[T], bool] = lambda _fact: True,
    ) -> dict[str, T]:
        """:meth:`_fact` of several programs, without those the catalog lacks."""
        facts = {
            program_id: self._fact(
                kind, program_id, lambda p: read([p]).get(p), complete
            )
            for program_id in program_ids
        }
        return {
            program_id: fact for program_id, fact in facts.items() if fact is not None
        }
