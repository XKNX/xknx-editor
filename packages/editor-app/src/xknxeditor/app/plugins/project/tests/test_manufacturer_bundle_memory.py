"""Collecting the product data of an export holds it packed, and only one master at a time."""

from __future__ import annotations

import tracemalloc
import zipfile
from pathlib import Path

from xknxeditor.app.plugins.project.knxproj_manufacturer import read_manufacturer_bundle
from xknxeditor.proj.core.manufacturer_xml import DeviceProduct

_FILES = 24
_SIZE = 2 * 1024 * 1024
_NS = 'xmlns="http://knx.org/xml/project/23"'


def _product_files(folder: Path) -> dict[str, set[str]]:
    """Product files of one manufacturer, each with a program and a master of its own."""
    needed: dict[str, set[str]] = {}
    for n in range(_FILES):
        parameters = "".join(f'<Parameter Id="P-{i}"/>' for i in range(500))
        parameters *= _SIZE // len(parameters)
        # As many elements as a genuine master has: read, they take far more than its file.
        languages = f'<T Id="{n}"/>' * 5000
        path = folder / f"{n}.knxprod"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                "knx_master.xml",
                f'<KNX {_NS}><MasterData Signature="S">{languages}<Manufacturers>'
                f'<Manufacturer Id="M-{n:04}"/></Manufacturers></MasterData></KNX>',
            )
            archive.writestr(
                f"M-0001/M-0001_A-{n:04}.xml", f"<KNX {_NS}>{parameters}</KNX>"
            )
            archive.writestr(
                "M-0001/Hardware.xml",
                f'<KNX {_NS}><Hardware><Hardware Id="H-{n}"><Products>'
                f'<Product Id="H-{n}_P-1"/></Products><Hardware2Programs>'
                f'<Hardware2Program Id="H-{n}_HP-1">'
                f'<ApplicationProgramRef RefId="M-0001_A-{n:04}"/>'
                "</Hardware2Program></Hardware2Programs></Hardware></Hardware></KNX>",
            )
        needed[str(path)] = {"M-0001"}
    return needed


def test_collected_product_data_is_held_packed(tmp_path: Path) -> None:
    needed = _product_files(tmp_path)
    selected = {
        path: {
            "M-0001": [
                DeviceProduct(f"H-{n}_P-1", f"H-{n}_HP-1", f"M-0001_A-{n:04}", False)
            ]
        }
        for n, path in enumerate(needed)
    }
    for chosen in (None, selected):
        tracemalloc.start()
        try:
            bundle = read_manufacturer_bundle(needed, chosen)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

        programs = [name for name in bundle.extra_files if "_A-" in name]
        assert len(programs) == _FILES
        assert peak < _FILES * _SIZE / 2
        hardware = bundle.extra_files["M-0001/Hardware.xml"]
        assert all(b'Id="H-%d"' % n in hardware for n in range(_FILES))
        assert bundle.master_xml is not None
        assert all(b'Id="M-%04d"' % n in bundle.master_xml for n in range(_FILES))
