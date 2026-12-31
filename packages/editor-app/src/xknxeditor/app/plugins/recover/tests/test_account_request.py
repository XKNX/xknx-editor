"""The request for an account for the alternative catalog appears only for the devices that are
still without their application after both catalogs were asked, and names them."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from xknxeditor.app.i18n import in_locale
from xknxeditor.app.languages import LANGUAGES
from xknxeditor.app.plugins.catalog.alternative import AlternativeCatalogError
from xknxeditor.app.plugins.catalog.online_catalog import OnlineCatalogError
from xknxeditor.app.plugins.recover.messages import S
from xknxeditor.app.plugins.recover.service import RecoverEntry, RecoverService
from xknxeditor.app.plugins.recover.tests.catalog_fetch_support import (
    FetchCatalog,
    online_item,
    setup,
)
from xknxeditor.app.plugins.recover.tests.matching_support import product
from xknxeditor.recover import AppId

_APP = AppId("M-0002", 0x6322, 0x23)
_ABB = AppId("M-0002", 0x6400, 0x10)
_GIRA = AppId("M-0007", 0x1234, 0x2A)


class _Log:
    def __init__(self) -> None:
        self.errors: list[dict[str, Any]] = []

    def info(self, _event: str, **_: Any) -> None: ...

    def error(self, _event: str, **details: Any) -> None:
        self.errors.append(details)


class _Online(FetchCatalog):
    """Two catalogs: ``offered`` is what the online one has by application, ``known`` the
    applications of the alternative one, which needs an account."""

    def __init__(self) -> None:
        super().__init__()
        self.offered: dict[AppId, list[str]] = {}
        self.known: dict[AppId, list[str]] = {}
        self.requests: list[list[str]] = []
        self.offline: set[int] = set()
        self.order: list[str] = []
        self.alternative.find_application = self._find  # type: ignore[method-assign]
        self.alternative.download_error = AlternativeCatalogError(
            "configure login", code="NO_ACCOUNT"
        )

    def _find(self, manufacturer: str, number: int, version: int, _masks: Any) -> Any:
        self.order.append("alternative")
        return [
            online_item(key)
            for key in self.known.get(AppId(manufacturer, number, version), [])
        ]

    def refresh(self) -> None: ...

    def online_catalog_items(self, manufacturer_id: int) -> list[Any]:
        self.order.append("online")
        self.official.append(manufacturer_id)
        if manufacturer_id in self.offline:
            raise OnlineCatalogError("no network")
        return [
            online_item(
                key, app.application_number, app.application_version, manufacturer_id
            )
            for app, keys in self.offered.items()
            if int(app.manufacturer_id[2:], 16) == manufacturer_id
            for key in keys
        ]

    def download_online_products(self, item_ids: list[str], **_: Any) -> list[Any]:
        self.requests.append(list(item_ids))
        for app, keys in self.offered.items():
            for key in keys:
                if key in item_ids:
                    self.items.append(
                        product(
                            key,
                            number=app.application_number,
                            version=app.application_version,
                            manufacturer=app.manufacturer_id,
                        )
                    )
        return [object() for _ in item_ids]


def _scanned(*apps: AppId) -> tuple[RecoverService, _Online, _Log]:
    """The devices 1.1.1, 1.1.2, … with ``apps``, which only the alternative catalog knows."""
    service, _catalog = setup()
    catalog = _Online()
    service._api.catalog = catalog  # type: ignore[misc]
    log = _Log()
    service._log = log  # type: ignore[assignment]
    catalog.known = {app: [f"alt-{app.application_number:04X}"] for app in apps}
    service.entries = [
        RecoverEntry(f"1.1.{index}", 0x0013, app_id=app)
        for index, app in enumerate(apps, start=1)
    ]
    for entry in service.entries:
        service._identify_catalog(entry)
    return service, catalog, log


def _request(*devices: str) -> str:
    return "\n".join([S.CATALOG_LOGIN_REQUIRED, *devices])


def test_no_request_when_the_online_catalog_delivers_everything() -> None:
    service, catalog, log = _scanned(_APP, _APP)
    catalog.offered = {_APP: ["online"]}
    service._autofetch()
    assert all(entry.state == S.STATE_FOUND for entry in service.entries)
    assert service.fetch_error == ""
    assert log.errors == []
    # Each catalog was asked as before, the alternative one first.
    assert catalog.order == ["alternative", "alternative", "online"]
    assert catalog.alternative.downloads == ["alt-6322"]
    assert catalog.requests == [["online"]]


def test_the_request_names_the_open_devices_with_their_application() -> None:
    service, catalog, log = _scanned(_APP, _ABB, _GIRA)
    catalog.offered = {_APP: ["online"]}
    service._autofetch()
    assert service.fetch_error == _request(
        "1.1.2: M-0002, application 6400, version 1.0",
        "1.1.3: M-0007, application 1234, version 2.10",
    )
    assert [details["source"] for details in log.errors] == ["alternative catalog"]


def test_the_manufacturer_is_named_as_in_the_master_data() -> None:
    service, _catalog, _log = _scanned(_APP)
    service._api.connection.master.manufacturers["M-0002"] = "ABB"  # type: ignore[union-attr]
    service._autofetch()
    assert "1.1.1: ABB, application 6322, version 2.3" in service.fetch_error


def test_a_device_the_alternative_catalog_does_not_have_is_not_named() -> None:
    service, catalog, _log = _scanned(_APP, _GIRA)
    del catalog.known[_GIRA]
    service._autofetch()
    assert service.fetch_error == _request(
        "1.1.1: M-0002, application 6322, version 2.3"
    )


def test_a_device_with_several_fitting_products_is_not_named() -> None:
    service, catalog, _log = _scanned(_APP)
    catalog.offered = {_APP: ["one", "two"]}
    service._autofetch()
    assert service.entries[0].state == S.STATE_AMBIGUOUS
    assert service.fetch_error == ""


def test_a_device_that_only_got_another_version_is_named() -> None:
    other = replace(_APP, application_version=0x22)
    service, catalog, _log = _scanned(_APP, other)
    del catalog.known[other]
    catalog.offered = {other: ["online"]}
    service._autofetch()
    assert service.entries[0].match_reason.startswith("different_version")
    assert service.fetch_error == _request(
        "1.1.1: M-0002, application 6322, version 2.3"
    )


def test_a_product_downloaded_before_the_account_was_missing_does_not_ask_for_one() -> (
    None
):
    """Another download would not help a device whose product was delivered and does not fit."""
    service, catalog, _log = _scanned(_APP, _GIRA)
    catalog.known = {_APP: ["a"], _GIRA: ["b"]}

    def download(key: str) -> bytes:
        if key == "a":
            return b"a"
        raise AlternativeCatalogError("configure login", code="NO_ACCOUNT")

    catalog.alternative.download = download  # type: ignore[method-assign]
    catalog.import_knxprod_data = lambda data, **_: None  # type: ignore[method-assign]
    service._autofetch()
    assert service.fetch_error == _request(
        "1.1.2: M-0007, application 1234, version 2.10"
    )


@pytest.mark.parametrize(
    "devices,more",
    [(10, None), (11, "and 1 more device"), (13, "and 3 more devices")],
)
def test_a_long_list_is_cut(devices: int, more: str | None) -> None:
    service, _catalog, _log = _scanned(*[_APP] * devices)
    service._autofetch()
    named = [
        f"1.1.{index}: M-0002, application 6322, version 2.3" for index in range(1, 11)
    ]
    assert service.fetch_error == _request(*named, *([more] if more else []))


def test_the_request_can_be_written_in_every_language() -> None:
    service, _catalog, _log = _scanned(*[_APP] * 12)
    for language in LANGUAGES:
        with in_locale(language.code):
            service._forget_fetch_messages()
            service._autofetch()
            lines = service.fetch_error.splitlines()
            assert lines[0] == S.CATALOG_LOGIN_REQUIRED
            assert len(lines) == 12
            assert all(part in lines[1] for part in ("1.1.1", "M-0002", "6322", "2.3"))
            assert "2" in lines[-1] and "%" not in service.fetch_error


def test_the_online_catalogs_error_is_shown_with_the_request() -> None:
    service, catalog, _log = _scanned(_APP, _GIRA)
    catalog.offline = {2, 7}
    service._autofetch()
    assert service.fetch_error == "M-0002: no network\nM-0007: no network\n" + _request(
        "1.1.1: M-0002, application 6322, version 2.3",
        "1.1.2: M-0007, application 1234, version 2.10",
    )


def test_an_unexpected_error_of_the_online_catalog_keeps_the_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The error ends the fetch: devices of the next manufacturer were not looked for."""
    service, catalog, _log = _scanned(_APP, _GIRA)

    def broken(manufacturer_id: int) -> list[Any]:
        raise RuntimeError("broken cache")

    monkeypatch.setattr(catalog, "online_catalog_items", broken)
    service._autofetch()
    assert service.fetch_error == "catalog: broken cache\n" + _request(
        "1.1.1: M-0002, application 6322, version 2.3"
    )
    assert not service.busy and service.fetch_status == ""


