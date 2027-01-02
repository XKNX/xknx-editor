from __future__ import annotations

import threading
from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any

from xknxeditor.app.plugins.recover.service import RecoverEntry, RecoverService
from xknxeditor.catalog.core.products import ProductFacts, ProductSummary
from xknxeditor.prod.master import MasterData, parse_master_xml
from xknxeditor.recover import AppId


def master_data() -> MasterData:
    return parse_master_xml(b"""<KNX xmlns="http://knx.org/xml/project/23">
      <MasterData Id="MD-1" Version="1" Signature="QUJD"><MaskVersions>
        <MaskVersion Id="MV-0010" Name="Basic" MaskVersion="16" ManagementModel="Bcu1" MediumTypeRefId="MT-0"/>
        <MaskVersion Id="MV-0011" Name="Old" MaskVersion="17" ManagementModel="Bcu1" MediumTypeRefId="MT-0">
          <DownwardCompatibleMasks><DownwardCompatibleMask RefId="MV-0010"/></DownwardCompatibleMasks>
        </MaskVersion>
        <MaskVersion Id="MV-0012" Name="Older" MaskVersion="18" ManagementModel="Bcu1" MediumTypeRefId="MT-0"/>
        <MaskVersion Id="MV-0013" Name="New" MaskVersion="19" ManagementModel="Bcu1" MediumTypeRefId="MT-0">
          <DownwardCompatibleMasks><DownwardCompatibleMask RefId="MV-0011"/><DownwardCompatibleMask RefId="MV-0012"/></DownwardCompatibleMasks>
        </MaskVersion>
        <MaskVersion Id="MV-1013" Name="Powerline" MaskVersion="4115" ManagementModel="Bcu1" MediumTypeRefId="MT-1">
          <DownwardCompatibleMasks><DownwardCompatibleMask RefId="MV-0011"/></DownwardCompatibleMasks>
        </MaskVersion>
      </MaskVersions></MasterData></KNX>""")


def product(
    key: str = "one",
    *,
    mask: str = "MV-0012",
    version: int = 0x23,
    number: int = 0x6322,
    medium: str | None = "MT-0",
    manufacturer: str = "M-0002",
    ref: str | None = None,
) -> tuple[ProductSummary, ProductFacts]:
    return (
        ProductSummary(
            ref or f"P-{key}",
            f"HP-{key}",
            key,
            key,
            f"{manufacturer}_A-{number:04X}-{version:02X}-{key}",
            manufacturer,
            "Manufacturer",
            version,
        ),
        ProductFacts(mask, False, None, None, (medium,) if medium else ()),
    )


class Catalog:
    def __init__(self, *items: tuple[ProductSummary, ProductFacts]) -> None:
        self.items = list(items)
        self.io_lock = threading.RLock()
        # Counts the changes, as the catalog service does.
        self.generation = 0
        # The names in the product language, by the product's own name.
        self.translations: dict[str, str] = {}

    def find_products_for_application(self, **query: Any) -> list[ProductSummary]:
        return [
            p
            for p, _ in self.items
            if p.manufacturer_id == query["manufacturer_id"]
            and f"_A-{query['application_number']:04X}-" in (p.application_id or "")
        ]

    def product_facts(self, program_id: str) -> ProductFacts:
        return next(f for p, f in self.items if p.hardware2program_ref_id == program_id)

    def product_name(self, product: ProductSummary) -> str:
        name = product.name or ""
        return self.translations.get(name, name)

    def add(self, *items: tuple[ProductSummary, ProductFacts]) -> None:
        self.items.extend(items)
        self.generation += 1

    def get_application(self, app_id: str) -> Any:
        return SimpleNamespace(id=app_id)


def project_with(*addresses: str) -> Any:
    """An open project, as far as Recover looks at it, with a device at each address."""
    return SimpleNamespace(
        is_open=False,
        download_generation=1,
        revision=0,
        io_lock=threading.RLock(),
        reading=lambda: nullcontext(True),
        devices=[
            SimpleNamespace(
                node_id=node_id, individual_address=address, display_name="", app=None
            )
            for node_id, address in enumerate(addresses, start=1)
        ],
        unloaded_devices=[],
    )


def identify(
    catalog: Any, mask: int = 0x0013, master: MasterData | None = None
) -> tuple[RecoverService, RecoverEntry]:
    service = RecoverService(
        SimpleNamespace(
            catalog=catalog,
            connection=SimpleNamespace(master=master),
            project=SimpleNamespace(is_open=False, download_generation=0),
        )
    )
    entry = RecoverEntry("1.1.5", mask, app_id=AppId("M-0002", 0x6322, 0x23))
    service.entries = [entry]
    service._identify_catalog(entry)
    return service, entry
