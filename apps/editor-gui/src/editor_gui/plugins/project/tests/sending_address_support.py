from __future__ import annotations

from xknxeditor.app.plugins.project.service import ProjectService


def _senders(proj: ProjectService, co_id: int) -> list[int]:
    return [
        link.group_address_id
        for link in proj.get_links_for_com_object(co_id)
        if link.is_sending
    ]
