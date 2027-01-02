"""Everything the Gira DALI window shows in one state, for each of its test tabs.

Written out, so that a change of what can be seen or used shows here as what it is. The order
within a section does not matter."""

from __future__ import annotations

from collections import defaultdict

import pytest

from .gira_dali_lines_support import show_everything
from .gira_dali_window import GiraWindow
from .gira_dali_window import gira_window as gira_window

# By section; "" is above the first one. What cannot be used is "(grey)".
_ALWAYS = {
    "": [
        "drop-down: DALI Channel",
        "button: Read DALI Bus",
        "button: Read Live State",
        "button: All ECGs On",
        "button: All Off",
        "button: Sync to Project",
        "text: Project parameters changed. Download the application to apply changes to the gateway.",
        "text: Bus differs from project.",
        "text: Bus Project ID: 2026-10-18 12:29:49",
        "text: Saved Project ID: 2026-10-18 12:29:49",
        "text: 3 ECGs present on line 1",
        "checkbox: Allow multiple group assignments",
        "checkbox: Auto-blink selected ECG",
        "row: 0",
        "text: Mirror left",
        "text: 0x111111",
        "text: DT8 Colour (Tc, RGBW)",
        "text: 1 (Bad), 17 (Accent)",
        "text: 200",
        "text: On",
        "text: Synced",
        "row: 5",
        "text: -",
        "text: 0x555555",
        "text: DT6 LED",
        "text: -",
        "text: 200",
        "text: Off",
        "text: Only in project",
        "row: 7",
        "text: -",
        "text: 0x777777",
        "text: DT6 LED",
        "text: -",
        "text: 200",
        "text: Lamp fault",
        "text: Only on bus",
    ],
    "Groups": [
        "tree node: 1: Bad [TW] (1)",
        "button: Assign (grey)",
        "text: SA 0 (Mirror left)",
        "button: Unassign",
        "tree node: 17: Accent [RGBW] (1)",
        "button: Assign (grey)",
        "text: SA 0 (Mirror left)",
        "button: Unassign",
    ],
    "Single ECG": [
        "text: A single device always has a short address. To change it, assign another ECG. If another single device has that ECG, the two swap their short addresses.",
        "text: 1: Mirror Spot [DT8 Tc] -> SA 9",
        "button: Assign",
        "text: 2: Step Light [Universal] -> SA 4",
        "button: Assign",
    ],
    "Test": [
        "tab: ECG",
        "tab: Groups",
        "tab: Single ECG",
        "tab: Scenes",
    ],
    "Edit Project Configuration": [
        "field: Name",
        "button: Apply",
        "field: Groups (1..32)",
        "button: Apply",
        "number: Target Short Address (0..63)",
        "text: Enter a value from 0 to 63.",
        "button: Move or Swap Short Address (grey)",
        "button: Remove",
    ],
    "Commissioning": [
        "checkbox: Compatibility mode",
        "checkbox: Adapt brightness",
        "button: Search New ECGs",
        "button: Full Search ECGs…",
        "button: Program Groups…",
        "button: Program Short Addresses…",
        "button: Delete Group Assignments…",
        "button: Reset ECGs…",
    ],
    "Control Devices (1)": [
        "row: 1",
        "text: Hallway",
        "text: 0xAAAAA1",
        "text: 0: 3 (Presence), 1: 4 (Light sensor)",
        "field: Name",
        "button: Apply",
        "checkbox: Auto-identify selected control device",
        "number: Control Devices (0..63)",
        "button: Identify",
        "button: Stop",
        "button: Search New Control Devices",
        "button: Full Search Control Devices…",
        "button: Reset Control Devices…",
    ],
}
_IN_THE_TAB = {
    "ecg": {
        "Test: ECG": [
            "number: Short Address (0..63)",
            "text: Mirror left — DT8 Colour (Tc, RGBW)",
            "button: Blink",
            "button: Stop",
            "button: Switch On",
            "button: Switch Off",
            "button: Emergency Ident",
            "button: Stop",
            "number: Brightness (0..254)",
            "button: Apply",
            "button: Status",
            "text: Status: On | Brightness: 200",
        ],
        "Color": [
            "number: Color Temperature (K)",
            "button: Read from Device",
            "button: Test",
            "text: Status: 4000 K",
            "radio: RGB",
            "radio: RGBW",
            "numbers: RGBW (0..255)",
            "button: Read from Device",
            "button: Test",
        ],
    },
    "groups": {
        "Test: Groups": [
            "drop-down: Group",
            "button: Switch On",
            "button: Switch Off",
            "button: Dim Up",
            "button: Dim Down",
            "button: Stop",
            "number: Brightness (0..254)",
            "button: Read from Device",
            "button: Apply",
            "number: Color Temperature (K)",
            "button: Read from Device",
            "button: Test",
        ],
    },
    "single": {
        "Test: Single ECG": [
            "drop-down: Single ECG",
            "button: Switch On",
            "button: Switch Off",
            "button: Dim Up",
            "button: Dim Down",
            "button: Stop",
            "number: Brightness (0..254)",
            "button: Read from Device",
            "button: Apply",
            "number: Color Temperature (K)",
            "button: Read from Device",
            "button: Test",
        ],
    },
    "scenes": {
        "Test: Scenes": [
            "drop-down: Scenes",
            "number: Scene (1..64)",
            "button: Call scene",
            "button: Learn Scene",
        ],
    },
}


@pytest.mark.parametrize("tab", _IN_THE_TAB)
async def test_all_that_is_shown(window: GiraWindow, tab: str) -> None:
    await show_everything(window)
    window.tab = tab
    window.frame()
    shown: defaultdict[str, list[str]] = defaultdict(list)
    for section, kind, text, usable in window.shown():
        shown[section].append(f"{kind}: {text}{'' if usable else ' (grey)'}")
    expected = _ALWAYS | _IN_THE_TAB[tab]
    assert {section: sorted(items) for section, items in shown.items()} == {
        section: sorted(items) for section, items in expected.items()
    }
