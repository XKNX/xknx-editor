from packages.vendor.tests.rcp_fixtures import document, panel_root, system_b_download
from xknxeditor.app.plugin_providers import busch_jaeger_rcp as rcp
from xknxeditor.app.plugins.project.tests.busch_jaeger_rcp_support import (
    current,
    rcp_project,
)
from xknxeditor.vendor.powertool.nrbf import write_document


def raw_project(code: int = 9) -> bytes:
    root = panel_root()
    root.members.update(version=3, code=code)
    root.library = f"PDB_{'6136' if code == 9 else '6936'}_100C_101, Version=1.0.2.0, Culture=neutral, PublicKeyToken=null"
    graph = document(root)
    graph.libraries[2] = root.library
    return write_document(graph)


def exchange_project(tmp_path, monkeypatch, service=None):
    proj, nid = rcp_project(tmp_path, monkeypatch, service)
    proj.persist_device_blob(
        current(proj, nid), rcp.STORED_BLOB_NAME, system_b_download(raw_project())
    )
    return proj, nid
