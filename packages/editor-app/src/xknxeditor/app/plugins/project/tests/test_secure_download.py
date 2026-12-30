"""What a download of a KNX Data Secure device does: commission it securely with its Tool Key,
switch it to plain communication, or program it in the clear."""

from __future__ import annotations

import contextlib
import functools
from types import SimpleNamespace
from typing import Any, cast

import pytest

from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import Application
from xknxeditor.prod.registry import ApplicationFacts
from xknxeditor.proj.core.service import DeviceKeys

_TOOL_KEY = bytes(range(16))
_LOADED = bytes(range(16, 32))


def _service(keys: DeviceKeys | None) -> Any:
    service = cast(Any, SimpleNamespace())
    service._pid = "P"
    service.device_keys = lambda device: keys
    return service


def _device(secure_app: bool = True) -> SimpleNamespace:
    def load() -> Application:
        pytest.fail("Download security checks must not load the application")

    return SimpleNamespace(
        app=Application.unloaded(
            "M-0001_A-0001-01-ABCD",
            "Secure device",
            "23",
            "M-0001",
            load,
            facts=ApplicationFacts(1, 1, "MV-07B0", secure_app),
        )
    )


def _decide(
    keys: DeviceKeys | None, secure_app: bool = True
) -> tuple[bytes | None, bool]:
    service, device = _service(keys), _device(secure_app)
    return (
        ProjectService.download_tool_key(service, device),
        ProjectService.download_disables_security(service, device),
    )


def test_secure_commissioning_activated() -> None:
    assert _decide(DeviceKeys(tool_key=_TOOL_KEY, loaded_tool_key=None)) == (
        _TOOL_KEY,
        False,
    )
    assert _decide(DeviceKeys(tool_key=_TOOL_KEY, loaded_tool_key=_TOOL_KEY)) == (
        _TOOL_KEY,
        False,
    )


def test_deactivated_on_a_device_that_holds_a_tool_key() -> None:
    # Reached with the key it holds once more, to switch it to plain communication.
    assert _decide(DeviceKeys(tool_key=None, loaded_tool_key=_LOADED)) == (None, True)


def test_programmed_in_the_clear() -> None:
    assert _decide(None) == (None, False)
    assert _decide(DeviceKeys(tool_key=None, loaded_tool_key=None, fdsk=_LOADED)) == (
        None,
        False,
    )
    # An application without KNX Data Secure never gets security.
    assert _decide(
        DeviceKeys(tool_key=_TOOL_KEY, loaded_tool_key=_LOADED), secure_app=False
    ) == (None, False)


def test_a_sender_needs_communication_and_a_sending_flag() -> None:
    def flags(**values: bool) -> SimpleNamespace:
        base = {
            "communication": True,
            "transmit": False,
            "read": False,
            "read_on_init": False,
        }
        return SimpleNamespace(**(base | values))

    objects = {
        1: flags(transmit=True),
        2: flags(read=True),
        3: flags(read_on_init=True),
        4: flags(),  # receives only
        5: flags(communication=False, transmit=True),
    }
    service = cast(Any, SimpleNamespace())
    service._objects_by_id = lambda: {
        db_id: (None, SimpleNamespace(flags=value)) for db_id, value in objects.items()
    }
    can_send = {
        db_id: ProjectService._com_object_can_send(service, db_id)  # pyright: ignore[reportPrivateUsage]
        for db_id in (*objects, 99)
    }
    assert can_send == {1: True, 2: True, 3: True, 4: False, 5: False, 99: True}


def _linker(
    mode: str | None, linked: list[int], required: set[int], secure: set[int]
) -> Any:
    """Group objects 1..4, object n on device n; ``secure`` devices are commissioned securely."""
    service = cast(Any, SimpleNamespace())
    service._pid = "P"
    service._objects_by_id = lambda: {
        n: (SimpleNamespace(node_id=n), SimpleNamespace(db_id=n)) for n in range(1, 5)
    }
    service._svc = SimpleNamespace(
        secure_commissioning=lambda pid, node_id: node_id in secure,
    )
    service.ga = SimpleNamespace(
        security_mode=mode, effective_security_mode=mode, links=linked
    )
    service.com_object_requires_security = required.__contains__
    # Outside of a linking step: each link asks anew.
    service._security_answers = None
    for name in (
        "_current_answers",
        "_link_needs_security",
        "_link_device_secure",
        "secure_commissioning_of",
    ):
        setattr(
            service, name, functools.partial(getattr(ProjectService, name), service)
        )
    return service


