"""MCP tools for comments, installation hints, descriptions, numbers, group object properties,
the project name, all links and catalog product details/export."""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from sqlalchemy.orm import Session

from editor_mcp.server import build_server
from editor_mcp.tests.details_support import _device
from editor_mcp.tests.server_support import _FIXTURE, _build, _data
from xknxeditor.app.device import com_object_display_name
from xknxeditor.app.plugins.catalog.messages import S as CatalogS
from xknxeditor.app.plugins.project.tests.filter_table_unloaded_devices_support import (
    _as_coupler,
    _link_across,
    _lose_product,
    _two_lines,
    _with_filter_table,
)
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Project

_needs_fixture = pytest.mark.skipif(
    not _FIXTURE.exists(), reason="knxprod fixture missing"
)


async def _error(client: Client, tool: str, match: str, **args: Any) -> None:
    with pytest.raises(Exception, match=match):
        await client.call_tool(tool, args)


def _find_space(spaces: list[dict[str, Any]], space_id: int) -> dict[str, Any]:
    for space in spaces:
        if space["id"] == space_id:
            return space
        with contextlib.suppress(LookupError):
            return _find_space(space.get("children", []), space_id)
    raise LookupError(space_id)


@_needs_fixture
async def test_coupler_filter_table_errors_for_a_non_coupler(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        device = (await _data(client, "project_list_devices"))["items"][0]
        address = device["individual_address"]
        # A regular device routes nothing: the tool refuses it, by node_id and by address.
        await _error(client, "coupler_filter_table", "no coupler", node_id=node_id)
        await _error(
            client, "coupler_filter_table", "no coupler", device_address=address
        )


@_needs_fixture
async def test_coupler_filter_table_counts_devices_without_product_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_filter_table(monkeypatch)
    lines = _two_lines(tmp_path)
    _lose_product(lines.path, lines.outside)
    mcp, project = _build(tmp_path)
    _as_coupler(project._catalog)  # pyright: ignore[reportPrivateUsage]
    project.open(lines.path)
    assert [d.node_id for d in project.unloaded_devices] == [lines.outside]
    async with Client(mcp) as client:
        table = await _data(client, "coupler_filter_table", device_address="1.1.0")
        assert [e["address"] for e in table["entries"]] == ["1/0/1"]
        assert table["needs_download"] is False
        _link_across(project, lines)
        table = await _data(client, "coupler_filter_table", node_id=lines.coupler)
        assert table["needs_download"] is True
        listed = await _data(client, "project_list_devices", download_pending_only=True)
        parts = {d["node_id"]: d["pending_download_parts"] for d in listed["items"]}
        assert parts[lines.coupler] == ["group_communication"]
        project.set_device_commissioning(lines.coupler, communication_part_loaded=False)
        table = await _data(client, "coupler_filter_table", node_id=lines.coupler)
        assert table["needs_download"] is True
    project.close()


async def test_project_info_gives_the_numbers_of_an_imported_project(
    tmp_path: Path,
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        info = await _data(client, "project_info")
        assert (info["project_number"], info["contract_number"]) == ("", "")
        project.close()
        with Session(make_engine(url_for(tmp_path / "p.xknx"))) as session:
            session.query(Project).one().extra_attributes = {
                "ProjectNumber": "4711",
                "ContractNumber": "AB-99",
            }
            session.commit()
        await _data(client, "project_open", path=str(tmp_path / "p.xknx"))
        info = await _data(client, "project_info")
        assert (info["project_number"], info["contract_number"]) == ("4711", "AB-99")


async def test_project_comment_as_text_and_paragraphs(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        empty = await _data(client, "project_get_comment", kind="project")
        assert (empty["text"], empty["paragraphs"]) == ("", [])

        written = await _data(
            client, "project_set_comment", kind="project", text="First\nSecond"
        )
        assert written["text"] == "First\nSecond"
        assert written["paragraphs"] == [[{"text": "First"}], [{"text": "Second"}]]
        # Stored as RTF, the way the Comment tab stores it.
        assert (project.comment("project", 0) or "").startswith("{\\rtf1")

        formatted = await _data(
            client,
            "project_set_comment",
            kind="project",
            paragraphs=[[{"text": "Bold", "bold": True}, {"text": " plain"}]],
        )
        assert formatted["paragraphs"] == [
            [{"text": "Bold", "bold": True}, {"text": " plain"}]
        ]
        assert formatted["text"] == "Bold plain"

        await _data(client, "project_undo")
        again = await _data(client, "project_get_comment", kind="project")
        assert again["text"] == "First\nSecond"

        cleared = await _data(client, "project_set_comment", kind="project", text="")
        assert cleared["text"] == ""

        await _error(
            client,
            "project_set_comment",
            "exactly one of text or paragraphs",
            kind="project",
        )
        await _error(
            client,
            "project_set_comment",
            "unknown run fields",
            kind="project",
            paragraphs=[[{"text": "x", "colour": "red"}]],
        )


@_needs_fixture
async def test_device_comment_and_installation_hints(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        await _data(
            client,
            "project_set_comment",
            kind="device",
            element_id=node_id,
            field="installation_hints",
            text="Mount 1.5 m above the floor",
        )
        await _data(
            client,
            "project_set_comment",
            kind="device",
            element_id=node_id,
            text="Replaced in 2026",
        )
        hints = await _data(
            client,
            "project_get_comment",
            kind="device",
            element_id=node_id,
            field="installation_hints",
        )
        comment = await _data(
            client, "project_get_comment", kind="device", element_id=node_id
        )
        assert hints["text"] == "Mount 1.5 m above the floor"
        assert comment["text"] == "Replaced in 2026"

        await _error(
            client,
            "project_get_comment",
            "no device with id",
            kind="device",
            element_id=999999,
        )
        await _error(
            client,
            "project_get_comment",
            "only a device has installation hints",
            kind="project",
            field="installation_hints",
        )

        batch = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "set_comment",
                    "params": {
                        "kind": "device",
                        "element_id": node_id,
                        "text": "From a batch",
                    },
                },
                {"op": "set_comment", "params": {"kind": "nothing", "text": "x"}},
            ],
            atomic=False,
        )
        assert [r["status"] for r in batch["results"]] == ["ok", "error"]
        comment = await _data(
            client, "project_get_comment", kind="device", element_id=node_id
        )
        assert comment["text"] == "From a batch"


async def test_descriptions_and_numbers_of_topology_and_groups(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        area_id = (
            await _data(client, "project_create_area", area_number=6, name="Ground")
        )["area_id"]
        line_id = (
            await _data(
                client, "project_create_line", area_id=area_id, line_number=1, name="L"
            )
        )["line_id"]

        await _data(
            client,
            "project_set_description",
            kind="area",
            element_id=area_id,
            description="Ground floor",
        )
        await _data(
            client,
            "project_set_description",
            kind="line",
            element_id=line_id,
            description="Main line",
        )
        areas = (await _data(client, "project_topology"))["items"]
        area = next(a for a in areas if a["id"] == area_id)
        assert area["description"] == "Ground floor"
        # The area's main line 6.0 first, then the line 6.1.
        assert [ln["description"] for ln in area["lines"]] == ["", "Main line"]

        element = await _data(
            client, "project_set_number", kind="line", element_id=line_id, number="3"
        )
        assert (element["type"], element["address"], element["number"]) == (
            "line",
            "6.3",
            "3",
        )
        await _data(
            client, "project_set_number", kind="area", element_id=area_id, number="7"
        )
        details = await _data(
            client, "project_get_element", kind="line", element_id=line_id
        )
        assert details["address"] == "7.3"
        assert details["description"] == "Main line"
        await _error(
            client,
            "project_set_number",
            ".",
            kind="area",
            element_id=area_id,
            number="16",
        )

        main = project.create_group_range(None, "Lights")
        assert main is not None
        middle = project.create_group_range(main, "Switching")
        assert middle is not None
        await _data(
            client,
            "project_set_description",
            kind="group_range",
            element_id=middle,
            description="All switching",
        )
        changed = await _data(
            client,
            "project_set_number",
            kind="group_range",
            element_id=middle,
            number="5",
        )
        assert changed["type"] == "middle_group"
        assert changed["number"] == "5"
        assert changed["description"] == "All switching"

        ga_id = (
            await _data(
                client, "project_create_group_address", address="1/1/1", name="Hall"
            )
        )["group_address_id"]
        renumbered = await _data(
            client,
            "project_set_number",
            kind="group_address",
            element_id=ga_id,
            number="1/1/7",
        )
        assert renumbered["address"] == "1/1/7"
        await _data(
            client,
            "project_set_description",
            kind="group_address",
            element_id=ga_id,
            description="Hall light",
        )
        ga = await _data(client, "project_get_group_address", group_address_id=ga_id)
        assert ga["description"] == "Hall light"

        building = (await _data(client, "project_spaces"))["items"][0]["id"]
        space_id = (
            await _data(
                client,
                "project_create_space",
                space_type="Room",
                name="Kitchen",
                parent_id=building,
            )
        )["space_id"]
        await _data(
            client,
            "project_set_number",
            kind="space",
            element_id=space_id,
            number="0.12",
        )
        batch = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "set_description",
                    "params": {
                        "kind": "space",
                        "element_id": space_id,
                        "description": "Next to the hall",
                    },
                }
            ],
        )
        assert batch["ok"] == 1
        space = _find_space((await _data(client, "project_spaces"))["items"], space_id)
        assert (space["number"], space["description"]) == ("0.12", "Next to the hall")

        await _error(
            client,
            "project_set_description",
            "no area with id",
            kind="area",
            element_id=999999,
            description="x",
        )


