from contextlib import contextmanager

from packages.vendor.tests.rcp_edit_support import editing_database
from packages.vendor.tests.rcp_groups_support import linked_project
from xknxeditor.app.plugins.project.tests.busch_jaeger_rcp_support import current
from xknxeditor.app.plugins.project.tests.rcp_create_support import fresh_project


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
