from __future__ import annotations

from editor_gui.plugins.project.ui.element_details import ElementDetailsPanel
from xknxeditor.app.plugins.project.service import ProjectService


def _panel(
    project: ProjectService, interfaces: list[tuple[str, str]] | None = None
) -> ElementDetailsPanel:
    return ElementDetailsPanel(
        on_rename=project.rename_element,
        on_set_description=project.set_element_description,
        on_set_address=project.set_element_address,
        on_set_status=project.set_completion_status,
        on_set_medium=project.set_element_medium,
        on_set_security=project.set_element_security,
        on_set_central=project.set_group_address_central,
        on_set_written_by_another_program=project.set_element_written_by_another_program,
        on_set_ip_routing=lambda latency, address: project.set_ip_routing(
            latency=latency, multicast_address=address
        ),
        on_set_backbone_security=project.set_element_backbone_security,
        on_set_bus_connection=project.set_backbone_bus_connection,
        found_interfaces=lambda: interfaces or [],
        on_set_dpt=project.set_element_dpt,
        on_set_domain_address=project.set_element_domain_address,
        on_set_number=lambda trade_id, number: project.set_trade_field(
            trade_id, "number", number
        ),
        get_bus_load=project.bus_load_texts,
    )
