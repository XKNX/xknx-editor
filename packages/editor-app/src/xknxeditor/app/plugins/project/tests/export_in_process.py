"""Exports a project as the editor does, in a process of its own: the order of a set of texts
differs from process to process. Arguments: project, catalog and destination."""

from __future__ import annotations

import sys
from functools import partial
from pathlib import Path

from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.project.knxproj_manufacturer import catalog_export_sources
from xknxeditor.proj import export_knxproj


def main(project: str, catalog: str, dest: str) -> None:
    export_knxproj(
        Path(project),
        Path(dest),
        schema="20",
        catalog_sources=partial(
            catalog_export_sources, catalog=CatalogService(Path(catalog))
        ),
    )


if __name__ == "__main__":
    main(*sys.argv[1:])
