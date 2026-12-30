"""Which parameters of a Gira / Insta DALI gateway hold what was commissioned on its DALI lines."""

from __future__ import annotations

import re

from xknxeditor.dali.gira_model import is_gira_dali
from xknxeditor.dali.profiles import is_gira_gateway

# The Gira DALI Gateway Colour and its siblings keep each table in one parameter, and beside them
# the type of each single device. The older gateways have one parameter per lamp.
_COLOUR = re.compile(r"_IBN_S\d_.+|_Allg_S\d_E\d+_Ger\u00e4tetyp( Sub)?")
_OLDER = re.compile(
    r"EVG (Zufallszahl|Gruppenzugeh\u00f6rigkeit|Ger\u00e4tetyp gefunden|Ger\u00e4t projektiert)"
    r"|E\d+_(Ger\u00e4tetyp|Kurzadresse)"
    r"|(Allg_)?Projekt ID \d+"
)


def is_line_data(app_id: str | None, name: str) -> bool:
    """Whether the parameter ``name`` of the application holds the lamps and sensors found on a
    DALI line, their addresses, types and groups, or the ID of the project they belong to. The
    application hides these parameters, but a download writes them over those in the gateway."""
    if is_gira_dali(app_id):
        return _COLOUR.fullmatch(name) is not None
    return is_gira_gateway(app_id) and _OLDER.fullmatch(name) is not None