def _unsecures(
    co: int, mode: str | None, linked: list[int], required: set[int], secure: set[int]
) -> bool:
    service = _linker(mode, linked, required, secure)
    return ProjectService._link_would_unsecure(service, co, service.ga)  # pyright: ignore[reportPrivateUsage]


def test_an_object_that_requires_security_needs_a_secured_group_address() -> None:
    assert not _unsecures(1, None, [2], {1}, {1, 2})
    assert not _unsecures(1, "On", [2], {1}, {1, 2})
    assert _unsecures(1, "Off", [], {1}, {1})
    assert _unsecures(
        1, None, [], {1}, set()
    )  # its device is commissioned in the clear
    assert _unsecures(1, None, [2], {1}, {1})  # another linked device is in the clear


def test_a_device_in_the_clear_stays_off_a_group_address_that_needs_security() -> None:
    assert _unsecures(3, None, [1], {1}, {1})
    assert not _unsecures(3, None, [1], set(), {1})
    assert not _unsecures(3, "Off", [4], set(), set())


def test_the_mode_a_group_forces_decides_on_linking() -> None:
    service = _linker("Auto", [2], {1}, {1, 2})
    service.ga = SimpleNamespace(
        security_mode="On", effective_security_mode="Off", links=[2]
    )
    # Its own mode is On, but a group above forces it off: the object would be in the clear.
    assert ProjectService._link_would_unsecure(service, 1, service.ga)  # pyright: ignore[reportPrivateUsage]


def test_routing_blocking_of_a_security_proxy_coupler() -> None:
    service = cast(Any, SimpleNamespace())
    service.security_proxy_coupler = lambda device: device.proxy
    service.unicast_broadcast_blocking = lambda device: device.mode
    service._security_proxy = lambda device: device.table
    decide = lambda **fields: ProjectService.download_routing_blocking(  # noqa: E731
        service, cast(Any, SimpleNamespace(**{"table": None, **fields}))
    )
    assert decide(proxy=False, mode="On") is None  # any other device: left alone
    assert decide(proxy=True, mode="On") is True
    assert decide(proxy=True, mode="Off") is False
    # Auto: blocked while the coupler translates a group address between its sides.
    assert decide(proxy=True, mode=None) is False
    assert decide(proxy=True, mode=None, table=([], [])) is False
    translated = ([(0x0801, bytes(16), True)], [])
    assert decide(proxy=True, mode=None, table=translated) is True
    assert decide(proxy=True, mode="Off", table=translated) is False


def test_table_limits_include_the_current_links_and_the_proposed_link() -> None:
    service = _linker("Auto", [1], set(), {1, 2})
    service.ga.id = 7
    devices = {
        n: SimpleNamespace(
            node_id=n,
            individual_address=f"1.1.{n}",
            display_name="Button",
            app=SimpleNamespace(
                facts=SimpleNamespace(
                    is_secure_enabled=True,
                    max_security_group_key_table_entries=1,
                    max_security_individual_address_entries=2,
                ),
            ),
        )
        for n in (1, 2)
    }
    service._objects_by_id = lambda: {n: (d, None) for n, d in devices.items()}
    service._io_lock = contextlib.nullcontext()
    service._tables_checked_later = False
    service._device_without_room = functools.partial(
        ProjectService._device_without_room, service
    )

    def sizes(
        pid: str,
        nodes: list[int],
        *,
        with_link: tuple[int, int] | None = None,
        link_sends: bool = False,
    ):
        assert set(nodes) == {1, 2}
        if with_link is None:
            return {1: (1, 1), 2: (1, 1)}
        assert with_link == (2, 7) and not link_sends
        return {1: (1, 2), 2: (2, 1)}

    service._svc.security_table_sizes = sizes
    service._svc.security_table_bounds = lambda pid, nodes: (dict.fromkeys(nodes, 1), 3)
    overflow = ProjectService._security_tables_overflow(service, 2, service.ga)
    assert overflow == "1.1.2 Button"
