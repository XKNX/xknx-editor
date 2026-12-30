from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

from xknxeditor.app.plugins.recover.service import RecoverEntry, RecoverService
from xknxeditor.app.plugins.recover.tests.matching_support import (
    Catalog,
    master_data,
    product,
)
from xknxeditor.catalog import DifferingProgram
from xknxeditor.recover import AppId


class Alternative:
    def __init__(self) -> None:
        self.ids = ["one"]
        self.downloads: list[str] = []
        self.queries: list[tuple[Any, ...]] = []
        self.refresh_error: Exception | None = None
        self.download_error: Exception | None = None

    def load_cache(self) -> None:
        pass

    def refresh(self) -> None:
        if self.refresh_error:
            raise self.refresh_error

    def find_application(self, *args: Any) -> list[Any]:
        self.queries.append(args)
        return [SimpleNamespace(id=key) for key in self.ids]

    def download(self, key: str) -> bytes:
        self.downloads.append(key)
        if self.download_error:
            raise self.download_error
        return key.encode()


class FetchCatalog(Catalog):
    def __init__(self) -> None:
        super().__init__()
        self.alternative = Alternative()
        self.io_lock = threading.RLock()
        self.imports: list[bytes] = []
        self.official: list[int] = []
        # The hardware programs an import finds kept from a project.
        self.kept: list[str] = []

    @staticmethod
    def knxprod_bytes(data: bytes) -> bytes:
        # An older tool's product database ("db:" here) is converted to a product file.
        return data.removeprefix(b"db:")

    def import_knxprod_data(
        self, data: bytes, *, differing: Callable[[DifferingProgram], None]
    ) -> None:
        assert self.io_lock._is_owned()  # type: ignore[attr-defined]
        self.imports.append(data)
        for program in self.kept:
            differing(DifferingProgram(program, kept=True))
        self.items.append(product(data.decode(), ref="same"))

    def get_products(self) -> list[Any]:
        return [summary for summary, _facts in self.items]

    def online_catalog_items(self, manufacturer_id: int) -> list[Any]:
        self.official.append(manufacturer_id)
        return []


def setup() -> tuple[RecoverService, FetchCatalog]:
    catalog = FetchCatalog()
    service = RecoverService(
        SimpleNamespace(
            catalog=catalog, connection=SimpleNamespace(master=master_data())
        )
    )
    entry = RecoverEntry("1.1.5", 0x0013, app_id=AppId("M-0002", 0x6322, 0x23))
    service.entries = [entry, replace(entry, address="1.1.6")]
    for e in service.entries:
        service._identify_catalog(e)
    return service, catalog


def online_item(
    item_id: str,
    number: int = 0x6322,
    version: int = 0x23,
    manufacturer: int = 2,
    downloadable: bool = True,
) -> Any:
    from xknxeditor.app.plugins.catalog.online_catalog import OnlineCatalogItem

    return OnlineCatalogItem(
        item_id,
        item_id,
        item_id,
        downloadable,
        manufacturer_id=manufacturer,
        application_manufacturer_id=manufacturer,
        application_number=number,
        application_version=version,
    )


def official_fetch(service: RecoverService) -> None:
    from xknxeditor.app.plugins.catalog.online_catalog import OnlineCatalogError

    service._fetch_manufacturer(
        service.entries[0].app_id.manufacturer_id, OnlineCatalogError
    )
    service._reidentify_unresolved()
