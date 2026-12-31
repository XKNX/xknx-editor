"""Which stored parameters hold a value the user gave them."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

from xknxeditor.app.plugins.project.application_update import chosen_values

APP = "M-00FA_A-0D05-01-0000"
NAME, TYPE = f"{APP}_P-1_R-1", f"{APP}_P-2_R-2"
NUMBER = f"{APP}_MD-1_M-3_MI-1_P-1_R-1"


def test_a_value_as_without_one_stored_is_not_chosen() -> None:
    ui = SimpleNamespace(
        indexer=SimpleNamespace(
            padded_ref_ids={},
            default_value={NAME: "", TYPE: "6", f"{APP}_MD-1_P-1_R-1": "0"}.get,
        ),
        # The module is given the number 3.
        argument_value={NUMBER: "3"}.get,
    )

    def chosen(**values: str) -> dict[str, str]:
        refs = {"name": NAME, "type": TYPE, "number": NUMBER}
        rows = [
            SimpleNamespace(ref_id=refs[key], value=value)
            for key, value in values.items()
        ]
        return chosen_values(cast("Any", rows), cast("Any", ui))

    assert chosen(name="", type="6", number="3") == {}
    assert chosen(type="") == {}
    assert chosen(name="Hall", type="8", number="0") == {
        NAME: "Hall",
        TYPE: "8",
        NUMBER: "0",
    }
