"""What the command palette lists of the open project: devices, building parts, functions and group
addresses, as their lists name them, and what choosing one does."""

from __future__ import annotations

from collections.abc import Iterator
from functools import partial
from typing import TYPE_CHECKING

from editor_gui.app.palette_search import PaletteItem
from xknxeditor.app.device import device_label
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.space_text import function_text, space_label

if TYPE_CHECKING:
    from collections.abc import Sequence

    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.proj.core.service import SpaceInfo

# Between the building parts of a path, as between the settings and their page.
PATH_SEPARATOR = " > "


def project_items(service: ProjectService) -> list[PaletteItem]:
    items = [
        PaletteItem(
            device_label(device),
            S.PANEL_DEVICE,
            partial(_show_device, service, device.node_id),
            description=device.description,
        )
        for device in service.devices
    ]
    items.extend(_building_items(service, service.get_space_tree(), ()))
    group_address = S.PANEL_GROUP_ADDRESS
    items.extend(
        PaletteItem(
            f"{ga.address}  {ga.name}" if ga.name else ga.address,
            group_address,
            partial(_show_group_address, service, ga.id),
            description=ga.description,
        )
        for ga in service.group_addresses
    )
    return items


def _building_items(
    service: ProjectService, spaces: Sequence[SpaceInfo], above: tuple[str, ...]
) -> Iterator[PaletteItem]:
    """The building parts ``spaces`` below those named ``above``, each followed by its functions
    and what is in it, as in the Buildings tree."""
    where = PATH_SEPARATOR.join(above) or S.SPACES_ROOT_BUILDINGS
    for space in spaces:
        label = space_label(space)
        path = (*above, label)
        yield PaletteItem(
            label,
            where,
            partial(_show_space, service, space.id),
            description=space.description,
            show_where=True,
        )
        yield from _building_items(service, space.children, path)
        for function in space.functions:
            yield PaletteItem(
                function_text(function),
                PATH_SEPARATOR.join(path),
                partial(_show_function, service, function.id),
                description=function.description,
                show_where=True,
            )


# An entry can be chosen after its element was deleted (over MCP): nothing happens then.


def _show_device(service: ProjectService, node_id: int) -> None:
    device = service.find_device_by_node_id(node_id)
    if device is not None:
        service.selected_device = device
        service.focus_editor()


def _show_group_address(service: ProjectService, ga_id: int) -> None:
    if service.get_group_address(ga_id) is not None:
        service.request_group_address(ga_id)
        service.focus_group_addresses()


def _show_space(service: ProjectService, space_id: int) -> None:
    if service.find_space(space_id) is not None:
        service.request_building_element("space", space_id)
        service.focus_buildings()


def _show_function(service: ProjectService, function_id: int) -> None:
    if service.find_function(function_id) is not None:
        service.request_building_element("function", function_id)
        service.focus_buildings()