@pytest.mark.parametrize("stopped_at", ["alternative", 2, 7])
def test_after_stop_only_devices_asked_for_online_are_named(
    monkeypatch: pytest.MonkeyPatch, stopped_at: str | int
) -> None:
    service, catalog, _log = _scanned(_APP, _GIRA)
    ask, download = catalog.online_catalog_items, catalog.alternative.download

    def online(manufacturer_id: int) -> list[Any]:
        if manufacturer_id == stopped_at:
            service.stop()
        return ask(manufacturer_id)

    def alternative(key: str) -> bytes:
        if stopped_at == "alternative":
            service.stop()
        return download(key)

    monkeypatch.setattr(catalog, "online_catalog_items", online)
    monkeypatch.setattr(catalog.alternative, "download", alternative)
    service._autofetch()
    assert service.fetch_error == (
        _request("1.1.1: M-0002, application 6322, version 2.3")
        if stopped_at == 7
        else ""
    )


def test_the_window_never_sees_a_part_of_the_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _catalog, _log = _scanned(_APP, _GIRA)
    seen: list[str] = []
    monkeypatch.setattr(
        RecoverService,
        "__setattr__",
        lambda self, name, value: (
            seen.append(value) if name == "fetch_error" else None,
            object.__setattr__(self, name, value),
        )[1],
    )
    service._autofetch()
    assert seen == [service.fetch_error]
