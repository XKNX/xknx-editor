"""Choosing the product of a device already read: its result is worked out again for that product
from what a snapshot holds, with no bus."""

from __future__ import annotations

import threading
from typing import Any

import pytest

from xknxeditor.app.plugins.recover import service as recover_service
from xknxeditor.app.plugins.recover.messages import S
from xknxeditor.app.plugins.recover.service import (
    RecoverEntry,
    RecoverService,
    Verification,
)
from xknxeditor.app.plugins.recover.tests.choose_product_support import (
    _image,
    _imported,
    _Products,
)
from xknxeditor.app.tests.waiting import wait_until
from xknxeditor.download.preflight import PreflightReport

# A channel, and its delay, which only a channel in use shows: both in one property.


def _finish(service: RecoverService) -> None:
    wait_until(lambda: not service.busy, "the end of the search")
    service.poll()


def _result(entry: RecoverEntry) -> tuple[str | None, bool, str]:
    assert entry.recovered is not None
    return entry.product_ref_id, entry.recovered.parameters.complete, entry.state


def test_the_result_is_worked_out_for_the_chosen_product() -> None:
    service, entry = _imported(_Products(a=_image(9), b=_image(7)))
    assert _result(entry) == ("P-a", False, S.STATE_INCOMPLETE)
    entry.error = "could not be added as the first product"
    entry.verify_error = "no answer"
    entry.verification = Verification.of(PreflightReport((), ()))
    service.choose_candidate("1.1.5", 1)
    _finish(service)
    assert _result(entry) == ("P-b", True, S.STATE_RECOVERED)
    assert entry.hardware2program_ref_id == "HP-b"
    assert entry.error is entry.verification is entry.verify_error is None
    # The first product again: its own result, not the last one.
    entry.selected = True
    service.choose_candidate("1.1.5", 0)
    _finish(service)
    assert _result(entry) == ("P-a", False, S.STATE_INCOMPLETE)
    assert entry.recovered is not None
    assert entry.recovered.parameters.differing_bytes == 1
    # The choice does not change what the user selected.
    assert entry.selected


def test_the_result_stays_when_the_products_do_not_differ() -> None:
    service, entry = _imported(_Products(a=_image(9), b=_image(9)))
    assert entry.recovered is not None
    before = entry.recovered.parameters
    entry.verification = checked = Verification.of(PreflightReport((), ()))
    service.choose_candidate("1.1.5", 1)
    assert not service.busy
    assert entry.product_ref_id == "P-b" and entry.recovered.parameters is before
    # Verify compared the group communication, which is the same.
    assert entry.verification is checked


def test_search_again_uses_the_factory_image_of_the_snapshot() -> None:
    # The catalog's product leaves the factory with another delay than the device read.
    service, entry = _imported(_Products(a=_image(9)), factory=_image(7))
    service.start_search_again()
    _finish(service)
    assert _result(entry) == ("P-a", True, S.STATE_RECOVERED)


def test_an_older_snapshot_is_searched_with_the_factory_image_of_the_product() -> None:
    service, entry = _imported(_Products(a=_image(7)))
    service.start_search_again()
    _finish(service)
    assert _result(entry) == ("P-a", True, S.STATE_RECOVERED)


def test_products_alike_are_worked_out_when_the_snapshot_was_read_with_another() -> (
    None
):
    service, entry = _imported(
        _Products(a=_image(9), b=_image(9)), delay=9, factory=_image(7)
    )
    assert _result(entry) == ("P-a", False, S.STATE_INCOMPLETE)
    service.choose_candidate("1.1.5", 1)
    _finish(service)
    assert _result(entry) == ("P-b", True, S.STATE_RECOVERED)


def test_the_product_stays_when_the_result_cannot_be_worked_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, entry = _imported(_Products(a=_image(9), b=_image(7)))

    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("cannot be decoded")

    monkeypatch.setattr(recover_service, "search_again", fail)
    service.choose_candidate("1.1.5", 1)
    _finish(service)
    assert _result(entry) == ("P-a", False, S.STATE_INCOMPLETE)
    assert "cannot be decoded" in service.entry_detail(entry)


def test_a_device_added_during_the_search_keeps_its_product(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, entry = _imported(_Products(a=_image(9), b=_image(7)))
    go_on = threading.Event()
    real = recover_service.search_again

    def search(*args: Any, **kwargs: Any) -> Any:
        assert go_on.wait(60)
        return real(*args, **kwargs)

    monkeypatch.setattr(recover_service, "search_again", search)
    service.choose_candidate("1.1.5", 1)
    with pytest.raises(ValueError, match="still running"):
        service.choose_candidate("1.1.5", 0)
    entry.applied, entry.session = True, 1
    go_on.set()
    _finish(service)
    assert _result(entry) == ("P-a", False, S.STATE_INCOMPLETE)


def test_a_product_of_another_application_needs_a_new_scan() -> None:
    service, entry = _imported(_Products(a=_image(9), b=_image(7)))
    entry.catalog_candidates[1] = recover_service.replace(
        entry.catalog_candidates[1], application_id="M-00FA_A-0009-01-FFFF"
    )
    with pytest.raises(ValueError, match="another application program"):
        service.choose_candidate("1.1.5", 1)
    assert entry.product_ref_id == "P-a" and not service.busy
