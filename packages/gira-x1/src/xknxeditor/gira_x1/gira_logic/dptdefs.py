"""KNX data point types the way GPA derives them, so a data point of ANY type can be created without a template.

GPA builds the type specific fields of a KNX data point (``Knx2GdsTypeService`` / ``DataPointProducer``) from three
files that ship with the installation; this module reads the same ones (a slim table of facts from them ships as dpt_table.json):

* ``Knx2GdsTypeMapping.xml`` (GPA folder): per main type ('5.x') or sub type ('9.001') the data point URN, Min, Max,
  Resolution, Unit, MaxLen and Format. A sub type without its own entry takes the entry of its main type.
* ``knx_master.xml`` (GPA folder, same file ETS uses): name, text and size in bit of the main and sub types.
* ``definitions.xml`` inside a device package (``ProgramData\\Gira\\Gira Project Assistant\\MetaDataPackages``): the value
  type and sub type URN that belong to a data point URN.

Environment overrides: ``GIRA_GPA_DIR`` (folder with the first two files), ``GIRA_META_PACKAGE`` (a device package zip).
"""
from __future__ import annotations

import json
import os
import re
import zipfile
from datetime import datetime, timezone
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

_PROGRAM_DIRS = (r"C:\Program Files (x86)\Gira\Gira Project Assistant", r"C:\Program Files\Gira\Gira Project Assistant")
_PACKAGE_DIR = r"C:\ProgramData\Gira\Gira Project Assistant\MetaDataPackages"
_DPT_RE = re.compile(r"([0-9]{1,3})\.([0-9]{3,4}|x)")


class DptError(Exception):
    pass


@dataclass(frozen=True)
class DptInfo:
    dpt: str            # '5.010'
    dpt_string: str     # '5.010 DPT_Value_1_Ucount' (what GPA stores as DataTypeKnxString)
    size_in_bit: int
    urn: str            # de.gira.schema.datapoints.Byte
    value_type_urn: str
    value_subtype_urn: str
    min: str
    max: str
    resolution: str
    unit: str
    max_len: int
    format: str
    text: str           # human readable description from the KNX master data


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _version_key(p: Path) -> tuple:
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.\-_]", p.name))


def _gpa_dir() -> Path:
    env = os.environ.get("GIRA_GPA_DIR")
    cands: list[Path] = [Path(env)] if env else []
    for base in _PROGRAM_DIRS:
        b = Path(base)
        if b.is_dir():
            cands += sorted((d for d in b.iterdir() if d.is_dir()), key=_version_key, reverse=True)
    for c in cands:
        if (c / "Knx2GdsTypeMapping.xml").is_file() and (c / "knx_master.xml").is_file():
            return c
    raise DptError("GPA installation not found (needs Knx2GdsTypeMapping.xml and knx_master.xml); "
                   "set GIRA_GPA_DIR to its folder")


def _definitions_xml() -> ET.Element:
    env = os.environ.get("GIRA_META_PACKAGE")
    pkgs = [Path(env)] if env else sorted(Path(_PACKAGE_DIR).glob("MetaDataPackage_*.zip"), key=_version_key, reverse=True)
    for p in pkgs:
        try:
            with zipfile.ZipFile(p) as z:
                for name in ("GPA/en-GB/definitions.xml", "GPA/de-DE/definitions.xml"):
                    if name in z.namelist():
                        root = ET.fromstring(z.read(name).decode("utf-8-sig"))
                        if any(_local(e.tag) == "dataPoint" and e.find("valueTypeUrn") is not None for e in root.iter()):
                            return root
        except (OSError, zipfile.BadZipFile, ET.ParseError):
            continue
    raise DptError("no device package with data point definitions found; set GIRA_META_PACKAGE to a "
                   "MetaDataPackage_*.zip")


def _table_file() -> Path | None:
    env = os.environ.get("GIRA_DPT_TABLE")
    for c in ([Path(env)] if env else []) + [Path.home() / ".gira-dpt-types.json"]:
        if c.is_file():
            return c
    return None


