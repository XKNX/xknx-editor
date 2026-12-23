"""External address changes preserve native identities and internal connections."""

from pathlib import Path
from zipfile import ZipFile

import pytest

from packages.vendor.tests.rcp_fixtures import local_raw_projects
from packages.vendor.tests.test_rcp_edit import editing_database
from xknxeditor.vendor.rcp.compile_model import ProjectView
from xknxeditor.vendor.rcp.defaults import create_project
from xknxeditor.vendor.rcp.edit import Editor
from xknxeditor.vendor.rcp.groups import update_groups
from xknxeditor.vendor.rcp.project import Container, Project, Section


def linked_project() -> Project:
    database = editing_database()
    project = create_project(database, 7)
    Editor(project, database).apply(
        [
            {
                "action": "application",
                "channel": "Device+Channel",
                "application": "Switch",
            },
            {
                "action": "parameter",
                "channel": "Device+Channel",
                "parameter": "Mode",
                "value": "1",
            },
            {
                "action": "links",
                "channel": "Device+Channel",
                "object": "Switch+Output",
                "links": [
                    {
                        "address": 2305,
                        "name": "Light",
                        "sending": True,
                        "external_id": "source-id",
                    },
                    {"address": 2305, "name": "Local", "internal": True},
                ],
            },
        ]
    )
    return project


def actions(project: Project):
    view = ProjectView(project)
    return view, view.collection(project.root, "project", "persObject", "actions")


def test_rename_and_renumber_keeps_identity_links_and_internal_action():
    original = linked_project()
    before, (external, internal) = actions(original)
    container = Container.read(original.as_container())
    container = container.replace(b"SYSB", b"obsolete")
    container = Container((*container.sections, Section(b"KEEP", b"opaque")))
    changed = Project(update_groups(container.write(), {2305: (4097, "Kitchen")}))
    view, (updated, local) = actions(changed)
    assert view.number(updated, "groupAddress") == 4097
    assert view.text(updated, "name") == "Kitchen"
    assert view.member(updated, "itemID") == before.member(external, "itemID")
    assert view.text(updated, "externalGroupAddressID") == "source-id"
    assert view.collection(updated, "associations")[0].members["send"] is True
    assert view.number(local, "groupAddress") == 2305
    assert view.member(local, "itemID") == before.member(internal, "itemID")
    assert view.text(local, "name") == "Local"
    assert changed.container is not None
    assert changed.container.payload(b"KEEP") == b"opaque"
    assert all(s.tag != b"SYSB" for s in changed.container.sections)
    assert update_groups(changed.save(), {4097: (4097, "Kitchen")}) == changed.save()
    assert update_groups(changed.save(), {6000: None}) == changed.save()


def test_delete_cleans_both_endpoints_room_and_instance_cache():
    original = linked_project()
    changed = Project(update_groups(original.stream(), {2305: None}))
    view, remaining = actions(changed)
    assert len(remaining) == 1 and view.member(remaining[0], "internalAddress")
    room = view.member(remaining[0], "room")
    assert view.collection(room, "actions") == remaining
    association = view.collection(remaining[0], "associations")[0]
    obj = view.member(association, "communicationObject")
    assert view.collection(obj, "associations") == (association,)
    cache = view.member(changed.root, "project", "persObject", "database", "factory")
    assert len(view.graph.items(view.member(cache, "actions", "Keys"))) == 1
    assert len(view.graph.items(view.member(cache, "associations", "Keys"))) == 1
    assert changed.document == Project(changed.stream(force=True)).document


@pytest.mark.parametrize("address", [0, 0xF800, 65535])
def test_invalid_renumber_leaves_the_input_unchanged(address):
    original = linked_project().stream()
    with pytest.raises(ValueError, match="Invalid external"):
        update_groups(original, {2305: (address, "Invalid")})
    view, items = actions(Project(original))
    assert view.number(items[0], "groupAddress") == 2305


@pytest.mark.parametrize("source", ["raw", "container"])
def test_optional_original_room_actions_survive_index_refresh(source):
    root = next(p for p in Path(__file__).parents if (p / "apps").exists())
    if source == "raw":
        files = local_raw_projects("PDB_6136_100C_102")
        if not files:
            pytest.skip("Local panel input is absent")
        data = files[0].read_bytes()
    else:
        files = tuple(root.glob(".*/rcp/*.knxproj"))
        if not files:
            pytest.skip("Local panel input is absent")
        with ZipFile(files[0]) as archive:
            member = next(
                n for n in archive.namelist() if n.endswith("DI-9_SystemBDownload.dat")
            )
            data = archive.read(member)
    before = ProjectView(Project(data))
    original = next(
        a
        for a in before.actions()
        if before.number(a, "groupAddress") == 1
        and not before.member(a, "internalAddress")
    )
    identity = before.member(original, "itemID")
    changed = ProjectView(Project(update_groups(data, {1: (2051, "Kitchen")})))
    action = next(
        a for a in changed.actions() if changed.member(a, "itemID") == identity
    )
    assert changed.number(action, "groupAddress") == 2051
    assert changed.text(action, "externalGroupAddressID") == before.text(
        original, "externalGroupAddressID"
    )
    removed = ProjectView(Project(update_groups(changed.project.save(), {2051: None})))
    assert all(removed.member(a, "itemID") != identity for a in removed.actions())


def test_another_group_address_does_not_take_over_the_id_of_the_old_one():
    original = linked_project()
    changed = update_groups(original.stream(), {2305: (4097, "Kitchen")}, other=True)
    view, (updated, _local) = actions(Project(changed))
    assert view.number(updated, "groupAddress") == 4097
    assert view.member(updated, "externalGroupAddressID") is None
