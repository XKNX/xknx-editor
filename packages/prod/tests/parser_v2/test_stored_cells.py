"""What encoding and decoding work out once per application stays with it: the bytes where
settings are stored, the writes and the decoded values of module instances, the local ids of
qualified refs. A result handed out cannot change what later calls hand out, and nothing of an
application is kept once it is gone.
"""

from __future__ import annotations

import gc

from packages.prod.tests.parser_v2.stored_cells_support import (
    _FIRST,
    _MD,
    _OWN,
    _SECOND,
    _SEGMENT,
    _SWITCH,
    _XML,
    _ui,
)
from xknxeditor.namespaces.intermediate import ModuleDef
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI


def test_the_stored_cells_hold_the_applications_and_the_instances_refs() -> None:
    cells = _ui().stored_parameter_cells()
    assert cells[(_SEGMENT, 0)] == {_FIRST, _SECOND}
    assert cells[(_SEGMENT, 1)] == {_SWITCH}
    assert cells[(_SEGMENT, 2)] == {_OWN}


def test_a_changed_result_leaves_the_next_one_as_it_was() -> None:
    ui = _ui()
    cells = ui.stored_parameter_cells()
    # The sets cannot be changed in place: what a caller makes of them is its own.
    for key in cells:
        cells[key] |= {"changed"}
    again = ui.stored_parameter_cells()
    assert again[(_SEGMENT, 2)] == {_OWN}
    assert again[(_SEGMENT, 0)] == {_FIRST, _SECOND}
    assert all(isinstance(refs, frozenset) for refs in again.values())


def test_nothing_of_an_application_is_kept_once_it_is_gone() -> None:
    ui = _ui()
    md = ui.indexer.module_defs[_MD]
    assert md.static.parameters is not None
    # The module definition and its parameters (which cannot be weakly referenced), by
    # identity and type.
    watched = {id(md): ModuleDef, id(md.static.parameters.choice): list}
    ui.set_parameter_ref(_SWITCH, "1")
    ui.set_parameter_ref(_SECOND, "7")
    segments = ui.encode_to_memory()
    assert segments[_SEGMENT] == b"\x07\x01\x04"
    assert ui.decode_module_parameters(segments, {})[_SECOND] == "7"
    assert ui.local_ref_id(_SECOND) == f"{_MD}_UP-3_R-3"
    assert ui.stored_parameter_cells()[(_SEGMENT, 2)] == {_OWN}
    del ui, md, segments
    gc.collect()
    objects = gc.get_objects()
    assert not any(watched.get(id(o)) is type(o) and o is not objects for o in objects)


def _ui_with_two_instances() -> DynamicUI:
    """The application with a second instance two bytes on, where its union shares the byte of
    the application's own parameter."""
    second = (
        f'<Module Id="{_MD}_M-2" RefId="{_MD}" Name="Channel 2">'
        f'<NumericArg RefId="{_MD}_A-1" Value="2" /></Module>'
    )
    xml = _XML.replace("</Module>", "</Module>" + second, 1)
    return DynamicUI(parse_application_xml(xml.encode(), "M-00FA")[0].program)


def test_each_instance_adds_its_refs_where_its_arguments_place_them() -> None:
    ui = _ui_with_two_instances()
    other = f"{_MD}_M-2_MI-1_"
    for _ in range(2):
        cells = ui.stored_parameter_cells()
        assert cells[(_SEGMENT, 0)] == {_FIRST, _SECOND}
        assert cells[(_SEGMENT, 1)] == {_SWITCH}
        assert cells[(_SEGMENT, 2)] == {_OWN, f"{other}UP-2_R-2", f"{other}UP-3_R-3"}
        assert cells[(_SEGMENT, 3)] == {f"{other}P-1_R-1"}
        assert all(isinstance(refs, frozenset) for refs in cells.values())


def test_the_parameters_of_chosen_bytes_are_those_stored_there() -> None:
    ui = _ui_with_two_instances()
    cells = ui.stored_parameter_cells()
    found = ui.parameters_stored_at(cells.keys())
    assert {
        cell: {ref for parameter in parameters for ref in parameter.ref_ids}
        for cell, parameters in found.items()
    } == cells
    # The bits of the application's own parameters together are those of its mask.
    masks = ui.stored_bit_mask()[_SEGMENT]
    for (_segment, offset), parameters in found.items():
        own = 0
        for parameter in parameters:
            assert parameter.label
            if not any("_MI-" in ref for ref in parameter.ref_ids):
                own |= parameter.mask
        assert own == (masks[offset] if offset < len(masks) else 0)
    assert ui.parameters_stored_at([(_SEGMENT, 2)]).keys() == {(_SEGMENT, 2)}
