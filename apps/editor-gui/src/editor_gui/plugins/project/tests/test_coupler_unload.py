"""What the editor tells about a coupler: the question before it is unloaded, and the load state of
its filter table when it is read."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import configure
from xknxeditor.app.plugins.project.tests._couplers import (
    PRODUCTS,
    _ids,  # pyright: ignore[reportPrivateUsage]
    add,
    master_data,
    segment_of,
    write_products,
)
from xknxeditor.app.programming import unloaded_individual_address
from xknxeditor.app.runtime import RuntimeHooks, build_runtime
from xknxeditor.download.scope import DownloadScope
from xknxeditor.download.unload import unloaded_address
from xknxeditor.prod.master import MasterData

from ._clicks import Clicks
from .project_switch_support import _frames, _popup_open


@pytest.fixture(scope="module")
def master() -> MasterData:
    return master_data()


class House:
    """A line with a coupler and a sensor, in the plugin of the app."""

    def __init__(self, tmp_path: Path, master: MasterData) -> None:
        runtime = build_runtime(
            tmp_path / "c.xknxcatalog", RuntimeHooks(), master=master
        )
        self.api = runtime.api
        self.project = runtime.project
        products = tmp_path / "couplers.knxprod"
        write_products(products)
        self.api.catalog.import_knxprod(products)
        self.project.new(tmp_path / "p.xknx")
        self.plugin: Any = ProjectPlugin(self.api)
        line = segment_of(self.project, 1, 1)
        self.coupler = add(self.project, "line coupler", line, 0)
        self.sensor = add(self.project, "sensor", line, 5)

    def device(self, node_id: int) -> Any:
        device = self.project.find_device_by_node_id(node_id)
        assert device is not None
        return device


@pytest.fixture
def house(
    tmp_path: Path, master: MasterData, monkeypatch: pytest.MonkeyPatch
) -> Iterator[House]:
    monkeypatch.setattr("xknxeditor.app.settings.config_dir", lambda: tmp_path)
    house = House(tmp_path, master)
    yield house
    house.project.close()


@pytest.fixture
def context() -> Iterator[None]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(1200, 900)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(context)


@pytest.fixture
def ask(
    house: House, context: None, monkeypatch: pytest.MonkeyPatch
) -> Callable[[int, DownloadScope], list[str]]:
    texts: list[str] = []
    real = imgui.text_wrapped
    monkeypatch.setattr(
        imgui, "text_wrapped", lambda text: (texts.append(text), real(text))
    )
    clicks = Clicks(monkeypatch, configure)
    panel = house.plugin._configure_panel
    panel._get_icon = panel._get_picture = None
    panel._application_ready = None

    def asked(node_id: int, scope: DownloadScope) -> list[str]:
        panel._download_scope = scope
        house.project.selected_device = house.device(node_id)
        _frames(panel.render, 2)
        clicks.items.add(S.BTN_PROGRAM_DEVICE)
        texts.clear()
        _frames(panel.render, 3)
        assert _popup_open()
        return list(dict.fromkeys(texts))

    return asked


@pytest.mark.parametrize("scope", [DownloadScope.UNLOAD, DownloadScope.UNLOAD_ALL])
def test_the_question_tells_what_unloading_a_coupler_means(
    house: House, ask: Callable[[int, DownloadScope], list[str]], scope: DownloadScope
) -> None:
    texts = ask(house.coupler, scope)
    assert S.PROGRAM_UNLOAD_COUPLER_TEXT in texts
    unloads = next(text for text in texts if text.startswith("This unloads"))
    assert "1.1.0" in unloads
    assert ("15.15.0" in unloads) == (scope is DownloadScope.UNLOAD_ALL)


@pytest.mark.parametrize("scope", [DownloadScope.UNLOAD, DownloadScope.UNLOAD_ALL])
def test_the_question_for_another_device_stays(
    house: House, ask: Callable[[int, DownloadScope], list[str]], scope: DownloadScope
) -> None:
    texts = ask(house.sensor, scope)
    assert S.PROGRAM_UNLOAD_COUPLER_TEXT not in texts
    unloads = next(text for text in texts if text.startswith("This unloads"))
    assert ("15.15.255" in unloads) == (scope is DownloadScope.UNLOAD_ALL)


def test_the_address_told_is_the_one_the_unload_writes(
    house: House, master: MasterData
) -> None:
    told: dict[str, str] = {}
    for name in PRODUCTS:
        application = house.api.catalog.get_application(_ids(name)[2])
        assert application is not None
        device: Any = SimpleNamespace(app=application)
        told[name] = unloaded_individual_address(device, master)
        written = unloaded_address(master.raw, application.program.mask_version)
        assert told[name] == str(written)
        # The unload loads the master data first when the start had none.
        assert unloaded_individual_address(device) == told[name]
    assert told["line coupler"] == told["ip router"] == "15.15.0"
    assert told["segment coupler"] == told["media coupler"] == "15.15.0"
    assert told["powerline coupler"] == "7.15.0"
    assert told["sensor"] == "15.15.255"


def test_only_a_coupler_is_asked_for_its_filter_table(
    house: House, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: dict[int, bool] = {}

    def device_info(device: Any, *, coupler: bool, **_options: Any) -> Future[Any]:
        asked[device.node_id] = coupler
        return Future()

    monkeypatch.setattr(house.api.connection, "device_info", device_info)
    for node_id in (house.coupler, house.sensor):
        item = house.plugin.operations.queue_device_info(node_id, False)
        house.plugin.operations._start_device_info(item, house.device(node_id))
    assert asked == {house.coupler: True, house.sensor: False}
