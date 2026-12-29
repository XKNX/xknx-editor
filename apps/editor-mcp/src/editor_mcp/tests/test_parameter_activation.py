"""Hidden parameters through MCP: listed with their section, the edits that show one (as
project_batch operations), and a set on a hidden parameter that names those edits."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.tests.server_support import _FIXTURE, _build, _data
from editor_mcp.tools import project as project_tools

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_APP = "M-0008_A-7072-21-5CC3-O000A"
# "Type of blind/shutter" of the first channel: shown once its "Function" is blind/shutter.
_BLIND_TYPE = f"{_APP}_MD-1_M-100_MI-1_P-361_R-577"
# "Function" of the channels, and "When pressed" of the first one (shown while it switches).
_FUNCTION = f"{_APP}_MD-1_M-100_MI-1_P-2_R-2"
_FUNCTION_SECOND = f"{_APP}_MD-1_M-200_MI-1_P-2_R-2"
_PRESSED = f"{_APP}_MD-1_M-100_MI-1_UP-3_R-6"
# "Debounce time" of the second channel.
_DEBOUNCE_SECOND = f"{_APP}_MD-1_M-200_MI-1_UP-35_R-137"
# "Scene number" of the two keys together: behind switches the application calculates.
_SCENE = f"{_APP}_MD-2_M-250_MI-1_UP-91_R-103"
# A parameter no user ever sees (Access None).
_INTERNAL = f"{_APP}_P-1_R-2"


@pytest.fixture(autouse=True)
def _time_to_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    """A busy computer can take longer for a plan than the window may wait."""
    monkeypatch.setattr(project_tools, "_PLANNING_LIMIT", 300.0)


async def _device(client: Client, tmp_path: Path) -> int:
    await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
    await _data(client, "catalog_import_product", path=str(_FIXTURE))
    product = (await _data(client, "catalog_list_products"))["items"][0]
    return (
        await _data(
            client, "project_add_device", product_ref_id=product["product_ref_id"]
        )
    )["node_id"]


async def _visible(client: Client, node_id: int) -> dict[str, dict[str, Any]]:
    items = (await _data(client, "project_list_parameters", node_id=node_id))["items"]
    return {item["ref_id"]: item for item in items}


async def test_hidden_parameters_are_listed_with_their_section(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _device(client, tmp_path)
        visible = await _visible(client, node_id)
        assert _BLIND_TYPE not in visible
        assert all("visible" not in item for item in visible.values())

        items = (
            await _data(
                client, "project_list_parameters", node_id=node_id, include_hidden=True
            )
        )["items"]
        by_ref = {item["ref_id"]: item for item in items}
        hidden = by_ref[_BLIND_TYPE]
        assert hidden["visible"] is False
        assert "Type of blind/shutter" in hidden["label"]
        assert hidden["section"]
        assert all(by_ref[ref]["visible"] is True for ref in visible)
        # Parameters no user ever sees are not listed, and each one is listed once.
        assert _INTERNAL not in by_ref
        assert len(by_ref) == len(items)

        found = (
            await _data(
                client,
                "project_list_parameters",
                node_id=node_id,
                include_hidden=True,
                search="type of blind",
                compact=True,
            )
        )["items"]
        assert found
        assert all(
            set(item) >= {"ref_id", "label", "visible", "section"} for item in found
        )


async def test_a_plan_shows_the_parameter_in_one_batch(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _device(client, tmp_path)
        plan = await _data(
            client,
            "project_plan_parameter",
            node_id=node_id,
            parameter_ref_id=_BLIND_TYPE,
        )
        assert [(s["label"].strip(), s["value"]) for s in plan["steps"]] == [
            ("Function", "2")
        ]
        step = plan["steps"][0]
        assert step["section"]
        assert step["current_value"] != "2"
        assert "value_label" in step
        assert plan["also_shown"] > 0
        # Planning changes nothing.
        assert _BLIND_TYPE not in await _visible(client, node_id)

        applied = await _data(client, "project_batch", operations=plan["operations"])
        assert applied["applied"] is True
        assert _BLIND_TYPE in await _visible(client, node_id)

        # Shown now: nothing left to do.
        again = await _data(
            client,
            "project_plan_parameter",
            node_id=node_id,
            parameter_ref_id=_BLIND_TYPE,
        )
        assert again["steps"] == [] and again["operations"] == []


async def test_a_long_search_does_not_hold_up_the_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _device(client, tmp_path)
        shown = await _visible(client, node_id)
        targets = [{"parameter_ref_id": _BLIND_TYPE}]
        with monkeypatch.context() as patch:
            patch.setattr(project_tools, "_PLANNING_LIMIT", 0.0)
            with pytest.raises(ToolError, match="no plan was found within 0 s"):
                await client.call_tool(
                    "project_plan_parameter", {"node_id": node_id, "targets": targets}
                )
            # A set that is refused looks for a plan too, for its message.
            with pytest.raises(ToolError, match="no plan was found within 0 s"):
                await client.call_tool(
                    "project_set_parameter",
                    {"node_id": node_id, "parameter_ref_id": _BLIND_TYPE, "value": "1"},
                )
        assert await _visible(client, node_id) == shown
        plan = await _data(
            client, "project_plan_parameter", node_id=node_id, targets=targets
        )
        assert plan["steps"]


async def test_the_refused_edits_of_a_batch_share_the_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each looks for what shows its parameter, for the message."""
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _device(client, tmp_path)
        monkeypatch.setattr(project_tools, "_PLANNING_LIMIT", 5.0)
        limits: list[float | None] = []
        now = 100.0
        plan = project_tools.activation_plan

        def slowly(device: Any, goals: Any, *, limit: float | None = None) -> Any:
            nonlocal now
            limits.append(limit)
            now += 3
            return plan(device, goals, limit=0.0 if limit == 2.0 else None)

        monkeypatch.setattr(project_tools, "activation_plan", slowly)
        monkeypatch.setattr(
            project_tools, "time", SimpleNamespace(monotonic=lambda: now)
        )
        operation = {
            "op": "set_parameter",
            "params": {
                "node_id": node_id,
                "parameter_ref_id": _BLIND_TYPE,
                "value": "1",
            },
        }
        batch = await _data(
            client, "project_batch", operations=[operation] * 4, atomic=False
        )
        assert limits == [5.0, 2.0]
        errors = [result["error"] for result in batch["results"]]
        assert len(errors) == 4 and all("is not visible" in e for e in errors)
        assert all(
            "project_plan_parameter tells how to show it" in e for e in errors[1:]
        )


