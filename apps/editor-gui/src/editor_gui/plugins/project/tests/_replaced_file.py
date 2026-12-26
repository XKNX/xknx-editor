"""Another program puts another project in the place of the open project's file, or deletes it."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from xknxeditor.proj import ProjectService

HOW = ["replaced", "deleted"]
not_on_windows = pytest.mark.skipif(
    os.name == "nt", reason="Windows does not replace or delete an open project file"
)


def take_file(path: Path, how: str) -> None:
    """Delete the project file ``path``, or replace it by another project (``how``)."""
    if how == "deleted":
        path.unlink()
        return
    other = path.with_name("another.xknx")
    svc = ProjectService()
    pid = svc.create(other, name="Another")
    svc.create_group_address(pid, 0, 1, "another")
    svc.close(pid)
    os.replace(other, path)
