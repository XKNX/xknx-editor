"""Project address operations update embedded native actions atomically."""

from collections import OrderedDict
from contextlib import contextmanager
from zipfile import ZipFile, ZipInfo

import pytest

from editor_gui.plugin_providers import busch_jaeger_rcp as rcp
from editor_gui.plugins.project.tests.test_busch_jaeger_rcp import current, links
from editor_gui.plugins.project.tests.test_rcp_create import fresh_project
from packages.vendor.tests.test_rcp_edit import editing_database
from packages.vendor.tests.test_rcp_groups import actions, linked_project
from xknxeditor.vendor.rcp import project as rcp_project
from xknxeditor.vendor.rcp.project import Project


@contextmanager
def configured(tmp_path, monkeypatch):
    project, node = fresh_project(tmp_path, monkeypatch, database=editing_database())
    try:
        group = project.create_group_address("1/1/1", "Light")
        assert group is not None
        project.import_plugin_project(current(project, node), linked_project().stream())
        yield project, node, group
    finally:
        project.close()
        project._catalog._service.close()


def blob(project, node):
    data = project.device_binary_data(current(project, node), rcp.STORED_BLOB_NAME)
    assert data is not None
    return data


def test_links_follow_the_object_size_the_parameters_give(tmp_path, monkeypatch):
    """The panel's object is 1 byte with Level 6, though the project stores the type it
    was created with (1 bit): its group address goes to the application's 1-byte object."""
    from packages.vendor.tests.test_rcp import _local_entry, _section
    from packages.vendor.tests.test_rcp_defaults import product_database
    from packages.vendor.tests.test_rcp_edit import typed_database
    from xknxeditor.vendor.rcp.blob import project_stream
    from xknxeditor.vendor.rcp.defaults import create_project
    from xknxeditor.vendor.rcp.edit import Editor

    database = typed_database()
    panel = create_project(database, 7)
    Editor(panel, database).apply(
        [
            {"channel": "Device+Channel", **edit}
            for edit in (
                {"action": "application", "application": "Switch"},
                {"action": "parameter", "parameter": "Mode", "value": "1"},
                {"action": "parameter", "parameter": "Level", "value": "6"},
                {
                    "action": "links",
                    "object": "Switch+Output",
                    "links": [{"address": 2305}],
                },
            )
        ]
    )
    project, node = fresh_project(tmp_path, monkeypatch, database=database)
    try:
        assert project.create_group_address("1/1/1", "Light") is not None
        project.import_plugin_project(current(project, node), panel.stream())
        assert links(project, node) == {"1 Byte": {(2305, False)}}

        def size(value):
            return value.functions[0].channels[0].objects[0].size

        assert size(rcp.panel(current(project, node))) == "1 Byte"
        data = blob(project, node)
        assert rcp.stored_panel(data, database) is rcp.stored_panel(data, database)
        assert size(rcp.stored_panel(data)) == "1 Bit"
        # Product data that cannot evaluate the project leaves the stored types.
        assert size(rcp.stored_panel(data, product_database())) == "1 Bit"
        # So does stored data only the reader can open: no central directory.
        damaged = _section(_local_entry(project_stream(data)))
        assert size(rcp.stored_panel(damaged, database)) == "1 Bit"
    finally:
        project.close()
        project._catalog._service.close()


@pytest.mark.parametrize("operation", ["flag", "priority"])
def test_aggregate_object_edits_require_an_individual_control(
    tmp_path, monkeypatch, operation
):
    from editor_gui.plugins.project.messages import S

    with configured(tmp_path, monkeypatch) as (project, node, _group):
        device = current(project, node)
        obj = next(co for co in device.com_objects if co.object_size == "1 Bit")
        original = blob(project, node)
        history = project.history()
        with pytest.raises(ValueError) as error:
            if operation == "flag":
                project.set_flag(device, obj.id, "read", not obj.flags.read)
            else:
                project.set_com_object_priority(device, obj.id, "High")
        assert str(error.value) == S.RCP_NATIVE_OBJECT_EDIT_REQUIRED
        assert blob(project, node) == original and project.history() == history


@pytest.mark.parametrize("operation", ["extra", "missing", "sender"])
def test_compile_refuses_divergent_project_links(tmp_path, monkeypatch, operation):
    from dataclasses import replace

    from editor_gui.plugins.project.messages import S

    with configured(tmp_path, monkeypatch) as (project, node, _group):
        device = current(project, node)
        original = blob(project, node)
        history = project.history()
        communication = project.group_communication_for(device)
        assert communication is not None and len(communication.links) == 1
        link = communication.links[0]
        changed = (
            (link, replace(link, group_address=1234, sending=False))
            if operation == "extra"
            else ()
            if operation == "missing"
            else (replace(link, sending=False),)
        )
        with pytest.raises(ValueError) as error:
            rcp.PROVIDER.export_image(device, replace(communication, links=changed))
        assert str(error.value) == S.RCP_NATIVE_LINKS_DIFFER
        assert blob(project, node) == original and project.history() == history


