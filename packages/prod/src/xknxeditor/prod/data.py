"""Parse a KNX XML and return the unified IR.

The per-version `files.vXX` models are just a parsing step: they get converted straight to the
`intermediate` (IR) form and dropped, so the rest of the package only ever sees IR.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from xknxeditor.namespaces import current_element_names, load_xml
from xknxeditor.namespaces.adapters.convert import Context, convert

if TYPE_CHECKING:
    from collections.abc import Iterable

    from xknxeditor.namespaces.intermediate.application_program_static_t import (
        ApplicationProgramStatic,
    )
    from xknxeditor.namespaces.intermediate.knx import Knx
    from xknxeditor.namespaces.intermediate.module_def_static_t import ModuleDefStatic
    from xknxeditor.namespaces.intermediate.module_def_t import ModuleDef


def _clear_data_types(knx: Knx, ref_ids: frozenset[str]) -> None:
    """Give the ``ComObjectRef`` elements ``ref_ids`` one empty data type instead of none: that is
    set, so the type of the ``ComObject`` does not count, and it is written as the empty
    attribute it was."""

    def clear(static: ApplicationProgramStatic | ModuleDefStatic) -> None:
        if static.com_object_refs is not None:
            for ref in static.com_object_refs.com_object_ref:
                if ref.id in ref_ids:
                    ref.datapoint_type = [""]

    def clear_modules(modules: Iterable[ModuleDef]) -> None:
        for module in modules:
            clear(module.static)
            if module.sub_module_defs is not None:
                clear_modules(module.sub_module_defs.module_def)

    if knx.manufacturer_data is None:
        return
    for manufacturer in knx.manufacturer_data.manufacturer:
        if manufacturer.application_programs is None:
            continue
        for program in manufacturer.application_programs.application_program:
            clear(program.static)
            if program.module_defs is not None:
                clear_modules(program.module_defs.module_def)


def to_ir(xml_bytes: bytes, version: str) -> Knx:
    """Read `xml_bytes` via the per-version model and convert to IR."""
    from xsdata.exceptions import ParserError

    from xknxeditor.namespaces.intermediate.knx import Knx as _Knx

    from .heal import (
        cleared_data_types,
        drop_channel_when_items,
        heal_application_xml,
    )

    # Non-conformant legacy products can omit attributes the binding requires; heal before binding.
    healed = heal_application_xml(xml_bytes)
    # Product data lifted to a newer schema can still have an element under its old name: exports
    # of this editor had that.
    healed = current_element_names(healed, version)
    try:
        model = load_xml(healed, version)
    except ParserError as exc:
        # Items in a when of a channel's choose, where no schema allows them, are left out.
        kept = (
            drop_channel_when_items(healed) if "ChannelChooseWhen" in str(exc) else None
        )
        if kept is None:
            raise
        model = load_xml(kept, version)
    knx = convert(Context(version=version), model, _Knx)
    # Bound, an empty data type is the same as a missing one, but it means that there is none.
    if cleared := cleared_data_types(healed):
        _clear_data_types(knx, cleared)
    return knx
