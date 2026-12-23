"""A building function gives its group addresses a name and a context of their own
(``GroupAddressRef`` ``Name`` and ``Context``). They stay the same from the imported ``.knxproj``
to the project file, the next export and the project data for Home Assistant."""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest
from sqlalchemy.orm import Session
from xknxproject import XKNXProj

from packages.proj.tests.project_model_fixture import fixture_model, knxproj_fixture
from xknxeditor.proj import export_knxproj, import_knxproj
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Function

_SPACE = '<Space Type="Building" Id="P-01D2-0_BP-1" Name="Test2" Puid="6" />'
_FUNCTION = """<Function Id="P-01D2-0_F-1" Name="Blind" Type="FT-0" Puid="60">
  <GroupAddressRef Id="P-01D2-0_GF-1" Name="Wind alarm" Context="ctx-1"
    RefId="P-01D2-0_GA-1" Role="Alarm" Puid="61" />
  <GroupAddressRef Id="P-01D2-0_GF-2" Name="Ось ↕" RefId="P-01D2-0_GA-2" Role="Move"
    Puid="62" />
  <GroupAddressRef Id="P-01D2-0_GF-3" Name="" Context="ctx-3" RefId="P-01D2-0_GA-3"
    Role="Tilt" Puid="63" />
  <GroupAddressRef Id="P-01D2-0_GF-4" Name="Wind status" Context="ctx-4"
    RefId="P-01D2-0_GA-1" Role="Status" Puid="64" />
</Function>"""
# Role, name and context; the first and the last are of the same group address.
_REFS = [
    ("Alarm", "Wind alarm", "ctx-1"),
    ("Move", "Ось ↕", ""),
    ("Tilt", "", "ctx-3"),
    ("Status", "Wind status", "ctx-4"),
]
# Another installation in the same file: its ids differ in the prefix only.
_SECOND_INSTALLATION = """<Installation Name="Second"><Topology />
  <Locations><Space Type="Building" Id="P-01D2-1_BP-1" Name="Annex" Puid="70">
    <Function Id="P-01D2-1_F-1" Name="Other" Type="FT-0" Puid="71">
      <GroupAddressRef Id="P-01D2-1_GF-1" Name="Other alarm" Context="other"
        RefId="P-01D2-1_GA-1" Role="Alarm" Puid="72" />
    </Function>
  </Space></Locations>
</Installation>"""


def _knxproj(tmp_path: Path, function: str = _FUNCTION, second: str = "") -> Path:
    """The fixture with ``function`` in its building and ``second`` as further installation."""
    path = tmp_path / "source.knxproj"
    with (
        zipfile.ZipFile(knxproj_fixture()) as original,
        zipfile.ZipFile(path, "w") as copy,
    ):
        for info in original.infolist():
            data = original.read(info)
            if info.filename.endswith("/0.xml"):
                text = data.decode("utf-8")
                assert _SPACE in text
                text = text.replace(
                    _SPACE, _SPACE.replace(" />", f">{function}</Space>")
                ).replace("</Installations>", f"{second}</Installations>")
                data = text.encode("utf-8")
            copy.writestr(info, data)
    return path


def _stored(project: Path) -> dict[str, list[tuple[str, str, str]]]:
    """Role, name and context of each function's group addresses, by the function's name."""
    engine = make_engine(url_for(project))
    try:
        with Session(engine) as session:
            return {
                function.name: [
                    (ref.role, ref.name, ref.context)
                    for ref in sorted(function.group_addresses, key=lambda r: r.id)
                ]
                for function in session.query(Function)
            }
    finally:
        engine.dispose()


def _exported(archive: Path) -> list[tuple[str | None, str | None, str]]:
    with zipfile.ZipFile(archive) as zf:
        member = next(n for n in zf.namelist() if n.endswith("/0.xml"))
        root = ET.fromstring(zf.read(member))
    return [
        (ref.get("Role"), ref.get("Name"), ref.get("Context") or "")
        for ref in root.iterfind(".//{*}Function/{*}GroupAddressRef")
    ]


@pytest.mark.parametrize("schema", ["20", "23"])
def test_import_and_export_keep_name_and_context(tmp_path: Path, schema: str) -> None:
    project = tmp_path / "p.xknx"
    import_knxproj(_knxproj(tmp_path), project)
    assert _stored(project) == {"Blind": _REFS}

    archive = tmp_path / "out.knxproj"
    export_knxproj(project, archive, schema=schema)
    assert _exported(archive) == _REFS

    again = tmp_path / "again.xknx"
    import_knxproj(archive, again)
    assert _stored(again) == {"Blind": _REFS}


def test_the_project_data_has_the_names_xknxproject_reads(tmp_path: Path) -> None:
    source = _knxproj(tmp_path)

    model = fixture_model(source, tmp_path / "p.xknx", tool_version="Test")

    (function,) = model["functions"].values()
    names = {a: ref["name"] for a, ref in function["group_addresses"].items()}
    # A name of its own that is empty counts as none here.
    assert names == {"2/0/6": "Wind status", "1/0/5": "Ось ↕", "1/0/4": None}
    (expected,) = XKNXProj(source).parse()["functions"].values()
    assert names == {
        address: ref["name"] or None
        for address, ref in expected["group_addresses"].items()
    }


def test_references_with_ids_without_the_project_prefix(tmp_path: Path) -> None:
    function = _FUNCTION.replace('Id="P-01D2-0_GF-', 'Id="GF-')
    assert 'Id="GF-1"' in function
    project = tmp_path / "p.xknx"
    import_knxproj(_knxproj(tmp_path, function), project)
    assert _stored(project) == {"Blind": _REFS}


def test_a_second_installation_does_not_mix_up_the_names(tmp_path: Path) -> None:
    project = tmp_path / "p.xknx"
    import_knxproj(_knxproj(tmp_path, second=_SECOND_INSTALLATION), project)
    assert _stored(project) == {
        "Blind": _REFS,
        "Other": [("Alarm", "Other alarm", "other")],
    }
