"""The macOS permission "Local Network". Without it macOS drops what the editor sends to a gateway,
and the search only finds nothing. macOS does not tell whether the permission is given."""

from __future__ import annotations

import platform
import sys

from xknxeditor.app.plugins.connection.messages import S


def _needs_permission() -> bool:
    """Whether this system has the permission: macOS from version 15."""
    if sys.platform != "darwin":
        return False
    return int(platform.mac_ver()[0].split(".")[0] or 0) >= 15


def local_network_hint() -> str | None:
    """What to check when the search found no gateway, or None where nothing can block it."""
    return S.LOCAL_NETWORK_HINT if _needs_permission() else None
