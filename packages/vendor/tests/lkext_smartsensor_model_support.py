import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

ORIGINALS = Path(__file__).resolve().parents[3] / ".references" / "gira_smartsensor"
PROJECT = ORIGINALS / "smarsensor.knxproj"
APPLICATION = "M-0008/M-0008_A-5012-01-E37C-O00F4.xml"
FRESH_DEVICES = (10, 11, 12, 13)
EDITED_DEVICE = 9


def _original_project() -> zipfile.ZipFile:
    if not PROJECT.is_file():
        pytest.skip("Optional original LkExt project is not installed")
    return zipfile.ZipFile(PROJECT)


def _blob_name(device: int) -> str:
    return f"P-044D/BinaryData/P-044D-0_DI-{device}_244.5FInfo.dat"


def _project_device(root: ET.Element, device: int) -> ET.Element:
    return next(
        element
        for element in root.iterfind(".//{*}DeviceInstance")
        if element.get("Id") == f"P-044D-0_DI-{device}"
    )


def _application(
    project: zipfile.ZipFile,
) -> tuple[dict[tuple[int, int], int], dict[int, int]]:
    """The ComObjectRef tags by (object number, object type) and the ids of the parameters
    ``Objekt N`` by N."""
    sizes = {
        "1 Bit": 1,
        "2 Bit": 2,
        "4 Bit": 4,
        "1 Byte": 8,
        "2 Bytes": 9,
        "3 Bytes": 10,
    }
    sizes |= {"4 Bytes": 11, "10 Bytes": 14, "14 Bytes": 15}
    root = ET.fromstring(project.read(APPLICATION))
    object_sizes = {
        element.get("Id"): sizes[element.get("ObjectSize", "")]
        for element in root.iterfind(".//{*}ComObject")
    }
    refs: dict[tuple[int, int], int] = {}
    for element in root.iterfind(".//{*}ComObjectRef"):
        ref_id = element.get("RefId", "")
        number = int(ref_id.rsplit("_O-", 1)[1])
        size = element.get("ObjectSize")
        refs[number, sizes[size] if size else object_sizes[ref_id]] = int(
            element.get("Tag", "")
        )
    parameters: dict[int, int] = {}
    for element in root.iterfind(".//{*}Parameter"):
        match = re.fullmatch(r"Objekt (\d+)", element.get("Name", ""))
        if match:
            parameters[int(match.group(1))] = int(
                element.get("Id", "").rsplit("_P-", 1)[1]
            )
    return refs, parameters
