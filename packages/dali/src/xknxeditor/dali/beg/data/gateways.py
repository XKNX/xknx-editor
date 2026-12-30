"""Gateway models (mainDevice_3.csv rows with a KNX application number)."""

from xknxeditor.dali.beg.catalog import GatewayModel

# fmt: off
GATEWAY_MODELS: tuple[GatewayModel, ...] = (
    GatewayModel(7401, "LNG_MENU_GATEWAY", 2, "1.1", 1, 1, 1, "BEG100"),
    GatewayModel(7402, "LNG_MENU_GATEWAY_MM", 2, "2.0", 1, 1, 1, "BEG100"),
    GatewayModel(7416, "LNG_MENU_GATEWAY_MINI", 4, "2.2", 1, 1, 0, "BEG100"),
    GatewayModel(7415, "LNG_MENU_GATEWAY_2CH", 3, "2.1", 2, 1, 0, "BEG100"),
    GatewayModel(7405, "LNG_MENU_GATEWAY", 2, "1.2", 1, 1, 1, "BEG100"),
    GatewayModel(7417, "LNG_MENU_GATEWAY_BMS", 6, "2.3", 1, 1, 1, "BEG100"),
)
# fmt: on
