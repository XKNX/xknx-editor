"""Sequential assignment in the Mass Linker."""

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests._mass_linker_frame import (
    frame,
    mass_linker_context,
)
from editor_gui.plugins.project.tests._mass_linker_rows import (
    make_object,
    recording_panel,
)
from editor_gui.plugins.project.ui import mass_linker

# Seed the rows directly, then drive the panel through its buttons.
# pyright: reportPrivateUsage=false


@mass_linker_context()
def test_sequential_assignment_drops_old_targets_past_the_end() -> None:
    panel, linked = recording_panel(("Light", "DPST-1-1"), ("Blind", "DPST-1-1"))
    light = make_object("Light", "DPST-1-1")
    blind = make_object("Blind", "DPST-1-1")
    panel._rows1.extend([mass_linker._Row("Device", co) for co in (light, blind)])
    frame(panel, S.ML_MATCH_NAME)
    panel._seq_start = "0/0/2"
    frame(panel, S.ML_ASSIGN_SEQ)
    frame(panel, S.ML_LINK_ALL.format(count=1))
    assert linked == [(light, 2)]
