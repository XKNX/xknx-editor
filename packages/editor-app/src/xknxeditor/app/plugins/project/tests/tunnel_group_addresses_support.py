from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from xknxeditor.proj.core import application_digest
from xknxeditor.proj.core.application_digest import BusInterfaceDef

_USB, _FIRST, _SECOND = "BI-0", "BI-1", "BI-2"


def with_tunnels(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fixture's application as one with a USB interface and two tunnels."""
    digest = application_digest.application_digest
    interfaces = (
        BusInterfaceDef(_USB, "USB", 0),
        BusInterfaceDef(_FIRST, "Tunneling", 1),
        BusInterfaceDef(_SECOND, "Tunneling", 2),
    )

    def patched(*args: Any) -> application_digest.ApplicationDigest:
        return dataclasses.replace(digest(*args), bus_interfaces=interfaces)

    monkeypatch.setattr(application_digest, "application_digest", patched)
    monkeypatch.setattr(
        application_digest, "program_bus_interfaces", lambda _program: interfaces
    )
