from packages.vendor.tests.rcp_edit_support import editing_database
from xknxeditor.vendor.rcp.compile_model import ProjectView
from xknxeditor.vendor.rcp.defaults import create_project
from xknxeditor.vendor.rcp.edit import Editor
from xknxeditor.vendor.rcp.project import Project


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
