"""The roles that real devices tell of the group addresses of a function, as Home Assistant's
entities use them."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, cast

import pytest

from editor_gui.plugins.project.tests._light import STATE, SWITCHING, LightProject
from xknxeditor.app.integrations.home_assistant.service import HomeAssistantService


@pytest.mark.parametrize("state_first", [False, True])
def test_an_actuator_makes_the_light_certain(tmp_path: Path, state_first: bool) -> None:
    made = LightProject(tmp_path)
    project = made.project
    switched, told = made.gas
    function = project.create_function(made.kitchen, "FT-1", "Lamp")
    assert function is not None
    for ga in (told, switched) if state_first else (switched, told):
        project.set_group_address_dpt(ga, "DPST-1-1")
        project.add_function_group_address(function, ga, "")
    service = HomeAssistantService(project, lambda: None, persist=False)

    (row,) = service.entity_rows()
    assert row.is_unclear
    assert project.told_function_roles() == {}

    made.link(made.command, switched)
    made.link(made.state, told)
    assert project.told_function_roles() == {
        function: {switched: {SWITCHING}, told: {STATE}}
    }
    (row,) = service.entity_rows()
    assert not row.is_unclear
    assert row.candidate.knx["ga_switch"] == {
        "write": "1/0/1",
        "state": "1/0/2",
        "passive": [],
    }
    # While another thread holds the project, nothing is told instead of waiting.
    held, done = threading.Event(), threading.Event()

    def hold() -> None:
        with cast("Any", project)._io_lock:
            held.set()
            done.wait(10)

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert held.wait(10)
        assert project.told_function_roles() == {}
    finally:
        done.set()
        thread.join()
    project.close()
    assert project.told_function_roles() == {}
