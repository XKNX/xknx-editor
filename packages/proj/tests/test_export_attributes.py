"""A project imported and exported again keeps every attribute its target schema defines, for each
pair of source and target schema. What a schema defines, and whether an exported file is valid for
it, is taken from the bindings of :mod:`xknxeditor.namespaces`: they reject an unknown element or
attribute, a missing required one and a value of the wrong type (not a wrong order, which
:func:`_order` checks for the elements written here)."""

from __future__ import annotations

import sqlite3
import types
import typing
import warnings
import zipfile
from contextlib import closing
from dataclasses import fields
from enum import Enum
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import pytest
from sqlalchemy.orm import Session
from xsdata.formats.dataclass.parsers import XmlParser
from xsdata.formats.dataclass.parsers.config import ParserConfig
from xsdata.models.datatype import XmlDateTime

from xknxeditor.namespaces import SUPPORTED_VERSIONS, get_model_class
from xknxeditor.proj import export_knxproj, import_knxproj
from xknxeditor.proj.core.knxproj_export import (
    _SCHEMA_TOOLS,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.proj.core.knxproj_import import (
    _DEVICE_MANAGED_ATTRS,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.proj.core.schema_attributes import (
    DEVICE,
    INSTALLATION,
    LOADED_IMAGE,
    PROJECT_INFORMATION,
    known,
)
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import ComObject, ComObjectLink, GroupAddress

_FIXTURE = Path(__file__).parent / "fixtures" / "xknx_test_project_no_password.knxproj"
_SOURCES = sorted(SUPPORTED_VERSIONS)
_TARGETS = sorted(_SCHEMA_TOOLS)

_PATHS = {
    "ProjectInformation": ("project", "project_information"),
    "Installation": ("project", "installations", "installation"),
    "DeviceInstance": (
        "project",
        "installations",
        "installation",
        "topology",
        "area",
        "line",
        "device_instance",
    ),
}
# Written from values of their own, so not in the tables of the attributes kept as they are.
_OWN = {
    "ProjectInformation": {
        "Name",
        "GroupAddressStyle",
        "LastModified",
        "Comment",
        "Guid",
        "LastUsedPuid",
    },
    "Installation": {"Name", "DefaultLine"},
    "DeviceInstance": set(_DEVICE_MANAGED_ATTRS),
}
# A secret the import leaves out on purpose.
_LEFT_OUT = {"ProjectPassword"}
# Needs a password-protected project (see test_project_password), so the projects here have none.
_SECURE = "IPRoutingBackboneKey"
_TABLES = {
    "ProjectInformation": PROJECT_INFORMATION,
    "Installation": INSTALLATION,
    "DeviceInstance": DEVICE,
}
_SPLIT_INFO = {
    "ObjectPath": "P-01D2-0_A-2",
    "Cookie": "0a1b2c3d-0a1b-2c3d-4e5f-0a1b2c3d4e5f",
}


def _types(annotation: Any) -> list[Any]:
    """The classes in ``annotation``: of ``None | list[X]``, ``X``."""
    arguments = typing.get_args(annotation)
    if not arguments:
        return [] if annotation is types.NoneType else [annotation]
    return [t for argument in arguments for t in _types(argument)]


def _hints(cls: type) -> dict[str, Any]:
    return typing.get_type_hints(cls)


def _binding(schema: str, element: str) -> type:
    cls: Any = get_model_class(schema)
    path = _PATHS[element]
    if element == "DeviceInstance" and int(schema) >= 21:
        path = (*path[:-1], "segment", path[-1])
    for name in path:
        (cls,) = _types(_hints(cls)[name])
    return cls


def _attributes(schema: str, element: str) -> dict[str, str]:
    """Every attribute ``schema`` defines on ``element``, with a value valid for it that is not
    its default."""
    cls = _binding(schema, element)
    hints = _hints(cls)
    result: dict[str, str] = {}
    for f in fields(cls):
        if f.metadata.get("type") != "Attribute":
            continue
        name = f.metadata["name"]
        (kind,) = _types(hints[f.name])
        if name == "UniqueId":
            value = "{0A1B2C3D-0A1B-2C3D-4E5F-0A1B2C3D4E5F}"
        elif issubclass(kind, Enum):
            value = str(next(m.value for m in reversed(kind) if m is not f.default))
        elif kind is bool:
            value = "false" if f.default is True else "true"
        elif kind in (int, float):
            value = "7"
        elif kind is XmlDateTime:
            value = "2024-05-06T07:08:09Z"
        else:
            value = "AQID"  # also valid base64
        result[name] = value
    return result


def _kept(schema: str, element: str) -> dict[str, str]:
    """The :func:`_attributes` that are not written from values of their own."""
    return {
        name: value
        for name, value in _attributes(schema, element).items()
        if name not in _OWN[element] | _LEFT_OUT
    }


def _set(schema: str, element: str) -> dict[str, str]:
    """The :func:`_kept` attributes the projects of ``schema`` here have."""
    kept = _kept(schema, element)
    kept.pop(_SECURE, None)
    return kept


def _check_valid(data: bytes, schema: str) -> None:
    parser = XmlParser(
        config=ParserConfig(
            fail_on_unknown_properties=True,
            fail_on_unknown_attributes=True,
            fail_on_converter_warnings=True,
        )
    )
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        parser.from_bytes(data, get_model_class(schema))


def _find(root: ET.Element, name: str) -> ET.Element:
    return next(e for e in root.iter() if e.tag.rsplit("}", 1)[-1] == name)


def _order(root: ET.Element, schema: str, element: str) -> None:
    """The children of ``element`` are in the order ``schema`` defines."""
    defined = [
        f.metadata["name"]
        for f in fields(_binding(schema, element))
        if f.metadata.get("type") == "Element"
    ]
    written = [child.tag.rsplit("}", 1)[-1] for child in _find(root, element)]
    assert written == sorted(written, key=defined.index)


def _source(path: Path, schema: str) -> Path:
    """The fixture (project/20) as a project of ``schema``, valid for it, with every attribute it
    defines on the project, the installation and the device."""
    ns = f"{{http://knx.org/xml/project/{schema}}}"
    version = int(schema)
    with zipfile.ZipFile(_FIXTURE) as source:
        members = {
            name: source.read(f"P-01D2/{name}") for name in ("project.xml", "0.xml")
        }
    with zipfile.ZipFile(path, "w") as out:
        out.writestr("P-01D2.signature", "")
        out.writestr(
            "knx_master.xml",
            f'<?xml version="1.0" encoding="utf-8"?>\n<KNX xmlns="{ns[1:-1]}">'
            '<MasterData Id="MD-1" Version="1" Signature=""/></KNX>',
        )
        for name, data in members.items():
            root = ET.fromstring(
                data.replace(b"/xml/project/20", f"/xml/project/{schema}".encode())
            )
            if name == "project.xml":
                info = _find(root, "ProjectInformation")
                info.attrib.update(_set(schema, "ProjectInformation"))
                if version >= 21:
                    tags = ET.Element(f"{ns}Tags")
                    ET.SubElement(tags, f"{ns}Tag", Text="tag", Color="1")
                    info.insert(0, tags)
            else:
                installation = _find(root, "Installation")
                installation.attrib.update(_set(schema, "Installation"))
                if version >= 11:
                    infos = ET.SubElement(installation, f"{ns}SplitInfos")
                    ET.SubElement(infos, f"{ns}SplitInfo", _SPLIT_INFO)
                device = _find(root, "DeviceInstance")
                device.attrib.update(_set(schema, "DeviceInstance"))
                if version < 20:
                    device.remove(_find(device, "ComObjectInstanceRefs"))
                    device.remove(_find(device, "GroupObjectTree"))
                if version < 13:
                    device.remove(_find(device, "Security"))
                if version < 14:
                    spaces = _find(root, "Locations")
                    spaces.tag = f"{ns}Buildings"
                    _find(spaces, "Space").tag = f"{ns}BuildingPart"
                if version >= 21:
                    for number, line in enumerate(root.iter(f"{ns}Line"), 1):
                        segment = ET.Element(
                            f"{ns}Segment",
                            Id=f"P-01D2-0_S-{number}",
                            Number="0",
                            MediumTypeRefId=line.attrib.pop("MediumTypeRefId"),
                            Puid=str(100 + number),
                        )
                        segment.extend(list(line))
                        line[:] = [segment]
            too_new = {"Puid", "LastUsedPuid", "Guid"} if version < 12 else set[str]()
            if version < 13:
                too_new.add("IPRoutingLatencyTolerance")
            if version < 20:
                too_new.add("IsActivityCalculated")
            for element in root.iter():
                for attribute in too_new & set(element.attrib):
                    del element.attrib[attribute]
            ET.register_namespace("", ns[1:-1])
            written = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            _check_valid(written, schema)
            if name == "project.xml" and version <= 11:
                name = "Project.xml"
            out.writestr(f"P-01D2/{name}", written)
    return path


def _update(project: Path, statement: str) -> None:
    with closing(sqlite3.connect(project)) as con:
        con.execute(statement)
        con.commit()


@pytest.fixture(scope="module")
def imported(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """The imported project of each source schema."""
    folder = tmp_path_factory.mktemp("sources")
    result: dict[str, Path] = {}
    for schema in _SOURCES:
        result[schema] = folder / f"{schema}.xknx"
        import_knxproj(_source(folder / f"{schema}.knxproj", schema), result[schema])
        # Stored product data of a newer schema raises the one of the export; without it (the
        # export then has it from the catalog), the project is written as the target asks.
        _update(result[schema], "UPDATE projects SET knx_master_xml = NULL")
    return result


def _export(project: Path, out: Path, schema: str) -> dict[str, ET.Element]:
    """The root of the exported ``project.xml`` and ``0.xml``, both valid for ``schema``."""
    assert export_knxproj(project, out, schema=schema).schema == schema
    roots: dict[str, ET.Element] = {}
    with zipfile.ZipFile(out) as archive:
        for name in ("project.xml", "0.xml"):
            data = archive.read(f"P-01D2/{name}")
            _check_valid(data, schema)
            roots[name] = ET.fromstring(data)
    _order(roots["project.xml"], schema, "ProjectInformation")
    _order(roots["0.xml"], schema, "Installation")
    return roots


@pytest.mark.parametrize("element", sorted(_TABLES))
@pytest.mark.parametrize("schema", _SOURCES)
def test_the_tables_name_what_each_schema_defines(schema: str, element: str) -> None:
    table = _TABLES[element]
    assert {name for name in table if known(table, name, schema)} == set(
        _kept(schema, element)
    )


@pytest.mark.parametrize("target", _TARGETS)
@pytest.mark.parametrize("source", _SOURCES)
def test_an_export_keeps_what_the_target_schema_defines(
    imported: dict[str, Path], tmp_path: Path, source: str, target: str
) -> None:
    roots = _export(imported[source], tmp_path / "out.knxproj", target)

    for element, member in (
        ("ProjectInformation", "project.xml"),
        ("Installation", "0.xml"),
        ("DeviceInstance", "0.xml"),
    ):
        defined = _attributes(target, element)
        expected = {k: v for k, v in _set(source, element).items() if k in defined}
        if source != target:
            expected = {k: v for k, v in expected.items() if k not in LOADED_IMAGE}
        written = _find(roots[member], element).attrib
        names = set(_set(source, element)) | set(_set(target, element))
        kept = {k: v for k, v in written.items() if k in names}
        if element == "Installation":
            # Written with a default for a source without them.
            for name in {"IPRoutingLatencyTolerance"} - set(expected):
                kept.pop(name, None)
        assert kept == expected

    infos = [
        dict(e.attrib) for e in roots["0.xml"].iter() if e.tag.endswith("}SplitInfo")
    ]
    assert infos == ([_SPLIT_INFO] if int(source) >= 11 else [])
    tags = [e for e in roots["project.xml"].iter() if e.tag.endswith("}Tag")]
    assert len(tags) == (int(source) >= 21 and int(target) >= 21)


def test_an_attribute_no_schema_defines_stays_with_its_own_schema(
    imported: dict[str, Path], tmp_path: Path
) -> None:
    """A later version of a schema may have one the bindings do not know."""
    path = tmp_path / "project.xknx"
    path.write_bytes(imported["20"].read_bytes())
    _update(path, """UPDATE devices SET extra_attributes = '{"NewInKnx": "1"}'""")

    for schema, expected in (("20", "1"), ("23", None)):
        out = tmp_path / f"{schema}.knxproj"
        export_knxproj(path, out, schema=schema)
        with zipfile.ZipFile(out) as archive:
            root = ET.fromstring(archive.read("P-01D2/0.xml"))
        assert _find(root, "DeviceInstance").get("NewInKnx") == expected


@pytest.mark.parametrize("target", _TARGETS)
def test_a_project_of_an_older_editor_exports(
    imported: dict[str, Path], tmp_path: Path, target: str
) -> None:
    """One stored before the split information was kept: its device attributes, which it has,
    are exported as well."""
    path = tmp_path / "project.xknx"
    path.write_bytes(imported["20"].read_bytes())
    _update(path, "ALTER TABLE installations DROP COLUMN split_infos_xml")

    roots = _export(path, tmp_path / "out.knxproj", target)
    assert _find(roots["0.xml"], "DeviceInstance").get("DownloadCounter") == "7"
    assert not [e for e in roots["0.xml"].iter() if e.tag.endswith("}SplitInfos")]


def test_split_infos_that_cannot_be_read_are_left_out(
    imported: dict[str, Path], tmp_path: Path
) -> None:
    path = tmp_path / "project.xknx"
    path.write_bytes(imported["23"].read_bytes())
    _update(path, "UPDATE installations SET split_infos_xml = '<SplitInfos'")

    roots = _export(path, tmp_path / "out.knxproj", "23")
    assert not [e for e in roots["0.xml"].iter() if e.tag.endswith("}SplitInfos")]


def test_group_links_are_connectors_before_project_20(
    imported: dict[str, Path], tmp_path: Path
) -> None:
    """project/14 has no ``Links``: the sending group address is ``<Send>``, others ``<Receive>``."""
    path = tmp_path / "project.xknx"
    path.write_bytes(imported["20"].read_bytes())
    with Session(make_engine(url_for(path))) as session:
        linked = next(o for o in session.query(ComObject) if o.links)
        (sending,) = linked.links
        other = next(
            ga
            for ga in session.query(GroupAddress)
            if ga.id != sending.group_address_id
        )
        linked.links.append(ComObjectLink(group_address=other, is_sending=False))
        ref_id = linked.instance_ref_id
        ids = [
            f"P-01D2-0_{ga.source_id.rsplit('_', 1)[-1]}"
            for ga in (sending.group_address, other)
        ]
        session.commit()

    out = tmp_path / "out.knxproj"
    root = _export(path, out, "14")["0.xml"]
    ref = next(e for e in root.iter() if e.get("RefId") == ref_id)
    (connectors,) = ref
    assert [
        (e.tag.rsplit("}", 1)[-1], e.get("GroupAddressRefId")) for e in connectors
    ] == [("Send", ids[0]), ("Receive", ids[1])]

    again = tmp_path / "again.xknx"
    import_knxproj(out, again)
    links: list[set[tuple[str, int, bool]]] = []
    for project in (path, again):
        with Session(make_engine(url_for(project))) as session:
            links.append(
                {
                    (
                        link.com_object.ref_id,
                        link.group_address.address,
                        link.is_sending,
                    )
                    for link in session.query(ComObjectLink)
                }
            )
    assert links[0] == links[1]