@pytest.mark.parametrize("operation", ["rename", "number", "delete"])
def test_project_change_and_native_graph_are_one_undo_step(
    tmp_path, monkeypatch, operation
):
    with configured(tmp_path, monkeypatch) as (project, node, group):
        original = blob(project, node)
        before = len(project.history())
        stream = Project(original).original_stream
        parsed, opened = [], []
        read_document = rcp_project.read_document
        open_member = ZipFile.open

        def count_parse(data, *args):
            if data == stream:
                parsed.append(data)
            return read_document(data, *args)

        def count_open(archive, member, mode="r", *args, **kwargs):
            name = member.filename if isinstance(member, ZipInfo) else member
            if mode == "r" and name == "rcpblob.tmp":
                opened.append(name)
            return open_member(archive, member, mode, *args, **kwargs)

        with monkeypatch.context() as trace:
            trace.setattr(rcp, "_PROFILES", OrderedDict())
            trace.setattr(rcp_project, "read_document", count_parse)
            trace.setattr(ZipFile, "open", count_open)
            if operation == "rename":
                project.rename_group_address(group, "Kitchen")
            elif operation == "number":
                assert project.set_group_address_address(group, "2/0/1")
            else:
                project.remove_group_address(group)
        assert parsed == [stream]
        assert opened == ["rcpblob.tmp"]
        updated = blob(project, node)
        assert updated != original and len(project.history()) == before + 1
        view, items = actions(Project(updated))
        external = [a for a in items if not view.member(a, "internalAddress")]
        if operation == "delete":
            assert not external and not links(project, node)
        else:
            assert len(external) == 1
            expected = 4097 if operation == "number" else 2305
            assert view.number(external[0], "groupAddress") == expected
            assert links(project, node)["1 Bit"] == {(expected, True)}
            if operation == "rename":
                assert view.text(external[0], "name") == "Kitchen"
        project.undo()
        assert blob(project, node) == original
        assert project.get_group_address(group).name == "Light"
        assert links(project, node)["1 Bit"] == {(2305, True)}
        project.redo()
        assert blob(project, node) == updated


def test_invalid_native_address_rolls_back_project_and_keeps_redo(
    tmp_path, monkeypatch
):
    with configured(tmp_path, monkeypatch) as (project, node, group):
        project.rename_group_address(group, "Kitchen")
        changed = blob(project, node)
        project.undo()
        original = blob(project, node)
        history = project.history()
        assert not project.set_group_address_address(group, "31/0/1")
        assert blob(project, node) == original
        assert project.get_group_address(group).raw == 2305
        assert project.history() == history
        project.redo()
        assert blob(project, node) == changed


@pytest.mark.parametrize("operation", ["move_address", "move_range", "delete_range"])
def test_group_range_operations_synchronize_all_nested_addresses(
    tmp_path, monkeypatch, operation
):
    with configured(tmp_path, monkeypatch) as (project, node, group):
        top = project.create_group_range(None, "Floor", 2)
        assert top is not None
        target = project.create_group_range(top, "Room", 0)
        assert target is not None
        source = next(r for r in project.get_group_range_tree() if r.address == "1")
        original = blob(project, node)
        before = len(project.history())
        if operation == "move_address":
            assert project.move_group_address(group, target) is None
        elif operation == "move_range":
            assert project.move_group_range(source.children[0].id, top) is None
        else:
            project.remove_group_range(source.id)
        updated = blob(project, node)
        assert updated != original and len(project.history()) == before + 1
        view, items = actions(Project(updated))
        external = [a for a in items if not view.member(a, "internalAddress")]
        if operation == "delete_range":
            assert not external and project.get_group_address(group) is None
        else:
            assert (
                view.number(external[0], "groupAddress")
                == project.get_group_address(group).raw
            )
        project.undo()
        assert (
            blob(project, node) == original
            and project.get_group_address(group).raw == 2305
        )
        project.redo()
        assert blob(project, node) == updated


@pytest.mark.parametrize(("level", "number", "raw"), [(0, "2", 4353), (1, "3", 2817)])
def test_a_group_s_new_number_reaches_the_native_addresses(
    tmp_path, monkeypatch, level, number, raw
):
    with configured(tmp_path, monkeypatch) as (project, node, group):
        main = next(r for r in project.get_group_range_tree() if r.address == "1")
        element = (main, main.children[0])[level].id
        original, before = blob(project, node), len(project.history())
        assert project.set_element_address("group_range", element, number) is None
        assert project.get_group_address(group).raw == raw
        updated = blob(project, node)
        assert len(project.history()) == before + 1
        view, items = actions(Project(updated))
        assert [
            view.number(a, "groupAddress")
            for a in items
            if not view.member(a, "internalAddress")
        ] == [raw]
        assert project.undo()
        assert blob(project, node) == original
        assert project.get_group_address(group).raw == 2305
        assert project.redo()
        assert blob(project, node) == updated


