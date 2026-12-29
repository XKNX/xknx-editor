"""What tests of an edit of several devices need: the devices as they are in memory, those of the
project opened again, and how often all devices are read."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from typing import Any

import pytest

from xknxeditor.app.plugins.project.service import ProjectService


def devices_state(proj: ProjectService) -> dict[int, Any]:
    """What the devices in memory hold: parameters, group objects, flags, links, plug-in data and
    the keys of secure ones."""
    state: dict[int, Any] = {}
    for d in proj.devices:
        assert d.dynamic_ui is not None
        shown = d.dynamic_ui.active_parameter_ref_ids()
        security = proj._group_security(d)
        state[d.node_id] = (
            {ref: d.get_param_value(ref) for ref in shown},
            {
                co.id: (
                    co.db_id,
                    repr(co.flags),
                    co.priority,
                    co.dpt.code,
                    [
                        (link.id, link.group_address_id, link.is_sending)
                        for link in proj.get_links_for_com_object(co.db_id)
                    ],
                )
                for co in d.com_objects
                if co.db_id is not None
            },
            {co.id for co in d.get_visible_com_objects()},
            {entry.name: bytes(entry.data) for entry in d.binary_data},
            repr(proj.device_keys(d)),
            None if security is None else repr((security.keys, security.senders)),
        )
    return state


def reopened_state(proj: ProjectService, password: str | None = None) -> dict[int, Any]:
    path = proj.path
    assert path is not None
    proj.close()
    proj.open(path, password)
    return devices_state(proj)


def count_full_reads(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> list[int]:
    """Gets an entry each time all devices are read with their contents."""
    reads: list[int] = []
    read = proj._svc.devices

    def counted(project_id: str, *, with_contents: bool = False) -> Any:
        if with_contents:
            reads.append(1)
        return read(project_id, with_contents=with_contents)

    monkeypatch.setattr(proj._svc, "devices", counted)
    return reads
