"""A folder that cannot be looked into: the system does not even say whether a file is there."""

from __future__ import annotations

import errno
import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

HOW = [
    pytest.param(
        "no permission",
        marks=pytest.mark.skipif(
            os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
            reason="permissions do not stop this user from reading",
        ),
    ),
    "server off",
]


@contextmanager
def no_access(folder: Path, how: str = "server off") -> Generator[None]:
    """``folder`` without the permission for it, or on a server that is off (``how``): Linux then
    reports "Host is down" for every path on the share."""
    if how == "no permission":
        folder.chmod(0)
        try:
            yield
        finally:
            folder.chmod(0o700)
        return
    folder.rename(folder.with_name(f"{folder.name} on the server"))
    real = os.stat

    def stat(path: Any, *args: Any, **options: Any) -> os.stat_result:
        if isinstance(path, (str, os.PathLike)) and Path(path).is_relative_to(folder):
            raise OSError(errno.EHOSTDOWN, "Host is down", str(path))
        return real(path, *args, **options)

    with patch.object(os, "stat", stat):
        yield
