from __future__ import annotations

import asyncio
import importlib
import io
import zipfile
from pathlib import Path
from types import ModuleType
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import APCI
from xknx.telegram.tpci import TPCI, TAck, TConnect, TDataConnected

from xknxeditor.download.image import DownloadImage
from xknxeditor.prod import Application

from .conftest import FakeDevice
from .group_communication_support import MAPPING

_PRODUCT = (
    Path(__file__).parents[3]
    / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)
_DEVICE = "1.1.5"
_TOOL = "1.1.250"

Exchange = list[tuple[bool, APCI]]


class Recorder:
    """The bus between a tool and ``device``, writing down both directions."""

    def __init__(self, device: FakeDevice) -> None:
        self.device = device
        self.exchange: Exchange = []

    async def send_data(self, payload: APCI, wait_for_ack: bool = True) -> None:
        self.exchange.append((False, payload))
        await self.device.send_data(payload, wait_for_ack)

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        self.exchange.append((False, payload))
        telegram = await self.device.request(payload, expected)
        assert isinstance(telegram.payload, APCI)
        self.exchange.append((True, telegram.payload))
        return telegram


def _frame(from_device: bool, payload: APCI | None, tpci: TPCI) -> str:
    source, target = (_DEVICE, _TOOL) if from_device else (_TOOL, _DEVICE)
    telegram = Telegram(
        IndividualAddress(target),
        payload=payload,
        source_address=IndividualAddress(source),
        tpci=tpci,
    )
    frame = CEMIFrame(
        code=CEMIMessageCode.L_DATA_IND,
        data=CEMILData.init_from_telegram(telegram),
    )
    return frame.to_knx().hex()


def _xml(path: Path, frames: list[str]) -> Path:
    rows = "".join(f'<Telegram RawData="{frame}" />' for frame in frames)
    path.write_text(
        f'<CommunicationLog xmlns="http://knx.org/xml/telegrams/01">{rows}'
        "</CommunicationLog>"
    )
    return path


def _recording(path: Path, exchange: Exchange) -> Path:
    """A group monitor export of ``exchange``, over one connection."""
    frames = [_frame(False, None, TConnect())]
    sequence = {False: 0, True: 0}
    for from_device, payload in exchange:
        number = sequence[from_device]
        frames.append(_frame(from_device, payload, TDataConnected(number)))
        frames.append(_frame(not from_device, None, TAck(number)))
        sequence[from_device] = (number + 1) % 16
    return _xml(path, frames)


async def _editor_download(
    monkeypatch: pytest.MonkeyPatch,
    device: FakeDevice,
    app: Application,
    image: DownloadImage,
    **options: Any,
) -> Exchange:
    """What the editor and ``device`` exchange in a download."""
    dl = importlib.import_module("xknxeditor.download.download")
    bus = Recorder(device)

    class OfflineConnection:
        async def open(self) -> Recorder:
            return bus

        async def close(self) -> None:
            pass

    with monkeypatch.context() as patch:
        patch.setattr(dl, "_connection_manager", lambda *a: OfflineConnection())
        await dl.download(cast(XKNX, object()), _DEVICE, app, image=image, **options)
    return bus.exchange


def _project(tmp_path: Path) -> tuple[Path, Path]:
    """A saved project with one device at 1.1.5, and the catalog with its product."""
    from xknxeditor.catalog import CatalogService
    from xknxeditor.proj import ProjectService

    content = _PRODUCT.read_bytes()
    catalog = tmp_path / "catalog.xknxcatalog"
    service = CatalogService(catalog)
    service.import_knxprod(content)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        (tmp_path / "knx_master.xml").write_bytes(archive.read("knx_master.xml"))
    product = service.list_products()[0]
    path = tmp_path / "project.xknx"
    projects = ProjectService()
    pid = projects.create(path, "P-ABCD")
    area = next(a for a in projects.topology(pid, 0).areas if a.address == 1)
    segment = next(line for line in area.lines if line.address == 1).segments[0].id
    projects.add_device(
        pid,
        segment,
        product.product_ref_id,
        address=5,
        hardware2program_ref_id=product.hardware2program_ref_id,
        application_program_ref_id=product.application_id,
    )
    projects.close(pid)
    return path, catalog


def _system_b_exchange(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, project: Path, catalog: Path
) -> Exchange:
    """The download of the project's device into a simulated one."""
    editor = tool.editor_download(project, catalog, _DEVICE, None)
    device = FakeDevice({**MAPPING, 0: 0}, 0x07B0)
    device.table_references = {index: 0x4000 * index for index in range(1, 6)}
    device.property_element_sizes[2, 23] = 4
    return asyncio.run(
        _editor_download(
            monkeypatch, device, editor.application, editor.image, master=editor.master
        )
    )