@lru_cache(maxsize=1)
def _tables() -> tuple[dict, dict, dict, dict]:
    """(mapping by DPT, main types by id, sub types by id, value/sub type URN by data point URN). From an exported
    table file (``python -m gira_logic.dptdefs --export FILE``, for hosts without GPA) or the GPA installation."""
    f = _table_file()
    if f is not None:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            return d["mapping"], d["mains"], d["subs"], {k: tuple(v) for k, v in d["defs"].items()}
        except (OSError, ValueError, KeyError) as e:
            raise DptError(f"cannot read the type table {f}: {e}") from e
    try:
        return _read_installation()
    except (DptError, OSError, ValueError, KeyError, ET.ParseError):
        return _bundled()


def _bundled() -> tuple[dict, dict, dict, dict]:
    """Slim table shipped with this project (facts only, no descriptive texts); see README for its sources."""
    try:
        d = json.loads((Path(__file__).with_name("dpt_table.json")).read_text(encoding="utf-8"))
        return d["mapping"], d["mains"], d["subs"], {k: tuple(v) for k, v in d["defs"].items()}
    except (OSError, ValueError, KeyError) as e:
        raise DptError(f"the bundled type table cannot be read: {e}") from e


def _read_installation() -> tuple[dict, dict, dict, dict]:
    gpa = _gpa_dir()
    mapping: dict[str, dict] = {}
    for m in ET.parse(gpa / "Knx2GdsTypeMapping.xml").getroot().iter("DataPointMapping"):
        g = lambda k: (m.findtext(k) or "")
        mapping[g("DataType_KNX")] = {"urn": g("DataPointURN"), "min": g("Min"), "max": g("Max"),
                                      "resolution": g("Resolution"), "unit": g("Unit"),
                                      "max_len": int(g("MaxLen")) if g("MaxLen").strip().isdigit() else 2147483647,
                                      "format": g("Format")}
    mains: dict[str, dict] = {}
    subs: dict[str, dict] = {}
    for el in ET.parse(gpa / "knx_master.xml").getroot().iter():
        t = _local(el.tag)
        if t == "DatapointType":
            mains[el.get("Id", "")] = {"name": el.get("Name", ""), "text": el.get("Text", ""),
                                       "size": int(el.get("SizeInBit") or 0)}
        elif t == "DatapointSubtype":
            subs[el.get("Id", "")] = {"name": el.get("Name", ""), "text": el.get("Text", "")}
    defs: dict[str, tuple[str, str]] = {}
    for dp in _definitions_xml().iter("dataPoint"):
        urn, vt, st = dp.findtext("urn"), dp.findtext("valueTypeUrn"), dp.findtext("subtypeUrn")
        if urn and vt and st:
            defs[urn] = (vt, st)
    return mapping, mains, subs, defs


def parse_dpt(dpt: str) -> tuple[int, int | None]:
    m = _DPT_RE.fullmatch(str(dpt).strip())
    if not m:
        raise DptError(f"{dpt!r} is not a KNX data point type like '5.010'")
    return int(m.group(1)), (None if m.group(2) == "x" else int(m.group(2)))


def canonical(dpt: str) -> str:
    main, sub = parse_dpt(dpt)
    return f"{main}.x" if sub is None else f"{main}.{sub:03d}"


def type_info(dpt: str) -> DptInfo:
    """Everything GPA stores for a KNX data point of this type. Raises DptError for a type GPA does not offer."""
    mapping, mains, subs, defs = _tables()
    key = canonical(dpt)
    main, sub = parse_dpt(dpt)
    main_id = f"DPT-{main}"
    if main_id not in mains:
        raise DptError(f"main type {main} is not in the KNX master data")
    entry = mapping.get(key) or mapping.get(f"{main}.x")
    if entry is None:
        raise DptError(f"GPA has no data point mapping for main type {main} (type {key} cannot be created in GPA either)")
    if sub is not None:
        sid = f"DPST-{main}-{sub}"
        if sid not in subs:
            raise DptError(f"{key} is not a KNX sub type in GPA's master data")
        name, text = subs[sid]["name"], subs[sid]["text"]
    else:
        name, text = mains[main_id]["name"], mains[main_id]["text"]
    if entry["urn"] not in defs:
        raise DptError(f"the device package does not define the data point type {entry['urn']}")
    vt, st = defs[entry["urn"]]
    return DptInfo(key, f"{key} {name}", mains[main_id]["size"], entry["urn"], vt, st, entry["min"], entry["max"],
                   entry["resolution"], entry["unit"], entry["max_len"], entry["format"], text)


