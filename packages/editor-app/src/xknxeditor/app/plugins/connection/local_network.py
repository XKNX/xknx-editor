"""What may keep the answers of the gateways from the editor when a search finds none: the network
of a container, a firewall, or on macOS the permission "Local Network", without which macOS drops
what the editor sends to a gateway. The editor cannot find out which of them it is, or whether there
is just no gateway, so the texts only name the likely cause and the way out."""

from __future__ import annotations

import platform
import sys

from xknxeditor.app import feedback
from xknxeditor.app.plugins.connection.messages import S


def _needs_permission() -> bool:
    """Whether this system has the permission: macOS from version 15."""
    if sys.platform != "darwin":
        return False
    return int(platform.mac_ver()[0].split(".")[0] or 0) >= 15


def local_network_hint() -> str | None:
    """What to check when the search found no gateway, or None where nothing is known to block it."""
    if feedback.context.home_assistant:
        # Its container is set up by Home Assistant, not by the user.
        return S.SEARCH_HOME_ASSISTANT_HINT
    if feedback._in_container():  # pyright: ignore[reportPrivateUsage]
        return S.SEARCH_CONTAINER_HINT
    if sys.platform in ("win32", "linux"):
        return S.SEARCH_FIREWALL_HINT
    return S.LOCAL_NETWORK_HINT if _needs_permission() else None
