"""What the tools tell about group objects and parameters: which are linked, which can send, and
that the current parameters hide one, instead of that it does not exist."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.server_support import _FIXTURE, _build, _data
from editor_mcp.tools.project import no_com_object

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_PROGRAM = "M-0008_A-7072-21-5CC3-O000A"
_CHANNEL = f"{_PROGRAM}_MD-1_M-100_MI-1"
_OUTPUT, _STATUS = f"{_CHANNEL}_O-2-0_R-1", f"{_CHANNEL}_O-2-1_R-2"
# The function of the first channel: switching, or a blind, which has other group objects.
_FUNCTION, _BLIND = f"{_CHANNEL}_P-2_R-2", "Venetian"


@asynccontextmanager
async def _button(tmp_path: Path) -> AsyncGenerator[Client]:
    """A push button interface at 1.1.1 whose first output is linked with 1/1/1."""
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        node_id = (
            await _data(
                client, "project_add_device", product_ref_id=product["product_ref_id"]
            )
        )["node_id"]
        await _data(
            client, "project_set_individual_address", node_id=node_id, address="1.1.1"
        )
        await _data(client, "project_create_group_address", address="1/1/1")
        await _data(
            client,
            "project_link_com_object",
            node_id=node_id,
            com_object_ref_id=_OUTPUT,
            group_address="1/1/1",
        )
        yield client


async def _objects(client: Client, **args: Any) -> list[str]:
    found = await _data(
        client, "project_list_com_objects", device_address="1.1.1", **args
    )
    return [item["ref_id"] for item in found["items"]]


async def test_the_objects_without_a_link(tmp_path: Path) -> None:
    async with _button(tmp_path) as client:
        everything = await _objects(client)
        assert await _objects(client, linked_only=True) == [_OUTPUT]
        unlinked = await _objects(client, unlinked_only=True)
        assert unlinked == [ref for ref in everything if ref != _OUTPUT]
        assert _STATUS in unlinked


async def test_the_links_name_their_object_and_whether_it_can_send(
    tmp_path: Path,
) -> None:
    async with _button(tmp_path) as client:
        await _data(
            client,
            "project_set_com_object_flag",
            device_address="1.1.1",
            com_object_ref_id=_OUTPUT,
            flag="transmit",
            value=False,
        )
        (link,) = (
            await _data(client, "project_get_ga_assignments", group_address="1/1/1")
        )["items"]
        assert link["is_sending"] is True
        assert link["flags"]["communication"] is True
        assert link["flags"]["transmit"] is False
        (link,) = (await _data(client, "project_list_links"))["items"]
        number = link["com_object_number"]
        assert link["com_object_ref_id"] == _OUTPUT
        tree = await _data(
            client, "project_parameter_tree", device_address="1.1.1", search="channel 1"
        )
        assert {
            "kind": "comobject",
            "ref_id": _OUTPUT,
            "number": number,
        }.items() <= _object(tree["items"], _OUTPUT).items()


def _object(nodes: list[dict[str, Any]], ref: str) -> dict[str, Any]:
    """The entry of a group object in a parameter tree."""
    for node in nodes:
        if node["kind"] == "comobject" and node["ref_id"] == ref:
            assert node["name"]
            return node
        if found := _object(node.get("children", []), ref):
            return found
    return {}


async def test_a_hidden_object_is_not_called_unknown(tmp_path: Path) -> None:
    async with _button(tmp_path) as client:
        choice = (
            await _data(
                client,
                "project_get_parameter",
                device_address="1.1.1",
                parameter_ref_id=_FUNCTION,
                choice_search=_BLIND,
            )
        )["widget"]["choices"][0]
        # Its objects go with the function, and with them the link.
        await _data(
            client,
            "project_set_parameter",
            device_address="1.1.1",
            parameter_ref_id=_FUNCTION,
            value=str(choice["value"]),
        )
        assert _OUTPUT not in await _objects(client)
        args: dict[str, Any] = {
            "device_address": "1.1.1",
            "com_object_ref_id": _OUTPUT,
        }
        with pytest.raises(Exception, match="is hidden by the device's parameters"):
            await _data(client, "project_get_com_object", **args)
        result = await _data(
            client,
            "project_batch",
            operations=[
                {"op": "link_com_object", "params": {**args, "group_address": "1/1/1"}}
            ],
        )
        assert "is hidden by the device's parameters" in result["results"][0]["error"]
        args["com_object_ref_id"] = _OUTPUT.replace("O-2-0", "O-99-0")
        with pytest.raises(Exception, match="no com-object"):
            await _data(client, "project_get_com_object", **args)


def test_a_hidden_object_of_a_module_in_a_module() -> None:
    """The counters of its instances are left out, as the application declares it."""
    program = "M-0083_A-1"
    ui = SimpleNamespace(
        declared_com_objects=lambda: [{"ref_id": f"{program}_MD-4_SM-1_O-1-0_R-1"}]
    )
    device: Any = SimpleNamespace(node_id=5, dynamic_ui=ui)
    hidden = f"{program}_MD-4_M-15_MI-1_SM-1_M-1_MI-1-1-2_O-1-0_R-1"
    assert "is hidden" in no_com_object(device, hidden)
    assert "no com-object" in no_com_object(device, hidden.replace("O-1", "O-2"))


async def test_a_hidden_parameter_can_be_read(tmp_path: Path) -> None:
    async with _button(tmp_path) as client:
        hidden = next(
            row
            for row in (
                await _data(
                    client,
                    "project_list_parameters",
                    device_address="1.1.1",
                    include_hidden=True,
                    search="dimming",
                )
            )["items"]
            if row.get("visible") is False
        )
        read = await _data(
            client,
            "project_get_parameter",
            device_address="1.1.1",
            parameter_ref_id=hidden["ref_id"],
        )
        assert read == hidden
        with pytest.raises(Exception, match="no parameter"):
            await _data(
                client,
                "project_get_parameter",
                device_address="1.1.1",
                parameter_ref_id=f"{_PROGRAM}_P-99999_R-1",
            )


async def test_an_object_names_the_parameters_that_control_it(tmp_path: Path) -> None:
    async with _button(tmp_path) as client:

        async def controlled_by(com_object: str) -> list[dict[str, Any]]:
            found = await _data(
                client,
                "project_get_com_object",
                device_address="1.1.1",
                com_object_ref_id=com_object,
            )
            return found["controlled_by"]

        page = ["Channel 1 (...)", "K 1 - General (...)"]
        outer, function = await controlled_by(_OUTPUT)
        assert (outer["label"], outer["pages"]) == ("Channel function", page)
        assert function == {
            "ref_id": _FUNCTION,
            "label": "Function",
            "value": "0",
            "value_label": "Switching",
            "pages": page,
        }
        # The status has one more, inside the others.
        assert (await controlled_by(_STATUS))[:2] == [outer, function]
        choices = (
            await _data(
                client,
                "project_get_parameter",
                device_address="1.1.1",
                parameter_ref_id=_FUNCTION,
            )
        )["widget"]["choices"]
        blind = next(c["value"] for c in choices if _BLIND in c["label"])
        await _data(
            client,
            "project_set_parameter",
            device_address="1.1.1",
            parameter_ref_id=_FUNCTION,
            value=str(blind),
        )
        other = next(ref for ref in await _objects(client) if _CHANNEL in ref)
        assert _BLIND in (await controlled_by(other))[1]["value_label"]
