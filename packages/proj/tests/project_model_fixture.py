"""KNX project fixtures shared by the core model and editor integration tests."""

from __future__ import annotations

import re
import zipfile
from collections.abc import Callable, Collection
from pathlib import Path

import pytest
from xknxproject.models.knxproject import KNXProject

from xknxeditor.prod import parse_application_xml
from xknxeditor.proj import ProjectService, build_project_model, import_knxproj
from xknxeditor.proj.core.application_digest import ApplicationDigest, digest_program
from xknxeditor.proj.core.export_inputs import evaluate_export_inputs
from xknxeditor.proj.core.knxproj_protect import protect_project_folder


def knxproj_fixture() -> Path:
    for parent in Path(__file__).resolve().parents:
        candidate = (
            parent
            / "packages/proj/tests/fixtures/xknx_test_project_no_password.knxproj"
        )
        if candidate.exists():
            return candidate
    pytest.skip("knxproj fixture not available")


def knxproj_variant(
    dest: Path,
    *,
    schema: int | None = None,
    changed: Callable[[str], bool] = lambda _name: True,
    installations: Collection[str] = (),
    password: str | None = None,
) -> Path:
    """The fixture project written to ``dest``: the files whose name ``changed`` accepts in the
    namespace of ``schema``, copies of ``0.xml`` named ``installations`` next to it, and the
    project folder protected with ``password``."""
    with zipfile.ZipFile(knxproj_fixture()) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    folder = "P-01D2"
    for name in installations:
        members[f"{folder}/{name}"] = members[f"{folder}/0.xml"]
    if schema is not None:
        namespace = b"knx.org/xml/project/%d" % schema
        members = {
            name: re.sub(rb"knx\.org/xml/project/\d+", namespace, data)
            if changed(name)
            else data
            for name, data in members.items()
        }
    if password is not None:
        protect_project_folder(members, folder, password)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return dest


# Channels and folders, nested: CH-0 and the blocks are the program's, CH-7 to CH-9 are not;
# O-10_R-485 and O-11_R-486 have no link, O-4_R-1417 is directly under the device.
_TREE = (
    '<GroupObjectTree GroupObjectInstances="O-4_R-1417"><Nodes>'
    '<Node Type="Channel" RefId="CH-0" GroupObjectInstances="O-40_R-1433 O-10_R-485"><Nodes>'
    '<Node Type="Folder" RefId="PB-147" GroupObjectInstances="O-41_R-1434"><Nodes>'
    '<Node Type="Folder" RefId="PB-131" Text="Inner {{0:Default}}" '
    'GroupObjectInstances="O-70_R-1505" />'
    "</Nodes></Node>"
    '<Node Type="Channel" RefId="CH-9" Text="Sub" GroupObjectInstances="O-71_R-1506" />'
    '<Node Type="Folder" RefId="PB-213" GroupObjectInstances="O-11_R-486" />'
    "</Nodes></Node>"
    '<Node Type="Folder" RefId="PB-593" Text="Top" GroupObjectInstances="O-100_R-1577">'
    '<Nodes><Node Type="Channel" RefId="CH-8" GroupObjectInstances="O-101_R-1578" />'
    "</Nodes></Node>"
    '<Node Type="Channel" RefId="CH-7" GroupObjectInstances="O-10_R-485" />'
    "</Nodes></GroupObjectTree>"
)
# Nested trades, equally named siblings, each device in two trades.
_TRADES = (
    "<Trades>"
    '<Trade Id="P-01D2-0_T-1" Name="Licht" Number="1" Puid="50">'
    '<Trade Id="P-01D2-0_T-2" Name="Innen" Description="Wohnräume" Puid="51">'
    '<DeviceInstanceRef RefId="P-01D2-0_DI-1" />'
    "</Trade>"
    '<DeviceInstanceRef RefId="P-01D2-0_DI-2" />'
    '<DeviceInstanceRef RefId="P-01D2-0_DI-1" />'
    "</Trade>"
    '<Trade Id="P-01D2-0_T-3" Name="Licht" Comment="Kommentar" Puid="52">'
    '<DeviceInstanceRef RefId="P-01D2-0_DI-2" />'
    "</Trade>"
    "</Trades>"
)


def with_trades_and_tree(tmp_path: Path) -> Path:
    """The fixture with :data:`_TREE` as the device's group object tree, a second device on
    its line and :data:`_TRADES`."""
    source = tmp_path / "trades.knxproj"
    with (
        zipfile.ZipFile(knxproj_fixture()) as original,
        zipfile.ZipFile(source, "w") as copy,
    ):
        for info in original.infolist():
            data = original.read(info)
            if info.filename.endswith("/0.xml"):
                text = data.decode("utf-8")
                text, trees = re.subn(r"<GroupObjectTree [^>]*/>", _TREE, text)
                device = text[
                    text.index("<DeviceInstance ") : text.index("</DeviceInstance>")
                ]
                second = (
                    device.split(">", 1)[0]
                    .replace('Id="P-01D2-0_DI-1"', 'Id="P-01D2-0_DI-2"')
                    .replace('Address="1"', 'Address="2"')
                    .replace('Puid="7"', 'Puid="90"')
                )
                text = text.replace(
                    "</DeviceInstance>", f"</DeviceInstance>{second} />", 1
                )
                text = text.replace("</GroupAddresses>", f"</GroupAddresses>{_TRADES}")
                assert trees == 1 and _TRADES in text
                data = text.encode("utf-8")
            copy.writestr(info, data)
    return source


def fixture_model(
    archive_path: Path, database: Path, *, tool_version: str
) -> KNXProject:
    """Build the fixture's model from project rows and its embedded products."""
    import_knxproj(archive_path, database)
    project = ProjectService()
    project_id = project.open(database)
    try:
        source = project.model_source(project_id)
        digests: dict[int, ApplicationDigest] = {}
        with zipfile.ZipFile(archive_path) as archive:
            for row in source.devices:
                app_id = row.application_program_ref_id
                if app_id:
                    manufacturer = app_id.split("_", 1)[0]
                    applications = parse_application_xml(
                        archive.read(f"{manufacturer}/{app_id}.xml"), manufacturer
                    )
                    program = next(
                        app.program for app in applications if app.id == app_id
                    )
                    digests[row.id] = digest_program(program)
        inputs = evaluate_export_inputs(
            lambda: [
                (row.id, row.group_object_tree, list(row.com_objects))
                for row in source.devices
            ],
            tuple,
            lambda _: None,
            lambda _: False,
        )
        return build_project_model(
            source, digests, {}, inputs, tool_version=tool_version
        )
    finally:
        project.close(project_id)
