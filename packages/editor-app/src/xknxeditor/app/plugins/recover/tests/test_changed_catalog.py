"""Products that come into the catalog while the Recover window is open are found without reading
the devices again."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from xknxeditor.app.plugins.recover.messages import S
from xknxeditor.app.plugins.recover.service import RecoverEntry, RecoverService
from xknxeditor.app.plugins.recover.tests.choose_product_support import (
    _image,
    _imported,
    _Products,
)
from xknxeditor.app.plugins.recover.tests.matching_support import (
    Catalog,
    identify,
    master_data,
    product,
)
from xknxeditor.recover import RecoveredDevice, RecoveredParameters, snapshots_json


def _scanned(*items: Any) -> tuple[RecoverService, Catalog]:
    """A device of mask 0013 with application version 23 after a scan."""
    catalog = Catalog(*items)
    service, _ = identify(catalog, master=master_data())
    return service, catalog


def _tick(service: RecoverService) -> RecoverEntry:
    service.match_changed_catalog()
    end = time.monotonic() + 20
    while service.busy:
        assert time.monotonic() < end, "timed out"
        time.sleep(0.002)
    assert service.fetch_error == ""
    return service.entries[0]


def _refs(entry: RecoverEntry) -> list[str]:
    return [candidate.product_ref_id for candidate in entry.catalog_candidates]


def test_a_catalog_item_comes_before_a_product_of_a_project() -> None:
    summary, facts = product("a")
    _, entry = identify(
        Catalog((replace(summary, has_catalog_item=False), facts), product("b")),
        master=master_data(),
    )
    assert _refs(entry) == ["P-b", "P-a"]
    assert entry.product_ref_id == "P-b"


def test_a_device_not_in_the_catalog_gets_the_product_imported_since() -> None:
    service, catalog = _scanned()
    assert service.entries[0].state == S.STATE_NO_APP
    catalog.add(product("one"))
    entry = _tick(service)
    assert (entry.product_ref_id, entry.state) == ("P-one", S.STATE_FOUND)
    assert entry.selected and entry.recoverable


def test_an_unchanged_catalog_and_another_product_change_nothing() -> None:
    service, catalog = _scanned(product("one"))
    before = service.entries[0]
    assert _tick(service) is before
    catalog.add(product("other", number=0x1111))
    assert _tick(service) is before


def test_a_further_product_can_be_chosen_and_the_present_one_stays() -> None:
    service, catalog = _scanned(product("two"))
    catalog.add(product("one"))
    entry = _tick(service)
    assert _refs(entry) == ["P-one", "P-two"]
    assert (entry.product_ref_id, entry.state) == ("P-two", S.STATE_AMBIGUOUS)
    assert entry.ambiguous and entry.selected
    service.choose_candidate(entry.address, 0)
    # The choice of the user stays as well.
    catalog.add(product("zero"))
    entry = _tick(service)
    assert (entry.product_ref_id, len(entry.catalog_candidates)) == ("P-one", 3)


def test_the_right_version_replaces_another_one() -> None:
    service, catalog = _scanned(product("old", version=0x22))
    assert service.entries[0].match_reason.startswith("different_version")
    catalog.add(product("right"))
    entry = _tick(service)
    assert (entry.product_ref_id, entry.state) == ("P-right", S.STATE_FOUND)


def test_a_device_in_the_open_project_stays_as_it_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, catalog = _scanned()
    before = service.entries[0]
    monkeypatch.setattr(service, "is_applied", lambda _entry: True)
    catalog.add(product("one"))
    assert _tick(service) is before


def test_an_import_at_work_is_waited_for() -> None:
    service, catalog = _scanned()
    catalog.add(product("one"))
    taken, done = threading.Event(), threading.Event()

    def hold() -> None:
        with catalog.io_lock:
            taken.set()
            done.wait(20)

    importing = threading.Thread(target=hold)
    importing.start()
    try:
        assert taken.wait(20)
        service.match_changed_catalog()
        assert not service.busy
    finally:
        done.set()
        importing.join()
    assert _tick(service).product_ref_id == "P-one"


def _during_the_match(
    monkeypatch: pytest.MonkeyPatch, service: RecoverService, action: Callable[[], None]
) -> None:
    """``action`` happens once, while the devices are matched again."""
    matched = service._matched_again
    pending = [action]

    def match(entry: RecoverEntry) -> RecoverEntry:
        result = matched(entry)
        if pending:
            pending.pop()()
        return result

    monkeypatch.setattr(service, "_matched_again", match)


def test_devices_that_come_meanwhile_are_kept_and_matched_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, catalog = _scanned()
    other = replace(service.entries[0], address="1.1.6")

    def another() -> None:
        service.entries = [other]

    _during_the_match(monkeypatch, service, another)
    catalog.add(product("one"))
    assert _tick(service) is other
    entry = _tick(service)
    assert (entry.address, entry.product_ref_id) == ("1.1.6", "P-one")


def test_nothing_is_added_to_the_project_while_matching(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The device would be noted as added only on the entry that is replaced."""
    service, _catalog = _scanned(product("one"))
    applied: list[bool] = []
    monkeypatch.setattr(service, "advance", lambda: None)
    monkeypatch.setattr(service, "_auto_apply", lambda: applied.append(True))
    service._api.project.io_lock = threading.RLock()  # type: ignore[misc]
    service.working = True
    service.poll()
    assert applied == []
    service.working = False
    service.poll()
    assert applied == [True]


