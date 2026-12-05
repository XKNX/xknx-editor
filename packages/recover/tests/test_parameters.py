"""End-to-end parameter recovery against a real application (Gira fixture).

Encodes known values into the application's memory image with the forward encoder,
then recovers them from those bytes and asserts they round-trip. This proves the
best-effort decoder inverts the encoder for the reliable (integer / enum) types.
"""

from __future__ import annotations

import gc
from pathlib import Path

import pytest

from xknxeditor.prod import load
from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer
from xknxeditor.recover.parameters import recover_parameters
from xknxeditor.recover.recover import com_object_ref_by_number

_FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "prod"
    / "tests"
    / "fixtures"
    / "gira_2gang_button_interface.knxprod"
)


@pytest.fixture(scope="module")
def application():  # type: ignore[no-untyped-def]
    if not _FIXTURE.exists():
        pytest.skip(f"fixture missing: {_FIXTURE}")
    registry = load(str(_FIXTURE))
    return next(iter(registry.applications.values()))


def test_recover_editable_integer_parameter(application) -> None:  # type: ignore[no-untyped-def]
    seconds_ref = f"{application.id}_P-505_R-107"

    ui = application.dynamic_ui()
    assert ui is not None
    ui.set_parameter_ref(seconds_ref, "17")
    segments = ui.encode_to_memory()

    recovered = recover_parameters(application, segments)
    assert recovered.values[seconds_ref] == "17"


def test_the_collector_is_paused_while_a_search_runs(application) -> None:  # type: ignore[no-untyped-def]
    ui = application.dynamic_ui()
    assert ui is not None
    segments = ui.encode_to_memory()
    enabled: list[bool] = []

    def cancel() -> bool:
        enabled.append(gc.isenabled())
        return False

    gc.enable()
    recover_parameters(application, segments, cancel=cancel)
    assert enabled
    assert not any(enabled)
    assert gc.isenabled()


def test_recover_module_parameters_yields_instance_qualified_refs(application) -> None:  # type: ignore[no-untyped-def]
    # The Gira app is module-heavy; encoding its defaults and recovering must
    # produce instance-qualified module parameter refs (containing "_MI-"), proving
    # the per-instance module decode path runs and maps to qualified refs.
    ui = application.dynamic_ui()
    assert ui is not None
    segments = ui.encode_to_memory()
    recovered = recover_parameters(application, segments)
    module_refs = [ref for ref in recovered.values if "_MI-" in ref]
    assert module_refs, "expected module-instance-qualified parameter refs"


def test_com_object_ref_by_number_is_populated(application) -> None:  # type: ignore[no-untyped-def]
    mapping = com_object_ref_by_number(application)
    assert mapping  # the application defines com objects
    # Every value is a com object reference id of this application.
    assert all(ref_id.startswith(application.id) for ref_id in mapping.values())


def test_seeded_ui_yields_com_object_mapping(application) -> None:  # type: ignore[no-untyped-def]
    from xknxeditor.recover.recover import seed_dynamic_ui

    # Seeding with a recovered structural value must still yield a mapping (module
    # instances materialised from the seeded state, not just the defaults).
    ui = seed_dynamic_ui(application, {f"{application.id}_P-1_R-15": "1"})
    assert ui is not None
    mapping = com_object_ref_by_number(application, ui)
    assert mapping
    assert all(ref_id.startswith(application.id) for ref_id in mapping.values())


def test_segment_sizes_match_encoded_seed_lengths(application) -> None:  # type: ignore[no-untyped-def]
    # Recover sizes its read-back from ``segment_sizes()`` instead of the encoded seeds, so
    # that a single default that cannot be encoded (which makes ``encode_to_memory_masked``
    # raise) no longer blanks out the whole read-only scan. The two must agree on every
    # segment length for the sizing to stay correct.
    ui = application.dynamic_ui()
    assert ui is not None
    sizes = ui.segment_sizes()
    encoded = {
        seg_id: len(data)
        for seg_id, (data, _mask) in ui.encode_to_memory_masked().items()
    }
    assert sizes == encoded
    assert any(size > 0 for size in sizes.values())

    """Every defined com object number resolves to a reference id.

    The parameter-driven UI may not expose objects a device can still link (optional
    channels on System B). ``com_object_ref_by_number`` must fall back to the
    application's static com object references so recovered links to those numbers
    are not dropped when rebuilding the group communication tables."""
    from xknxeditor.recover.recover import com_object_ref_by_number

    indexer = ApplicationIndexer(application.program)
    defined = {
        co.number
        for ref in indexer.com_object_refs.values()
        if (co := indexer.com_objects.get(ref.ref_id)) is not None
    }
    mapping = com_object_ref_by_number(application)
    assert defined
    assert defined <= set(mapping), sorted(defined - set(mapping))