async def test_a_group_address_tells_the_functions_it_is_in(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        building = project.get_space_tree()[0]
        room = project.create_space(building.id, "Room", "Kitchen")
        address = project.create_group_address("1/1/1", "Lamp")
        assert room is not None and address is not None

        async def functions() -> Any:
            return (
                await _data(
                    client,
                    "project_get_element",
                    kind="group_address",
                    element_id=address,
                )
            )["functions"]

        assert await functions() == []
        light = project.create_function(room, "FT-1", "Light")
        assert light is not None
        for role in ("SwitchOnOff", "InfoOnOff"):
            project.add_function_group_address(light, address, role)
        assert await functions() == [
            {
                "function_id": light,
                "name": "Light",
                "function_type": "FT-1",
                "role": role,
                "space_id": room,
                "places": [building.name, "Kitchen"],
            }
            for role in ("SwitchOnOff", "InfoOnOff")
        ]
        group = project.get_group_range_tree()[0].id
        read = await _data(
            client, "project_get_element", kind="group_range", element_id=group
        )
        assert "functions" not in read


@_needs_fixture
async def test_a_function_tells_its_linked_group_objects(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        building = project.get_space_tree()[0].id
        light = project.create_function(building, "FT-1", "Light")
        switch = project.create_group_address("1/0/8", "Switch")
        empty = project.create_group_address("1/0/9", "State")
        assert light is not None and switch is not None and empty is not None
        project.add_function_group_address(light, switch, "SwitchOnOff")
        project.add_function_group_address(light, empty)
        # An input without the Transmit flag, whose sending address this becomes.
        com_object = next(
            co
            for co in device.com_objects
            if co.db_id is not None and co.flags.write and not co.flags.transmit
        )
        assert com_object.db_id is not None
        project.link_com_object_to_ga(com_object.db_id, switch)
        read = await _data(
            client, "project_get_element", kind="function", element_id=light
        )
        assert read["group_addresses"] == [
            {
                "group_address_id": switch,
                "group_address": "1/0/8",
                "name": "Switch",
                "role": "SwitchOnOff",
                "objects": [
                    {
                        "node_id": node_id,
                        "individual_address": device.individual_address,
                        "device_name": device.name,
                        "db_id": com_object.db_id,
                        "number": com_object.number,
                        "name": com_object_display_name(com_object),
                        "sends": False,
                        "receives": True,
                        "is_sending": True,
                    }
                ],
            },
            {
                "group_address_id": empty,
                "group_address": "1/0/9",
                "name": "State",
                "role": "",
                "objects": [],
            },
        ]


@_needs_fixture
async def test_com_object_properties_links_and_project_name(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        objects = (await _data(client, "project_list_com_objects", node_id=node_id))[
            "items"
        ]
        co = next(o for o in objects if o["linkable"])
        assert "description" in co
        assert "priority" in co

        updated = await _data(
            client,
            "project_set_com_object_properties",
            node_id=node_id,
            com_object_ref_id=co["ref_id"],
            description="Hall light",
            priority="High",
        )
        assert (updated["description"], updated["priority"]) == ("Hall light", "High")

        async def listed_priority() -> str:
            items = (await _data(client, "project_list_com_objects", node_id=node_id))[
                "items"
            ]
            return next(o["priority"] for o in items if o["ref_id"] == co["ref_id"])

        assert await listed_priority() == "High"
        await _data(
            client,
            "project_set_com_object_properties",
            node_id=node_id,
            com_object_ref_id=co["ref_id"],
            priority="",
        )
        assert await listed_priority() == co["priority"] == "Low"
        cleared = await _data(
            client,
            "project_set_com_object_properties",
            node_id=node_id,
            com_object_ref_id=co["ref_id"],
            description="",
        )
        assert cleared["description"] == ""
        await _error(
            client,
            "project_set_com_object_properties",
            "pass description, priority, datapoint_type or several",
            node_id=node_id,
            com_object_ref_id=co["ref_id"],
        )

        ga_id = (await _data(client, "project_create_group_address", address="1/1/1"))[
            "group_address_id"
        ]
        await _data(
            client,
            "project_link_com_object",
            node_id=node_id,
            com_object_ref_id=co["ref_id"],
            group_address_id=ga_id,
        )
        links = await _data(client, "project_list_links")
        assert links["count"] == 1
        (link,) = links["items"]
        assert (link["node_id"], link["group_address_id"]) == (node_id, ga_id)
        assert set(link["flags"]) == {
            "communication",
            "read",
            "write",
            "transmit",
            "update",
        }
        await _error(client, "project_list_links", "no device", node_id=node_id + 1)

        renamed = await _data(client, "project_set_name", name="  House  ")
        assert renamed["name"] == "House"
        info = await _data(client, "project_info")
        assert info["name"] == "House"
        # The file keeps its own name; the Project panel shows its path.
        assert info["path"] == (await _data(client, "project_status"))["path"]
        assert info["path"].endswith(".xknx")


@_needs_fixture
async def test_repeated_object_overrides_are_not_edits(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    path = tmp_path / "p.xknx"
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(path))
        node = await _device(client)
        objects = await _data(client, "project_list_com_objects", node_id=node)
        ref = next(o["ref_id"] for o in objects["items"] if o["linkable"])
        for priority, dpt in (("", ""), ("High", "DPST-1-1")):
            description = "Note" if dpt else ""
            await _data(
                client,
                "project_set_com_object_properties",
                node_id=node,
                com_object_ref_id=ref,
                priority=priority,
                datapoint_type=dpt,
                description=description,
            )
            await _data(
                client,
                "project_set_com_object_flag",
                node_id=node,
                com_object_ref_id=ref,
                flag="read",
                value=bool(dpt),
            )
            project.close()
            project.open(path)
            revision, cursor = project.revision, project.cursor
            before = project.history()
            assert not project.edited_since_open()
            await _data(
                client,
                "project_set_com_object_properties",
                node_id=node,
                com_object_ref_id=ref,
                priority=priority,
                datapoint_type="1.001" if dpt else "",
                description=description,
            )
            await _data(
                client,
                "project_set_com_object_flag",
                node_id=node,
                com_object_ref_id=ref,
                flag="read",
                value=bool(dpt),
            )
            assert project.history() == before
            assert (project.revision, project.cursor) == (revision, cursor)
            assert not project.edited_since_open()
    project.close()


async def test_project_code_page(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        info = await _data(client, "project_info")
        assert (info["code_page"], info["code_page_name"]) == (None, "System language")

        chosen = await _data(client, "project_set_code_page", code_page="iso-8859-5")
        assert chosen == {"code_page": "iso-8859-5", "name": "Cyrillic (ISO 8859-5)"}
        assert project.project_code_page() == "iso-8859-5"
        assert (await _data(client, "project_info"))["code_page"] == "iso-8859-5"
        await _error(
            client, "project_set_code_page", "unknown code page", code_page="cp1251"
        )

        await _data(client, "project_undo")
        assert project.project_code_page() is None
        await _data(client, "project_set_code_page", code_page="utf-8")
        system = await _data(client, "project_set_code_page")
        assert system == {"code_page": None, "name": "System language"}
        from xknxeditor.app.plugins.project.tests.code_page_support import (
            add_text_device,
        )

        add_text_device(project)
        project.set_programming_guard(lambda _: "busy", lambda _: None)
        await _error(client, "project_set_code_page", "busy", code_page="utf-8")
        assert project.project_code_page() is None


@_needs_fixture
async def test_catalog_product_details_and_export(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        program = product["hardware2program_ref_id"]

        details = await _data(
            client, "catalog_get_product_details", hardware2program_ref_id=program
        )
        assert details["hardware2program_ref_id"] == program
        assert details["mask_version"]
        assert isinstance(details["mediums"], list)

        dest = tmp_path / "export.knxprod"
        await _data(
            client,
            "catalog_export_knxprod",
            hardware2program_ref_id=program,
            dest=str(dest),
        )
        assert dest.read_bytes() == _FIXTURE.read_bytes()

        await _error(
            client,
            "catalog_get_product_details",
            "not in the local catalog",
            hardware2program_ref_id="M-0000_H-x_HP-0000-00-0000",
        )
        await _error(
            client,
            "catalog_export_knxprod",
            "no stored .knxprod archive",
            hardware2program_ref_id="M-0000_H-x_HP-0000-00-0000",
            dest=str(dest),
        )


@_needs_fixture
async def test_catalog_export_leaves_out_the_project(tmp_path: Path) -> None:
    import io
    import zipfile

    from editor_mcp.tests.server_support import _build_ctx

    def knxproj(*, catalog: bool) -> bytes:
        buffer = io.BytesIO()
        with (
            zipfile.ZipFile(_FIXTURE) as src,
            zipfile.ZipFile(buffer, "w") as out,
        ):
            for info in src.infolist():
                if catalog or not info.filename.endswith("/Catalog.xml"):
                    out.writestr(info, src.read(info))
            out.writestr("P-0001/0.xml", b"project")
        return buffer.getvalue()

    ctx = _build_ctx(tmp_path)
    ctx.api.catalog.import_project_archive(knxproj(catalog=True))
    async with Client(build_server(ctx)) as client:
        product = (await _data(client, "catalog_list_products"))["items"][0]
        program = product["hardware2program_ref_id"]
        dest = tmp_path / "export.knxprod"
        await _data(
            client,
            "catalog_export_knxprod",
            hardware2program_ref_id=program,
            dest=str(dest),
        )
        with zipfile.ZipFile(dest) as exported, zipfile.ZipFile(_FIXTURE) as fixture:
            assert set(exported.namelist()) == set(fixture.namelist())

    # Product data from a project without Catalog.xml is no .knxprod: the editor's message.
    (tmp_path / "other").mkdir()
    other = _build_ctx(tmp_path / "other")
    other.api.catalog.import_project_archive(knxproj(catalog=False))
    async with Client(build_server(other)) as client:
        result = await client.call_tool(
            "catalog_export_knxprod",
            {"hardware2program_ref_id": program, "dest": str(tmp_path / "o.knxprod")},
            raise_on_error=False,
        )
        assert result.is_error
        assert result.content[0].text == CatalogS.EXPORT_KNXPROD_NO_CATALOG.format(  # type: ignore[union-attr]
            name="Button interface, 2-gang Komfort"
        )


@_needs_fixture
async def test_a_product_without_application_is_added(tmp_path: Path) -> None:
    from dataclasses import replace

    from editor_mcp.tests.server_support import _build_ctx

    ctx = _build_ctx(tmp_path)
    catalog, project = ctx.api.catalog, ctx.api.project
    products = catalog.get_products
    # As a power supply: the product has no application program.
    catalog.get_products = lambda: [  # type: ignore[method-assign]
        replace(p, application_id=None) for p in products()
    ]
    apps: list[Any] = []
    add_device = project.add_device

    def spy(*args: Any, **kwargs: Any) -> int | None:
        apps.append(kwargs["app"])
        return add_device(*args, **kwargs)

    project.add_device = spy  # type: ignore[method-assign]
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        added = await _data(
            client,
            "project_add_device",
            product_ref_id=product["product_ref_id"],
            name="Supply",
        )
        batch = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "add_device",
                    "params": {"product_ref_id": product["product_ref_id"]},
                }
            ],
        )
        assert apps == [None, None]
        for node_id in (added["node_id"], batch["results"][0]["result"]["node_id"]):
            device = project.find_device_by_node_id(node_id)
            assert device is not None and device.individual_address
        assert added["name"] == "Supply"


@_needs_fixture
async def test_imported_products_resolve_the_project_devices(tmp_path: Path) -> None:
    import base64

    from editor_mcp.tests.server_support import _build_ctx

    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    refreshed: list[bool] = []
    refresh = project.refresh_catalog_resolution

    def spy(**kwargs: Any) -> bool:
        refreshed.append(True)
        return refresh(**kwargs)

    project.refresh_catalog_resolution = spy  # type: ignore[method-assign]
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        await _data(
            client,
            "catalog_import_product_bytes",
            filename=_FIXTURE.name,
            data_base64=base64.b64encode(_FIXTURE.read_bytes()).decode(),
        )
    # As an import in the GUI: devices waiting for these products resolve through them.
    assert refreshed == [True, True]
