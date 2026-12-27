from __future__ import annotations

from packages.vendor.tests.rcp_fixtures import DIM_VALUE, NIGHT, SWITCH, SWITCH_STATUS

EXPECTED = {
    "1 Bit": {(NIGHT, False), (SWITCH, True), (SWITCH_STATUS, False)},
    "1 Byte": {(DIM_VALUE, False)},
}