@pytest.mark.parametrize("operation", ["main", "middle", "move_range", "move_address"])
def test_group_0_keeps_the_panel_and_the_project_together(
    tmp_path, monkeypatch, operation
):
    """Out of main group 0 and middle group 0/0, the panel has the address the project has."""
    with configured(tmp_path, monkeypatch) as (project, node, group):
        top = project.create_group_range(None, "Floor", 2)
        assert top is not None
        target = project.create_group_range(top, "Room", 3)
        assert target is not None
        assert project.set_group_address_address(group, "0/0/1")
        main = next(r for r in project.get_group_range_tree() if r.address == "0")
        original, before = blob(project, node), len(project.history())
        if operation == "main":
            assert project.set_element_address("group_range", main.id, "5") is None
            raw = 10241
        elif operation == "middle":
            middle = main.children[0].id
            assert project.set_element_address("group_range", middle, "3") is None
            raw = 769
        elif operation == "move_range":
            assert project.move_group_range(main.children[0].id, top) is None
            raw = 4097
        else:
            assert project.move_group_address(group, target) is None
            raw = 4865
        updated = blob(project, node)
        assert len(project.history()) == before + 1

        def panel() -> list[int]:
            view, items = actions(Project(blob(project, node)))
            return [
                view.number(a, "groupAddress")
                for a in items
                if not view.member(a, "internalAddress")
            ]

        assert project.get_group_address(group).raw == raw
        assert panel() == [raw]
        assert links(project, node)["1 Bit"] == {(raw, True)}
        assert project.undo()
        assert blob(project, node) == original
        assert project.get_group_address(group).raw == 1
        assert panel() == [1]
        assert project.redo()
        assert blob(project, node) == updated


def test_a_group_number_the_panel_cannot_take_changes_nothing(tmp_path, monkeypatch):
    from editor_gui.plugins.project.messages import S

    with configured(tmp_path, monkeypatch) as (project, node, group):
        assert project.create_group_range(None, "Floor", 2) is not None
        main = next(r for r in project.get_group_range_tree() if r.address == "1").id
        project.rename_group_address(group, "Kitchen")
        assert project.undo()
        original, history = blob(project, node), project.history()
        for number, reason in (
            ("31", S.GA_RENUMBER_FAILED),
            ("2", S.TOPOLOGY_ADDRESS_IN_USE.format(address="2")),
        ):
            assert project.set_element_address("group_range", main, number) == reason
            assert blob(project, node) == original
            assert project.get_group_address(group).raw == 2305
            assert project.history() == history
        assert project.redo()


def test_rows_show_product_defaults_and_an_address_example(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from editor_gui.plugins.project.messages import S
    from packages.vendor.tests.test_rcp_edit import editing_database

    with configured(tmp_path, monkeypatch) as (project, node, _group):
        database = editing_database()
        cache = SimpleNamespace(
            status=lambda: (SimpleNamespace(code=7, supported=True),),
            database=lambda profile: database,
        )
        monkeypatch.setattr(rcp.PROVIDER, "_cache", lambda: cache)
        rows = {
            row.name: row
            for section in rcp.PROVIDER.sections(current(project, node))
            for row in section.parameters
        }
        assert {name: (row.value, row.default_value) for name, row in rows.items()} == {
            "@name": ("Channel", "Channel"),
            "@application": ("Switch", "Unused"),
            "Mode": ("1", "0"),
            "Level": ("5", "5"),
            "@flags/Switch+Output": ("CRWTU-", "CRWTU-"),
            "@links/Switch+Output": ("1/1/1*, @2305", ""),
            "object/1": ("1/1/1  CRWTU-  1 Bit", ""),
        }
        links = rows["@links/Switch+Output"]
        assert links.writable and links.hint == S.RCP_LINKS_HINT


def test_the_panel_s_configuration_decides_the_sending_address(tmp_path, monkeypatch):
    """Another sending address in the project would only stop the next download, which refuses
    links that differ from the panel's."""
    from editor_gui.plugins.project.messages import S

    with configured(tmp_path, monkeypatch) as (project, node, group):
        obj = next(
            co
            for co in current(project, node).com_objects
            if co.db_id is not None and project.get_links_for_com_object(co.db_id)
        )
        other = project.create_group_address("1/1/2", "Other")
        assert project.link_com_object_to_ga(obj.db_id, other) is not None
        original, history = blob(project, node), project.history()
        with pytest.raises(ValueError) as error:
            project.set_com_object_sending(obj.db_id, other)
        assert str(error.value) == S.PLUGIN_DECIDES_SENDING
        # The user is told in the editor, where nothing is raised.
        told: list[str] = []
        project.set_programming_guard(lambda _node: None, told.append)
        assert not project.set_com_object_sending(obj.db_id, other)
        assert told == [S.PLUGIN_DECIDES_SENDING]
        assert blob(project, node) == original and project.history() == history
        # The one it sends on already is no edit.
        assert project.set_com_object_sending(obj.db_id, group)
