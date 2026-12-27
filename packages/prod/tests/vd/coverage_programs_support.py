from __future__ import annotations

from typing import Any

from .coverage_helpers import Tables, base, block, program


def _abb(t: Tables) -> Tables:
    for rows in t.values():
        for r in rows:
            for column in ("MANUFACTURER_ID", "MANUFACTURERID"):
                if r.get(column) == 131:
                    r[column] = 2
    return t


def _bag(ident: int, folder: str, name: str) -> dict[str, Any]:
    return {
        "ID": ident,
        "MANUFACTURERID": 2,
        "LOCALFILEDIR": folder,
        "LOCALFILENAME": name,
        "LOCALFILETIME": "2014-07-01",
        "DATA": name.encode(),
    }


def abb_tables(swapper: str = "{15053D1A-12DE-462A-AEE9-E967A27EFF5B}") -> Tables:
    """ABB programs with the plugins the converter replaces (0xA058 keeps its plugins)."""
    t = _abb(base())
    t["application_program"] += [
        program(program_id=41, device_type=0xA058, manufacturer_id=2),
        program(program_id=42, device_type=0x2002, manufacturer_id=2),
    ]
    t["hw_product"][0].update(PRODUCT_HANDLING=2, PRODUCT_DLL="plugin.dll")
    t["s19_block"] = [
        block(1, bytes([0x21]).ljust(16, b"\0"), merge=2),
        block(2, bytes([0x0E]).ljust(16, b"\0"), merge=1),
        block(3, bytes([0x21]).ljust(16, b"\0"), merge=1),
    ]
    t["program_plugin"] = [
        {
            "PROGRAM_PLUGIN_ID": 1,
            "PROGRAM_ID": 40,
            "PLUGIN_TYPE": 1,
            "PLUGIN_CLSID": swapper,
        },
        {
            "PROGRAM_PLUGIN_ID": 2,
            "PROGRAM_ID": 40,
            "PLUGIN_TYPE": 2,
            "PLUGIN_CLSID": "{72850951-0dfe-400b-807e-f875c89e4365}",
        },
        {
            "PROGRAM_PLUGIN_ID": 3,
            "PROGRAM_ID": 41,
            "PLUGIN_TYPE": 1,
            "PLUGIN_CLSID": "{A81BCB76-1133-4316-929D-1409CEA0EC4D}",
        },
    ]
    t["baggage"] = [
        _bag(900, "AbbUsU", "x.dll"),
        _bag(901, "", "ABB_MC10.dll"),
        _bag(902, "docs", "keep.txt"),
        _bag(903, "AbbUsU", "y.dll"),
    ]
    t["applicationprogrambaggage"] = [
        {"ID": i, "APPLICATIONPROGRAMID": p, "BAGGAGEID": b}
        for i, (p, b) in enumerate(
            [
                (40, 900),
                (40, 901),
                (40, 902),
                (40, 903),
                (41, 900),
                (42, 901),
                (42, 902),
            ]
        )
    ]
    t["catalogentrybaggage"] = [{"ID": 1, "CATALOGENTRYID": 999, "BAGGAGEID": 902}]
    return t
