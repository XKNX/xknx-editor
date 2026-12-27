"""Matrix cells use their column and row labels and share native edits."""

from copy import deepcopy
from uuid import UUID

from packages.vendor.tests.rcp_timing_support import timing_database
from xknxeditor.app.plugin_providers import busch_jaeger_rcp as rcp
from xknxeditor.app.plugins.project.tests.busch_jaeger_rcp_support import current
from xknxeditor.app.plugins.project.tests.rcp_create_support import fresh_project
from xknxeditor.vendor.rcp.defaults import create_project
from xknxeditor.vendor.rcp.pdb.model import Case, Expression, Method
from xknxeditor.vendor.rcp.reader import read_project


def matrix_database():
    database = timing_database()
    prefix = "BJE.RCP.ProductDatabase."
    base = database.definitions[prefix + "Unused+Clock"]

    def add(name, kind, label):
        item = deepcopy(base)
        item.type_name = prefix + name
        item.parent = item.type_name.rsplit("+", 1)[0]
        item.fields.update(
            Type=kind,
            Text=label,
            ItemID=Expression(
                "guid", (str(UUID(int=200 + len(database.definitions))),)
            ),
        )
        item.methods["Create"] = Method(
            "Create",
            1,
            (
                Case(
                    (),
                    Expression(
                        "instance", (item.type_name, tuple(item.fields.items()))
                    ),
                ),
            ),
            (),
        )
        database.definitions[item.type_name] = item

    add("Unused+Matrix", 15, None)
    add("Unused+Matrix+Headings", 16, "Parameter")
    add("Unused+Matrix+Headings+Time", 7, "Time")
    add("Unused+Matrix+First", 16, "First Schedule")
    add("Unused+Matrix+First+Time", 17, None)
    for definition in database.definitions.values():
        definition.children = tuple(
            d.type_name
            for d in database.definitions.values()
            if d.parent == definition.type_name
        )
    return database


def test_matrix_label_less_cells_are_editable_and_undoable(tmp_path, monkeypatch):
    project, node = fresh_project(tmp_path, monkeypatch)
    database = matrix_database()
    monkeypatch.setattr(rcp.PROVIDER._cache(), "database", lambda profile: database)
    try:
        native = create_project(database, 7)
        panel = read_project(native.document)
        matrix = next(
            s for s in panel.functions[0].channels[0].settings if s.kind == "table"
        )
        assert matrix.settings[1].settings[0].visible
        project.import_plugin_project(current(project, node), native.stream())
        rows = [
            row
            for section in project.plugin_sections(
                current(project, node), project.plugin_mapping(current(project, node))
            )
            for row in section.parameters
        ]
        row = next(row for row in rows if row.name == "Matrix+First+Time")
        assert (
            row.label == "First Schedule: Time"
            and row.writable
            and row.value == "00:00"
        )
        original = project.export_plugin_project(current(project, node))
        before = len(project.history())
        project.edit_plugin_parameter(current(project, node), row.ref_id, "07:45")
        assert len(project.history()) == before + 1
        editor = rcp.PROVIDER.editor(current(project, node))
        assert (
            editor.field(editor.channel("Device+Channel"), "Matrix+First+Time").value
            == "07:45"
        )
        project.undo()
        assert project.export_plugin_project(current(project, node)) == original
    finally:
        project.close()
        project._catalog._service.close()
