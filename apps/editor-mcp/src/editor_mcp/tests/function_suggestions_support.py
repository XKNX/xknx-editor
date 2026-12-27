from __future__ import annotations

from fastmcp import Client

from editor_mcp.tests.server_support import _FIXTURE, _data

_PROGRAM = "M-0008_A-7072-21-5CC3-O000A"


def _ref(channel: int, number: int) -> str:
    """Group object ``number`` of a channel of the button interface: 0 the output, 1 the input
    for the state."""
    return f"{_PROGRAM}_MD-1_M-{channel}00_MI-1_O-2-{number}_R-{number + 1}"


async def _button(client: Client) -> int:
    await _data(client, "catalog_import_product", path=str(_FIXTURE))
    product = (await _data(client, "catalog_list_products"))["items"][0]
    return (
        await _data(
            client, "project_add_device", product_ref_id=product["product_ref_id"]
        )
    )["node_id"]


async def _listen_only(client: Client, node_id: int, ref: str) -> None:
    """Make the output of a channel the switching object of an actuator."""
    for flag, value in (("transmit", False), ("read", False), ("write", True)):
        await _data(
            client,
            "project_set_com_object_flag",
            node_id=node_id,
            com_object_ref_id=ref,
            flag=flag,
            value=value,
        )
