"""The hidden parameters of the Gira / Insta DALI gateways that hold their lines."""

import pytest

from xknxeditor.dali.gira_tables import is_line_data

_COLOUR = "M-0008_A-C030-22-8D1A-O000A"
_OLDER = "M-0008_A-C00D-12-0000"


@pytest.mark.parametrize(
    ("app_id", "name", "expected"),
    [
        (_COLOUR, "_IBN_S1_Langadressen", True),
        (_COLOUR, "_IBN_S2_Ger\u00e4tetypen Sub", True),
        (_COLOUR, "_IBN_S1_E12_Status Zuordnung", True),
        (_COLOUR, "_Allg_S1_E1_Ger\u00e4tetyp", True),
        (_COLOUR, "_Allg_S2_E64_Ger\u00e4tetyp Sub", True),
        # The gateway or its firmware uses these.
        (_COLOUR, "_Allg_Download", False),
        (_COLOUR, "_Allg_Kennlinie 1_linear", False),
        (_COLOUR, "EVG Zufallszahl", False),
        (_OLDER, "EVG Zufallszahl", True),
        (_OLDER, "EVG Gruppenzugeh\u00f6rigkeit", True),
        (_OLDER, "E64_Kurzadresse", True),
        (_OLDER, "Allg_Projekt ID 3", True),
        (_OLDER, "Allg_Dummyflags Rekonstruktion Gruppen 0-7", False),
        (_OLDER, "EVG R1 Zufallszahl Array L\u00e4nge", False),
        # Another manufacturer's application with the same names.
        ("M-0083_A-0154-11-0000", "EVG Zufallszahl", False),
        (None, "_IBN_S1_Langadressen", False),
    ],
)
def test_the_data_of_a_line(app_id: str | None, name: str, expected: bool) -> None:
    assert is_line_data(app_id, name) is expected
