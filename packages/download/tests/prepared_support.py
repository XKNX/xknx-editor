import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from xsdata.formats.dataclass.parsers import XmlParser

from xknxeditor.namespaces.intermediate.mask_version_t import MaskVersion
from xknxeditor.prod import MasterData, parse_application_xml

ROOT = Path(__file__).parent / "fixtures/powertool"
MAPPING = {0: 0, 1: 1, 2: 2, 3: 9, 4: 3, 5: 4}


def applications(variant="01"):
    return [
        parse_application_xml((ROOT / f"{v}.xml").read_bytes(), "M-0007")[0]
        for v in (["21", "31"] if variant == "01" else ["22", "32"])
    ]


def master():
    root = ET.parse(ROOT / "mask.xml").getroot()
    for node in root.iter():
        node.tag = node.tag.split("}")[-1]
    mask = XmlParser().from_string(ET.tostring(root, encoding="unicode"), MaskVersion)
    return MasterData(
        cast(Any, SimpleNamespace(mask_versions=SimpleNamespace(mask_version=[mask])))
    )
