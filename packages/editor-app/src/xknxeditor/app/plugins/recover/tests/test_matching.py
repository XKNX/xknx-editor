"""Recovery catalog matching uses device capabilities and keeps layout variants visible."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from xknxeditor.app.plugins.recover.matching import catalog_candidates
from xknxeditor.app.plugins.recover.service import RecoverEntry, RecoverService
from xknxeditor.app.plugins.recover.tests.matching_support import (
    Catalog,
    identify,
    master_data,
    product,
    project_with,
)
from xknxeditor.recover import AppId


@pytest.mark.parametrize(
    "number,version,mask",
    [
        (0x6326, 0x21, "MV-0012"),
        (0x6327, 0x23, "MV-0012"),
        (0x6327, 0x12, "MV-0012"),
        (0x6322, 0x23, "MV-0012"),
        (0x3202, 0x21, "MV-0011"),
        (0x9702, 0x13, "MV-0013"),
    ],
)
def test_reported_application_ids(number: int, version: int, mask: str) -> None:
    candidates = catalog_candidates(
        Catalog(product(number=number, version=version, mask=mask)),
        AppId("M-0002", number, version),
        "MV-0013",
        master_data(),
    )
    assert len(candidates) == 1
    assert candidates[0].mask_version == mask
    assert candidates[0].match_reason == (
        "exact" if mask == "MV-0013" else "compatible_mask"
    )


def test_exact_version_precedes_exact_mask_and_all_variants_survive() -> None:
    catalog = Catalog(
        product("wrong-version", mask="MV-0013", version=0x24),
        product("a", mask="MV-0011", ref="same"),
        product("b", mask="MV-0012", ref="same"),
        product("a", mask="MV-0011", ref="same"),
    )
    service, entry = identify(catalog, master=master_data())
    assert entry.candidates == 2 and entry.ambiguous and not entry.selected
    assert {c.mask_version for c in entry.catalog_candidates} == {"MV-0011", "MV-0012"}
    service.choose_candidate(entry.address, 1)
    assert entry.hardware2program_ref_id == "HP-b"
    assert entry.match_reason == "compatible_mask"
    assert not entry.selected
    assert entry.mask_version == 0x0013
    assert "MV-0013" in service.entry_detail(
        entry
    ) and "MV-0012" in service.entry_detail(entry)


def test_exact_mask_wins_within_same_version() -> None:
    _, entry = identify(
        Catalog(product(), product("exact", mask="MV-0013")), master=master_data()
    )
    assert entry.candidates == 1 and entry.selected and not entry.ambiguous
    assert entry.match_reason == "exact" and entry.product_name == "exact"


@pytest.mark.parametrize("mask,medium", [(0x0013, "MT-0"), (0x1013, "MT-1")])
def test_hardware_medium_not_definition_mask_decides(mask: int, medium: str) -> None:
    _, entry = identify(
        Catalog(
            product("tp", mask="MV-0011"), product("pl", mask="MV-0011", medium="MT-1")
        ),
        mask=mask,
        master=master_data(),
    )
    assert entry.candidates == 1 and entry.selected and not entry.ambiguous
    assert entry.catalog_candidates[0].mediums == (medium,)


def test_unknown_medium_is_not_a_conflict() -> None:
    _, entry = identify(Catalog(product(medium=None)), master=master_data())
    assert entry.recoverable


@pytest.mark.parametrize("mask", [0x0010, 0x0701])
def test_no_reverse_or_unrelated_compatibility(mask: int) -> None:
    _, entry = identify(Catalog(product()), mask=mask, master=master_data())
    assert not entry.recoverable


def test_no_inferred_transitive_compatibility() -> None:
    _, entry = identify(Catalog(product(mask="MV-0010")), master=master_data())
    assert not entry.recoverable


def test_missing_master_keeps_exact_matches_only() -> None:
    service, entry = identify(Catalog(product(), product("exact", mask="MV-0013")))
    assert entry.product_name == "exact" and entry.selected
    assert not entry.compatibility_checked
    assert "unavailable" in service.entry_detail(entry)
    _, missing = identify(Catalog(product()))
    assert not missing.recoverable


def test_wrong_version_is_last_resort_and_requires_confirmation() -> None:
    _, entry = identify(Catalog(product(version=0x24)), master=master_data())
    assert entry.recoverable and entry.ambiguous and not entry.selected
    assert entry.match_reason == "different_version_compatible_mask"


def test_medium_conflict_rejected_even_for_exact_mask() -> None:
    _, entry = identify(
        Catalog(product(mask="MV-0013", medium="MT-1")), master=master_data()
    )
    assert not entry.recoverable


def test_unrelated_manufacturers_and_numbers_do_not_match() -> None:
    _, entry = identify(
        Catalog(product(manufacturer="M-0001"), product(number=0x6323)),
        master=master_data(),
    )
    assert not entry.recoverable


def test_candidate_change_guards() -> None:
    service, entry = identify(Catalog(product()), master=master_data())
    with pytest.raises(ValueError, match="out of range"):
        service.choose_candidate(entry.address, -1)
    project = project_with(entry.address)
    service._api.project = project  # type: ignore[assignment]
    entry.applied, entry.session = True, 1
    with pytest.raises(ValueError, match="in the open project"):
        service.choose_candidate(entry.address, 0)
    # Deleted there.
    project.devices, project.revision = [], 1
    service.choose_candidate(entry.address, 0)
    # Added to another project than the one open now.
    entry.applied = True
    project.download_generation = 2
    service.choose_candidate(entry.address, 0)


def test_candidates_are_named_in_the_product_language_in_an_order_of_their_own() -> (
    None
):
    catalog = Catalog(product("Actuator"), product("Button"))
    _, before = identify(catalog, master=master_data())
    # Sorted by these names, the button would be first and preselected.
    catalog.translations = {"Actuator": "Schaltaktor", "Button": "Drucktaster"}
    _, entry = identify(catalog, master=master_data())
    assert [c.product_name for c in entry.catalog_candidates] == [
        "Schaltaktor",
        "Drucktaster",
    ]
    assert [c.product_ref_id for c in entry.catalog_candidates] == [
        c.product_ref_id for c in before.catalog_candidates
    ]
    assert entry.product_name == "Schaltaktor"
    assert entry.catalog_candidates[0].label.startswith("Schaltaktor | ")


def test_a_product_without_a_name_shows_its_order_number() -> None:
    summary, facts = product("one")
    _, entry = identify(
        Catalog((replace(summary, name=None), facts)), master=master_data()
    )
    assert entry.product_name == "one"


def test_a_recovered_device_gets_the_name_in_the_product_language(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app import languages
    from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
        _project_with_device,
    )
    from xknxeditor.recover import RecoveredDevice, RecoveredParameters

    catalog, project, _ = _project_with_device(tmp_path)
    try:
        texts = {"de-DE": "Tasterschnittstelle 2fach"}
        monkeypatch.setattr(
            catalog._service,  # pyright: ignore[reportPrivateUsage]
            "product_text",
            lambda _program, _product, language: texts.get(language),
        )
        monkeypatch.setattr(languages, "_product_language", "de-DE")
        service = RecoverService(
            SimpleNamespace(
                catalog=catalog,
                project=project,
                connection=SimpleNamespace(master=None),
            )
        )
        entry = RecoverEntry("1.1.50", 0x07B0, app_id=AppId("M-0008", 0x7072, 0x21))
        service.entries = [entry]
        service._identify_catalog(entry)
        assert entry.application is not None
        entry.recovered = RecoveredDevice(
            address="1.1.50",
            application_id=entry.application.id,
            device_address=0x1132,
            group_addresses=[],
            links=[],
            group_objects={},
            parameters=RecoveredParameters(values={}, unknown=[]),
        )
        assert service._add_recovered(entry), entry.error
        device = project.find_device_by_address("1.1.50")
        assert device is not None and device.name == "Tasterschnittstelle 2fach"
        # It also has the product's data, as a device added from the catalog.
        info = project.get_device_info(device.node_id)
        (product,) = catalog.get_products()
        assert info is not None and product.order_number and product.manufacturer_name
        assert info.product_name == "Tasterschnittstelle 2fach"
        assert info.order_number == product.order_number
        assert info.manufacturer_name == product.manufacturer_name
    finally:
        project.close()