async def test_a_plan_with_a_value_ends_with_setting_it(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _device(client, tmp_path)
        # Learn a choice other than the current one from the shown parameter, then go back.
        plan = await _data(
            client,
            "project_plan_parameter",
            node_id=node_id,
            parameter_ref_id=_BLIND_TYPE,
        )
        await _data(client, "project_batch", operations=plan["operations"])
        shown = await _data(
            client,
            "project_get_parameter",
            node_id=node_id,
            parameter_ref_id=_BLIND_TYPE,
        )
        other = next(
            c for c in shown["widget"]["choices"] if str(c["value"]) != shown["value"]
        )
        await _data(client, "project_undo")
        assert _BLIND_TYPE not in await _visible(client, node_id)

        plan = await _data(
            client,
            "project_plan_parameter",
            node_id=node_id,
            parameter_ref_id=_BLIND_TYPE,
            value_label=other["label"],
        )
        last = plan["operations"][-1]["params"]
        assert (last["parameter_ref_id"], last["value"]) == (
            _BLIND_TYPE,
            str(other["value"]),
        )
        await _data(client, "project_batch", operations=plan["operations"])
        assert (await _visible(client, node_id))[_BLIND_TYPE]["value"] == str(
            other["value"]
        )

        with pytest.raises(ToolError, match="no choice labelled"):
            await client.call_tool(
                "project_plan_parameter",
                {
                    "node_id": node_id,
                    "parameter_ref_id": _BLIND_TYPE,
                    "value_label": "no such choice",
                },
            )


async def test_a_parameter_behind_calculated_switches(tmp_path: Path) -> None:
    """The same calculation is on the way of many plans: it is only tried once."""
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _device(client, tmp_path)
        plan = await _data(
            client,
            "project_plan_parameter",
            node_id=node_id,
            parameter_ref_id=_SCENE,
        )
        await _data(client, "project_batch", operations=plan["operations"])
        assert _SCENE in await _visible(client, node_id)


async def test_setting_a_hidden_parameter_names_the_switches(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _device(client, tmp_path)
        with pytest.raises(ToolError) as raised:
            await client.call_tool(
                "project_set_parameter",
                {"node_id": node_id, "parameter_ref_id": _BLIND_TYPE, "value": "0"},
            )
        message = str(raised.value)
        assert "is not visible" in message
        assert "to show it, set first: " in message
        assert "Function" in message and "project_plan_parameter" in message


async def test_a_parameter_no_plan_shows(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _device(client, tmp_path)
        with pytest.raises(ToolError, match="never shown to users"):
            await client.call_tool(
                "project_plan_parameter",
                {"node_id": node_id, "parameter_ref_id": _INTERNAL},
            )
        with pytest.raises(ToolError, match="not a parameter of this device"):
            await client.call_tool(
                "project_plan_parameter",
                {"node_id": node_id, "parameter_ref_id": f"{_APP}_P-99999_R-99999"},
            )


async def _refused(client: Client, match: str, **args: Any) -> None:
    with pytest.raises(ToolError, match=match):
        await client.call_tool("project_plan_parameter", args)


async def test_several_parameters_are_set_as_one_undo_step(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _device(client, tmp_path)
        before = await _visible(client, node_id)
        steps = len((await _data(client, "project_history"))["items"])
        plan = await _data(
            client,
            "project_plan_parameter",
            node_id=node_id,
            targets=[
                {"parameter_ref_id": _BLIND_TYPE, "value": 0},
                {"parameter_id": _DEBOUNCE_SECOND.rsplit("_R-", 1)[0], "value": "40"},
                # Only shown.
                {"parameter_ref_id": _FUNCTION_SECOND},
            ],
        )
        assert "parameter_ref_id" not in plan and "label" not in plan
        assert [t["parameter_ref_id"] for t in plan["targets"]] == [
            _BLIND_TYPE,
            _DEBOUNCE_SECOND,
            _FUNCTION_SECOND,
        ]
        assert [(s["parameter_ref_id"], s["value"]) for s in plan["steps"]] == [
            (_FUNCTION, "2"),
            (_BLIND_TYPE, "0"),
            (_DEBOUNCE_SECOND, "40"),
        ]
        assert await _visible(client, node_id) == before

        applied = await _data(
            client,
            "project_batch",
            operations=plan["operations"],
            one_undo_step=True,
        )
        assert (applied["applied"], applied["ok"]) == (True, 3)
        after = await _visible(client, node_id)
        assert (after[_BLIND_TYPE]["value"], after[_DEBOUNCE_SECOND]["value"]) == (
            "0",
            "40",
        )
        history = (await _data(client, "project_history"))["items"]
        assert len(history) == steps + 1
        await _data(client, "project_undo")
        assert await _visible(client, node_id) == before
        await _data(client, "project_redo")
        assert await _visible(client, node_id) == after


async def test_a_plan_has_only_the_edits_that_are_needed(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _device(client, tmp_path)

        async def plan(*values: tuple[str, str]) -> dict[str, Any]:
            return await _data(
                client,
                "project_plan_parameter",
                node_id=node_id,
                targets=[{"parameter_ref_id": r, "value": v} for r, v in values],
            )

        wanted = [(_FUNCTION, "2"), (_BLIND_TYPE, "0"), (_DEBOUNCE_SECOND, "40")]
        first = await plan(*wanted)
        assert len(first["operations"]) == 3
        await _data(client, "project_batch", operations=first["operations"])

        # Everything is set: nothing to do, and the targets are still named.
        again = await plan(*wanted)
        assert again["steps"] == [] and again["operations"] == []
        assert [t["parameter_ref_id"] for t in again["targets"]] == [
            ref for ref, _ in wanted
        ]
        alone = await _data(
            client,
            "project_plan_parameter",
            node_id=node_id,
            parameter_ref_id=_BLIND_TYPE,
            value="0",
        )
        assert alone["operations"] == []
        # Only the one that differs.
        changed = await plan(*wanted[:2], (_DEBOUNCE_SECOND, "50"))
        assert [(s["parameter_ref_id"], s["value"]) for s in changed["steps"]] == [
            (_DEBOUNCE_SECOND, "50")
        ]


async def test_targets_that_exclude_each_other(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _device(client, tmp_path)
        # "When pressed" is shown now, but not with the function the blind type needs.
        await _refused(
            client,
            "cannot be set together",
            node_id=node_id,
            targets=[
                {"parameter_ref_id": _PRESSED, "value": "2"},
                {"parameter_ref_id": _BLIND_TYPE},
            ],
        )
        # Each one that cannot be reached is named, not only the first.
        with pytest.raises(ToolError) as raised:
            await client.call_tool(
                "project_plan_parameter",
                {
                    "node_id": node_id,
                    "targets": [
                        {"parameter_ref_id": _INTERNAL},
                        {"parameter_ref_id": _DEBOUNCE_SECOND, "value": "abc"},
                    ],
                },
            )
        assert "never shown to users" in str(raised.value)
        assert "Debounce" in str(raised.value)


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({}, "exactly one of parameter_ref_id or targets"),
        (
            {"parameter_ref_id": _BLIND_TYPE, "targets": []},
            "exactly one of parameter_ref_id or targets",
        ),
        ({"targets": []}, "targets is empty"),
        (
            {"targets": [{"parameter_ref_id": _FUNCTION}], "value": "1"},
            "the value of each target",
        ),
        ({"targets": [{"ref_id": _FUNCTION}]}, "unknown keys in a target: ref_id"),
        ({"targets": [{"value": "1"}]}, "exactly one of parameter_ref_id"),
        (
            {
                "targets": [
                    {"parameter_ref_id": _FUNCTION, "value": "1", "value_label": "x"}
                ]
            },
            "not both",
        ),
        ({"targets": [{"parameter_id": f"{_APP}_P-99999"}]}, "no parameter"),
        (
            {"targets": [{"parameter_ref_id": "x", "value_label": "y"}]},
            "no parameter 'x'",
        ),
    ],
)
async def test_unclear_targets_are_refused(
    tmp_path: Path, args: dict[str, Any], message: str
) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _device(client, tmp_path)
        await _refused(client, message, node_id=node_id, **args)


@pytest.mark.parametrize("atomic", [True, False])
async def test_one_undo_step_of_a_batch_that_fails(
    tmp_path: Path, atomic: bool
) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _device(client, tmp_path)

        def rename(name: str) -> dict[str, Any]:
            return {"op": "rename_device", "params": {"node_id": node_id, "name": name}}

        async def name() -> str:
            return (await _data(client, "project_get_device", node_id=node_id))["name"]

        await _data(client, "project_rename_device", node_id=node_id, name="Before")
        await _data(client, "project_rename_device", node_id=node_id, name="Undone")
        await _data(client, "project_undo")
        steps = len((await _data(client, "project_history"))["items"])
        wrong = {
            "op": "set_parameter",
            "params": {"node_id": node_id, "parameter_ref_id": "x", "value": "1"},
        }
        result = await _data(
            client,
            "project_batch",
            operations=[rename("One"), wrong, rename("Two")],
            atomic=atomic,
            one_undo_step=True,
        )
        assert result["rolled_back"] is atomic
        if atomic:
            # As if nothing had been done: what was undone can still be done again.
            assert await name() == "Before"
            assert len((await _data(client, "project_history"))["items"]) == steps
            await _data(client, "project_redo")
            assert await name() == "Undone"
        else:
            assert await name() == "Two"
            await _data(client, "project_undo")
            assert await name() == "Before"
