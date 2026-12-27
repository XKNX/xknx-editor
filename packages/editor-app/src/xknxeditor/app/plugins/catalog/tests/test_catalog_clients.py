"""The online and the alternative catalog clients are made when first used."""

from __future__ import annotations

from typing import TYPE_CHECKING

from xknxeditor.app.plugins.catalog import alternative
from xknxeditor.app.plugins.catalog.alternative import (
    AlternativeCatalogClient,
    AlternativeSettings,
)
from xknxeditor.app.plugins.catalog.filters import OnlineFilters
from xknxeditor.app.plugins.catalog.online_catalog import OnlineCatalogClient
from xknxeditor.app.plugins.catalog.service import CatalogService

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _count_settings_reads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    reads: list[int] = []
    load = AlternativeSettings.load.__func__  # pyright: ignore[reportFunctionMemberAccess]

    def counted(cls: type[AlternativeSettings]) -> AlternativeSettings:
        reads.append(1)
        return load(cls)

    monkeypatch.setattr(alternative.AlternativeSettings, "load", classmethod(counted))
    return reads


def test_a_snapshot_session_makes_no_catalog_clients(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _count_settings_reads(monkeypatch)

    catalog = CatalogService(tmp_path / "c.xknxcatalog", snapshot_language="de-DE")

    assert reads == []
    assert (
        not {"_online_client", "online_filters", "alternative"} & vars(catalog).keys()
    )


def test_the_catalog_clients_are_made_once_on_first_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _count_settings_reads(monkeypatch)
    catalog = CatalogService(tmp_path / "c.xknxcatalog")

    assert reads == []
    assert isinstance(catalog.alternative, AlternativeCatalogClient)
    assert catalog.alternative is catalog.alternative
    assert reads == [1]
    assert isinstance(catalog.online_filters, OnlineFilters)
    assert isinstance(
        catalog._online_client,  # pyright: ignore[reportPrivateUsage]
        OnlineCatalogClient,
    )
    assert catalog.online_filters is catalog.online_filters
