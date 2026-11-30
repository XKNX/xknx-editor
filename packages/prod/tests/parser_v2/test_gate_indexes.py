"""The compact gate indexes preserve the placement maps and survive parse-cache pickling."""

import io
import pickle
import re
from pathlib import Path
from typing import cast

import pytest

from xknxeditor.prod import parse_application_xml
from xknxeditor.prod.loader import load
from xknxeditor.prod.parse_cache import _CompactPickler
from xknxeditor.prod.parser_v2.dynamic import DynamicTreeBuilder, DynamicUI, _GateIndex

_FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.mark.parametrize(
    "fixture",
    sorted((*_FIXTURES.glob("*_application.xml"), *_FIXTURES.glob("*.knxprod"))),
    ids=lambda p: p.stem,
)
def test_gate_indexes_round_trip(
    fixture: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected: list[dict[str, frozenset[str]]] = []
    init = _GateIndex.__init__

    def capture(
        self: _GateIndex,
        placements: dict[str, set[str]],
        ids: list[str],
        numbers: dict[str, int],
    ) -> None:
        expected.append({key: frozenset(gates) for key, gates in placements.items()})
        init(self, placements, ids, numbers)

    monkeypatch.setattr(_GateIndex, "__init__", capture)
    if fixture.suffix == ".knxprod":
        (app,) = load(fixture).applications.values()
    else:
        xml = fixture.read_bytes()
        manufacturer = re.search(rb'<Manufacturer RefId="(M-[0-9A-F]{4})"', xml)
        assert manufacturer is not None
        (app,) = parse_application_xml(xml, manufacturer[1].decode())
    program, tree = app.resolved()
    parameter, objects, modules = expected
    ui = DynamicUI(program, tree_builder=tree)

    data = io.BytesIO()
    _CompactPickler(data).dump(tree)
    restored = cast("DynamicTreeBuilder", pickle.loads(data.getvalue()))
    cached_ui = DynamicUI(program, tree_builder=restored)
    for builder, evaluator in ((tree, ui), (restored, cached_ui)):
        assert builder.parameter_gates.as_dict() == parameter
        assert builder.object_gates.as_dict() == objects
        assert evaluator.gated_modules() == modules
        for lookup, mapping in (
            (evaluator.parameter_gates, parameter),
            (evaluator.object_gates, objects),
            (evaluator.module_gates, modules),
        ):
            assert {key: lookup(key) for key in mapping} == mapping
            assert lookup("not-a-ref") == frozenset()
        for ref in builder.idx.parameter_refs:
            later = ui.later_union_members(ref)
            assert evaluator.later_union_members(ref) == later
            assert evaluator.union_member_covered(
                ref, later
            ) == ui.union_member_covered(ref, later)

    assert cached_ui.ui() == ui.ui()
    assert cached_ui.active_parameter_ref_ids() == ui.active_parameter_ref_ids()
    assert (
        cached_ui.active_parameter_driven_com_object_ref_ids()
        == ui.active_parameter_driven_com_object_ref_ids()
    )
    assert cached_ui.encode_to_memory() == ui.encode_to_memory()
