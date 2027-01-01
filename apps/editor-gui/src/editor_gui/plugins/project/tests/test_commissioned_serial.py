"""A full download that gave the device its address in programming mode records the serial
number read from that device, also over another one stored for it."""

from __future__ import annotations

from concurrent.futures import Future
from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.plugins.project.plugin import ProjectPlugin
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import DownloadTarget
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.scope import DownloadScope


def _recorded(
    result: object, *, cancelled: bool = False
) -> list[tuple[int, str, object]]:
    device = SimpleNamespace(
        app=None, node_id=7, individual_address="1.0.58", name="IP-Interface"
    )
    done: Future[Any] = Future()
    if cancelled:
        done.cancel()
    else:
        done.set_result(result)
    plugin: Any = OperationsService.__new__(OperationsService)
    plugin._api = SimpleNamespace(
        connection=SimpleNamespace(
            keyring=None, program_device=lambda *args, **kwargs: done
        ),
        log=SimpleNamespace(debug=lambda *args, **kwargs: None),
        project=SimpleNamespace(
            download_generation=1,
            require_unchanged=lambda: None,
            get_device_info=lambda n: None,
            find_device_by_node_id=lambda node_id: device,
            download_tool_key=lambda d: None,
            download_ip_secure=lambda d, parts, keyring: None,
            download_ip_config=lambda d, parts: None,
            download_disables_security=lambda d: False,
            download_routing_blocking=lambda d: None,
            note_running_download=lambda *args, **kwargs: None,
            drop_running_download=lambda node_id: None,
        ),
    )
    plugin._group_communication_for = lambda d: None
    recorded: list[tuple[int, str, object]] = []
    plugin._record_commissioning = lambda node_id, scope, serial, *args, **kwargs: (
        recorded.append((node_id, scope, serial))
    )
    item = SimpleNamespace(
        script=None,
        read_serial=None,
        shared_serial_number=False,
        download_target=DownloadTarget(1, 7, "1.0.58", None),
        action=None,
        device_info=None,
        scope=DownloadScope.FULL,
        test=False,
        node_id=7,
        medium_config=False,
        without_plugin=False,
        current_address=None,
        serial_number=b"123456",  # Explicit bus target, independent of the stored serial.
        address="1.0.58",
        name="IP-Interface",
        origin=None,
    )
    assert plugin._start_queued(item) is done
    item.finish_download(done)
    return recorded


def test_the_serial_number_read_in_programming_mode_is_recorded() -> None:
    serial = bytes.fromhex("00FAD6B25D85")
    assert _recorded(DownloadResult(serial_number=serial)) == [(7, "full", serial)]


def test_cancelled_download_skips_the_commissioning_record() -> None:
    assert _recorded(None, cancelled=True) == []


def test_no_serial_number_without_one_read() -> None:
    assert _recorded(DownloadResult()) == [(7, "full", None)]
    # an address download returns the serial number itself
    serial = bytes.fromhex("00FAD6B25D85")
    assert _recorded(serial) == [(7, "full", serial)]


@pytest.mark.parametrize("at_address", [False, True])
def test_a_taken_over_serial_number_queues_the_download_again(at_address: bool) -> None:
    from xknxeditor.download.errors import SerialNumberTakenOver

    serial = bytes.fromhex("00FAD6B25D85")
    plugin: Any = OperationsService.__new__(OperationsService)
    again: list[tuple[object, bytes, dict[str, object]]] = []
    done: Future[Any] = Future()
    done.set_exception(
        SerialNumberTakenOver(serial, has_address=at_address, key=b"key")
    )
    device = SimpleNamespace(
        app=None, node_id=7, individual_address="1.0.58", name="IP-Interface"
    )
    plugin._api = SimpleNamespace(
        main_thread=None,
        connection=SimpleNamespace(
            keyring=None, program_device=lambda *args, **kwargs: done
        ),
        log=SimpleNamespace(debug=lambda *args, **kwargs: None),
        project=SimpleNamespace(
            download_generation=1,
            require_unchanged=lambda: None,
            get_device_info=lambda n: None,
            find_device_by_node_id=lambda node_id: device,
            download_tool_key=lambda d: None,
            download_ip_secure=lambda d, parts, keyring: None,
            download_ip_config=lambda d, parts: None,
            download_disables_security=lambda d: False,
            download_routing_blocking=lambda d: None,
            note_running_download=lambda *args, **kwargs: None,
            drop_running_download=lambda node_id: None,
        ),
    )
    plugin._group_communication_for = lambda d: None

    def program_again(item: object, taken: bytes, **how: object) -> str:
        again.append((item, taken, how))
        return "what happened"

    plugin._program_again_with = program_again
    item = SimpleNamespace(
        script=None,
        read_serial=None,
        shared_serial_number=False,
        download_target=DownloadTarget(1, 7, "1.0.58", None),
        generation=1,
        action=None,
        canceled_by_user=False,
        device_info=None,
        scope=DownloadScope.FULL,
        scope_after_takeover=DownloadScope.FULL,
        test=False,
        node_id=7,
        medium_config=False,
        without_plugin=False,
        current_address=None,
        serial_number=None,
        address="1.0.58",
        name="IP-Interface",
        origin=None,
        message=None,
    )
    assert plugin._start_queued(item) is done
    item.finish_download(done)
    how = {"has_address": at_address, "key": b"key"}
    assert again == [(item, serial, how)]
    assert item.message == "what happened"


