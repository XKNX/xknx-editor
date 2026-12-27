# pyright: reportPrivateUsage=false

from __future__ import annotations

import re
from typing import Any

from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.smarttouch_support import (
    blob,
    current,
    stored_values,
    values,
)
from xknxeditor.app.plugins.project.tests.smarttouch_toolbar_support import (
    APP_OBJECT,
    objects_xml,
)
from xknxeditor.prod import Application, parse_application_xml
from xknxeditor.vendor.smarttouch import ROOT

LIGHT, SCENE, WIDE = 1011, 1012, 10211
PAGE, KITCHEN_PAGE = 10100, 10200
GROUND, KITCHEN, GATE = 3001, 10000, 5100


def window_app() -> Application:
    """The application with group objects; the one of the settings is there only while the clock
    (``CLOCK``) is on."""
    xml = objects_xml()
    clock = clock_ref()
    shown = f'<ComObjectRefRef RefId="{APP_OBJECT}" />'
    assert xml.count(shown) == 1
    xml = xml.replace(
        shown, f'<choose ParamRefId="{clock}"><when test="1">{shown}</when></choose>'
    )
    return parse_application_xml(xml.encode(), "M-0007")[0]


def clock_ref() -> str:
    """The parameter of the clock in the system settings."""
    block = objects_xml().split('Text="Settings 4400"')[1]
    found = re.search(r'<ParameterRefRef RefId="([^"]+)"', block)
    assert found is not None
    return found[1]


def furnish(project: ProjectService, node_id: int) -> None:
    """Two start pages, a floor with a kitchen, a room, controls, a logic function and a
    favourite control."""
    project.smarttouch_add_main_homepage(node_id)
    assert project.smarttouch_add_control(node_id, ROOT, 1, 0, "Light") == LIGHT
    assert project.smarttouch_add_control(node_id, ROOT, 9, 3, "Evening") == SCENE
    assert project.smarttouch_add_page(node_id, name="Second") == PAGE
    assert project.smarttouch_add_floor(node_id, "Ground") == GROUND
    assert project.smarttouch_add_room(node_id, GROUND, "Kitchen") == KITCHEN
    assert project.smarttouch_add_control(node_id, KITCHEN_PAGE, 1, 5, "Hob") == WIDE
    assert project.smarttouch_add_logic_function(node_id, "Gate") == GATE
    assert project.smarttouch_add_favourite(node_id, LIGHT, "Mine") == 1
    project.smarttouch_set_parameter(node_id, clock_ref(), "1")


def link_all(project: ProjectService, node_id: int, middle: int = 0) -> int:
    """Link each group object of the device to a group address of its own; how many."""
    objects = sorted(current(project, node_id).com_objects, key=lambda co: co.id)
    for n, co in enumerate(objects, 1):
        assert co.db_id is not None
        group = project.create_group_address(f"1/{middle}/{n}", f"Group {n}")
        assert group is not None
        assert project.link_com_object_to_ga(co.db_id, group, is_sending=True)
    return len(objects)


def links(project: ProjectService, node_id: int) -> list[tuple[str, str, bool]]:
    """(group object, group address, sending) of each link of the device."""
    found: list[tuple[str, str, bool]] = []
    for co in current(project, node_id).com_objects:
        assert co.db_id is not None
        for link in project.get_links_for_com_object(co.db_id):
            group = project.get_group_address(link.group_address_id)
            assert group is not None
            found.append((co.id, group.address, link.is_sending))
    return sorted(found)


def outcome(project: ProjectService, node_id: int) -> dict[str, Any]:
    """Everything the project keeps of the panel, as shown and as stored."""
    return {
        "values": values(project, node_id),
        "stored": stored_values(project, node_id),
        "navigation": blob(project, node_id),
        "panel": project.smarttouch(node_id),
        "objects": sorted(co.id for co in current(project, node_id).com_objects),
        "links": links(project, node_id),
    }