def test_a_failed_match_is_told_and_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    service, catalog = _scanned()
    before = service.entries[0]

    def failing(_entry: RecoverEntry) -> RecoverEntry:
        raise ValueError("broken file")

    monkeypatch.setattr(service, "_matched_again", failing)
    catalog.add(product("one"))
    service.match_changed_catalog()
    end = time.monotonic() + 20
    while service.busy:
        assert time.monotonic() < end, "timed out"
        time.sleep(0.002)
    assert "broken file" in service.fetch_error
    assert service.entries == [before]


def test_a_device_of_a_snapshot_keeps_what_was_read() -> None:
    catalog = _Products(red=_image(7))
    items, catalog.items = catalog.items, []
    service, entry = _imported(catalog)
    read = entry.recovered
    assert read is not None and entry.application is None
    assert entry.state == S.STATE_NO_APP
    catalog.add(*items)
    entry = _tick(service)
    assert entry.product_ref_id == "P-red" and entry.application is not None
    assert entry.recovered is not None and entry.recovered.factory_image is not None
    assert entry.recovered.property_values == read.property_values
    assert entry.state == S.STATE_INCOMPLETE


def test_an_imported_snapshot_is_not_matched_twice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It is matched with the present catalog on import: a second time would only hold the
    catalog, and refuse the next edit over MCP."""
    catalog = _Products(red=_image(7))
    catalog.generation = 3
    service, _ = _imported(catalog)
    # A match would never end, so it could not be missed.
    monkeypatch.setattr(service, "_match_again", lambda: None)
    service.match_changed_catalog()
    assert not service.busy


def test_an_imported_snapshot_leaves_the_other_devices_to_be_matched() -> None:
    service, catalog = _scanned()
    other = replace(service.entries[0], address="1.1.6")
    device = RecoveredDevice(
        address="1.1.7",
        application_id="A-none",
        device_address=0x1107,
        group_addresses=[],
        links=[],
        group_objects={},
        parameters=RecoveredParameters(values={}, unknown=[]),
        mask_version=0x0013,
    )
    service.entries = [other]
    catalog.add(product("one"))
    assert service.import_snapshot(snapshots_json([device]), "site.json") == 1
    entry = _tick(service)
    assert (entry.address, entry.product_ref_id) == ("1.1.6", "P-one")


def test_a_device_read_can_take_a_product_imported_since() -> None:
    catalog = _Products(red=_image(7), blue=_image(7))
    (blue,) = [i for i in catalog.items if i[0].product_ref_id == "P-blue"]
    catalog.items.remove(blue)
    service, before = _imported(catalog)
    catalog.add(blue)
    entry = _tick(service)
    assert _refs(entry) == ["P-blue", "P-red"]
    assert (entry.product_ref_id, entry.state) == ("P-red", before.state)
    assert entry.recovered is before.recovered and entry.selected == before.selected


def test_a_device_read_keeps_a_product_deleted_since() -> None:
    catalog = _Products(red=_image(7), blue=_image(7))
    service, before = _imported(catalog)
    assert before.product_ref_id == "P-blue"
    catalog.items = [i for i in catalog.items if i[0].product_ref_id == "P-red"]
    catalog.generation += 1
    assert _tick(service) is before