def test_the_serial_number_of_an_ip_secure_device_downloaded_securely_is_known() -> (
    None
):
    from xknxeditor.app.plugins.project.service import ProjectService

    def known(
        secure: bool, ip: bool, loaded: bytes | None, has_app: bool = True
    ) -> bool:
        stub = SimpleNamespace(
            device_ip_domain_address=lambda d: (bytes(4) if ip else None, False),
            device_keys=lambda d: SimpleNamespace(loaded_tool_key=loaded),
        )
        device = SimpleNamespace(
            app=SimpleNamespace(facts=SimpleNamespace(is_secure_enabled=secure))
            if has_app
            else None
        )
        return ProjectService.serial_number_known(stub, device)  # type: ignore[arg-type]

    key = bytes(16)
    assert known(secure=True, ip=True, loaded=key)
    # not before its first secure download, nor for any other device
    assert not known(secure=True, ip=True, loaded=None)
    assert not known(secure=False, ip=True, loaded=key)
    assert not known(secure=True, ip=False, loaded=key)
    assert not known(secure=True, ip=True, loaded=key, has_app=False)


def test_delayed_download_result_only_updates_the_original_project() -> None:
    device = SimpleNamespace(app=None, node_id=7, individual_address="1.0.58")
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from xknxeditor.app.concurrency import MainThreadExecutor
    from xknxeditor.app.plugins.project.messages import S
    from xknxeditor.app.plugins.project.program_queue import (
        OperationState,
        ProgramQueue,
        QueueItem,
    )

    writes: list[str] = []
    plugin: Any = OperationsService.__new__(OperationsService)
    project = SimpleNamespace(
        download_generation=1,
        require_unchanged=lambda: None,
        get_device_info=lambda n: None,
        find_device_by_node_id=lambda n: device,
        record_download=lambda *a, **k: writes.append("download"),
        record_secure_download=lambda *a: writes.append("secure"),
        record_ip_secure_download=lambda *a: writes.append("ip_secure"),
        serial_to_find_ip=lambda n: None,
    )
    plugin._api = SimpleNamespace(project=project)
    target = DownloadTarget.capture(project, device)  # pyright: ignore[reportArgumentType]
    main = MainThreadExecutor()
    lock = threading.RLock()
    bus: Future[Any] = Future()

    def start(item: QueueItem) -> Future[Any]:
        item.finish_download = lambda done: plugin._record_commissioning(
            7,
            "full",
            b"123456",
            target=target,
            result=done.result(),
            ip_secure=object(),
        )
        return bus

    queue = ProgramQueue(
        start=start, is_busy=lambda: False, submit=main.submit, io_lock=lock
    )
    with ThreadPoolExecutor(1) as worker:
        for switched in (False, True):
            bus = Future()
            item = QueueItem(7, "1.0.58", "IP", DownloadScope.FULL, ended=Future())
            queue.enqueue(item)
            worker.submit(lock.acquire).result()
            try:
                bus.set_result(SimpleNamespace(secured=True))
                main.drain()
                queue.tick()
                assert item.ended is not None and not item.ended.done()
                assert not writes
                if switched:
                    project.download_generation += 1
            finally:
                worker.submit(lock.release).result()
            queue.tick()
            assert item.ended.result(timeout=0) is item
            if switched:
                assert not writes
                assert item.state is OperationState.FAILED
                assert item.message == S.DOWNLOAD_NOT_RECORDED
            else:
                assert writes == ["download", "secure", "ip_secure"]
                assert item.state is OperationState.FINISHED
                writes.clear()


def test_certificate_retry_accepts_only_the_serial_added_by_the_dialog() -> None:
    from xknxeditor.app.plugins.project.program_queue import QueueItem
    from xknxeditor.proj.core.fdsk import Fdsk

    device = SimpleNamespace(
        app=None, node_id=7, individual_address="1.0.58", display_name="IP"
    )
    info = SimpleNamespace(serial_number="")
    certificates: list[str] = []
    queued: list[QueueItem] = []
    callbacks: list[Any] = []
    plugin: Any = ProjectPlugin.__new__(ProjectPlugin)
    project = SimpleNamespace(
        download_generation=1,
        require_unchanged=lambda: None,
        get_device_info=lambda n: info,
        find_device_by_node_id=lambda n: device,
        device_certificate_state=lambda d: (None, False),
        add_device_certificate=certificates.append,
        programming_conflict=lambda _: None,
        set_device_commissioning=lambda n, serial_number, **_: setattr(
            info, "serial_number", serial_number
        ),
        devices=[device],
        unloaded_devices=[],
        one_undo_step=lambda *args, **kwargs: nullcontext(),
    )
    plugin._api = SimpleNamespace(project=project, main_thread=None)
    plugin.operations = OperationsService.__new__(OperationsService)
    plugin.operations._api = plugin._api
    plugin.operations.program_queue = SimpleNamespace(enqueue=queued.append)
    plugin._certificate_dialog = SimpleNamespace(
        open=lambda label, then, *a, **k: callbacks.append(then)
    )
    code = Fdsk(b"123456", bytes(16)).label
    item = QueueItem(
        7,
        "1.0.58",
        "IP",
        DownloadScope.FULL,
        download_target=DownloadTarget(1, 7, "1.0.58", None),
    )
    plugin._ask_certificate(device, item)
    project.download_generation += 1
    assert plugin._add_certificate(code)
    assert not certificates and not info.serial_number
    item.download_target = DownloadTarget(2, 7, "1.0.58", None)
    plugin._ask_certificate(device, item)
    assert plugin._add_certificate(code) is None
    callbacks[-1]()
    assert certificates == [code]
    assert queued[0].download_target == DownloadTarget(2, 7, "1.0.58", None)
    assert queued[0].serial_number is None