def _bound(value_type_urn: str, text: str, is_max: bool) -> str:
    """Min/Max as GPA's value converter writes them into the project. Verified against data points GPA made for binary,
    integer, float, date and time types; raises DptError where the value cannot be derived."""
    kind = value_type_urn.rsplit(".", 1)[-1]
    text = text.strip()
    if kind == "Binary":
        return "true" if text in ("1", "true") else "false"
    if kind == "Time" and not text:
        return "23:59:59" if is_max else "00:00:00"
    if not text:
        raise DptError(f"GPA gives no {'maximum' if is_max else 'minimum'} for value type {kind}; "
                       "create one data point of this type in GPA first")
    if kind in ("Date", "DateTime"):
        # GPA keeps the local date as a UTC time stamp of the PC's time zone: not reproducible on another host
        raise DptError("date types are not derived (GPA writes their range in its PC's time zone); "
                       "create one data point of this type in GPA first")
        try:
            local = datetime.strptime(text, "%Y-%m-%d").astimezone()
        except ValueError as e:
            raise DptError(f"cannot read the date {text!r}") from e
        return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if kind == "Float":
        try:
            f = float(text)
        except ValueError as e:
            raise DptError(f"cannot read the number {text!r}") from e
        return str(int(f)) if f == int(f) and abs(f) < 1e15 else repr(f)
    return text


def xml_fields(dpt: str) -> dict[str, str]:
    """The type specific elements of a KNX data point file for this type, tag name -> text."""
    if parse_dpt(dpt)[0] == 2:
        # GPA's mapping says Byte (0..3), but the one such data point GPA itself wrote is binary; unresolved
        raise DptError("type 2.xxx (1-bit controlled) is not derived: GPA's own data point differs from its mapping; "
                       "create one in GPA first")
    i = type_info(dpt)
    return {"ValueTypeUrn": i.value_type_urn, "ValueSubTypeUrn": i.value_subtype_urn, "DataPointTypeUrn": i.urn,
            "Min": _bound(i.value_type_urn, i.min, False), "Max": _bound(i.value_type_urn, i.max, True),
            "Unit": i.unit, "Resolution": i.resolution, "Format": i.format, "MaxLen": str(i.max_len),
            "SizeInBit": str(i.size_in_bit), "DataTypeKnx": i.dpt, "DataTypeKnxString": i.dpt_string}


def all_types() -> list[str]:
    """Every sub type (and main type 'N.x') a data point can be created for."""
    mapping, mains, subs, defs = _tables()
    out = []
    for main_id in mains:
        n = int(main_id.split("-")[1])
        if f"{n}.x" in mapping and mapping[f"{n}.x"]["urn"] in defs:
            out.append(f"{n}.x")
    for sid in subs:
        _, a, b = sid.split("-")
        if f"{a}.x" in mapping and mapping[f"{a}.x"]["urn"] in defs:
            out.append(f"{int(a)}.{int(b):03d}")
    for key, m in mapping.items():
        if not key.endswith(".x") and m["urn"] in defs and f"DPST-{key.split('.')[0]}-{int(key.split('.')[1])}" in subs:
            out.append(key)
    return sorted(set(out), key=lambda s: (int(s.split(".")[0]), s))


def export_table(target: str, slim: bool = False) -> int:
    """Write the tables read from the GPA installation to a JSON file for a host that has no GPA."""
    mapping, mains, subs, defs = _read_installation()
    if slim:  # facts only: no descriptive texts
        mains = {k: {**v, "text": ""} for k, v in mains.items()}
        subs = {k: {**v, "text": ""} for k, v in subs.items()}
    Path(target).write_text(json.dumps({"mapping": mapping, "mains": mains, "subs": subs, "defs": defs},
                                       ensure_ascii=False, indent=0), encoding="utf-8")
    return len(mapping)


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 3 and sys.argv[1] in ("--export", "--export-slim"):
        print(f"{export_table(sys.argv[2], sys.argv[1] == '--export-slim')} type mappings written to {sys.argv[2]}")
    else:
        print("usage: python -m gira_logic.dptdefs --export dpt_types.json   (run where GPA is installed)")
