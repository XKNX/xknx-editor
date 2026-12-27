from __future__ import annotations

from typing import Any, cast

from editor_gui.plugins.project.ui.configure import ConfigurePanel


def _panel(renamed: list[str]) -> ConfigurePanel:
    def unused(*_args: Any) -> None:
        raise AssertionError("not expected")

    return ConfigurePanel(
        get_devices=list,
        get_selected_device=lambda: None,
        set_selected_device=unused,
        on_param_change=unused,
        on_individual_address_change=unused,
        on_name_change=lambda _device, _old, name: renamed.append(name),
        on_description_change=lambda _device, _old, text: renamed.append(text),
        set_flag=unused,
        get_links_for_com_object=cast(Any, unused),
        get_all_group_addresses=cast(Any, unused),
        on_link_com_object=unused,
        on_unlink_com_object=unused,
        on_auto_create_gas=unused,
        get_device_info=lambda _node_id: None,
    )