def test_recovery_decodes_again_with_the_values_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Which parameter owns a memory field depends on the values (the active alternative of
    # a union): decoded with the defaults only the selector is found, decoded with it the
    # alternative's value too.
    from types import SimpleNamespace
    from typing import Any, cast

    import xknxeditor.recover.parameters as parameters
    import xknxeditor.recover.recover as recover

    class UI:
        project_code_page: str | None = None
        # One ref per parameter, none hidden: none comes after another. No calculations.
        indexer = SimpleNamespace(
            parameter_refs={},
            parameters={},
            module_defs={},
            calculations_for_l=lambda _ref_id: (),
            calculations_for_r=lambda _ref_id: (),
        )
        selector_param_refs: frozenset[str] = frozenset({"R-selector"})
        allocation_param_refs: frozenset[str] = frozenset()

        def __init__(self, seeded: dict[str, str]) -> None:
            self.seeded = seeded

        def later_union_members(self, _ref_id: str) -> set[str]:
            return set()

        def local_ref_id(self, ref_id: str) -> str:
            return ref_id

        def assigned_from(self) -> dict[str, str]:
            return {}

        def active_parameter_ref_ids(self) -> frozenset[str]:
            # The selector, and the alternative it shows.
            if self.seeded.get("R-selector") == "1":
                return frozenset({"R-selector", "R-alternative"})
            return frozenset({"R-selector", "R-default"})

        def decode_stored_parameters(self, *_args: object) -> dict[str, str | None]:
            if self.seeded.get("R-selector") == "1":
                return {"P-selector": "1", "P-alternative": "7"}
            return {"P-selector": "1", "P-default": "3"}

        def decode_module_parameters(self, *_args: object) -> dict[str, str | None]:
            return {}

        def encode_to_memory(self) -> dict[str, bytes]:
            # As the (empty) memory read: nothing left to correct.
            return {}

        def recalculate(
            self,
            _refs: object,
            *,
            stored: bool = False,
            written: set[str] | None = None,
            unmatched: list[str] | None = None,
        ) -> dict[str, tuple[str | None, str | None]]:
            # The values were read from the device.
            assert stored
            return {}

    seeds: list[dict[str, str]] = []

    def seed(
        _application: object, values: dict[str, str], _code_page: object, **_kw: object
    ) -> UI:
        seeds.append(dict(values))
        return UI(dict(values))

    monkeypatch.setattr(recover, "seed_dynamic_ui", seed)
    monkeypatch.setattr(parameters, "_fixed_values", lambda _app, _ui: {})
    monkeypatch.setattr(
        parameters,
        "_parameter_to_refs",
        lambda _app: {
            "P-selector": ["R-selector"],
            "P-alternative": ["R-alternative"],
            "P-default": ["R-default"],
        },
    )
    application = cast(
        Any,
        SimpleNamespace(
            dynamic_ui=lambda: UI({}),
            # No code segments: none a download fills.
            program=SimpleNamespace(dynamic=None, static=SimpleNamespace(code=None)),
        ),
    )
    recovered = recover_parameters(application, {})
    assert recovered.values == {"R-selector": "1", "R-alternative": "7"}
    # Defaults first, then the values read, until they no longer change (the calculations seed
    # the same values once more).
    distinct = [seed for n, seed in enumerate(seeds) if not n or seed != seeds[n - 1]]
    assert distinct[:2] == [
        {"R-selector": "1", "R-default": "3"},
        {"R-selector": "1", "R-alternative": "7"},
    ]
