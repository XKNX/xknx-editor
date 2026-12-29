from __future__ import annotations

import asyncio
import json
from typing import Any

from fastmcp import Client
from mcp.client.subscriptions import ResourceUpdated, Subscription

from editor_mcp.tools.operations import OPERATIONS_URI


async def _updated(stream: Subscription) -> None:
    # Allow for Python GC pauses during full test runs on busy CI machines.
    assert await asyncio.wait_for(anext(stream), 30) == ResourceUpdated(
        uri=OPERATIONS_URI
    )


async def _read(client: Client) -> dict[str, Any]:
    content = await client.read_resource(OPERATIONS_URI)
    return json.loads(content[0].text)
