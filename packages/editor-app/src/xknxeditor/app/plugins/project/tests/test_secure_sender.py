"""The device that sends a secured group telegram for the editor's connection, and whether an
internal bus interface is secured."""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from xknxeditor.app.device import ComObjectFlags
from xknxeditor.app.languages import product_text_languages
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.security_rules import (
    _ProductSecurity,  # pyright: ignore[reportPrivateUsage]
    _secure_sender_score,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.prod.application import ApplicationSource
from xknxeditor.proj.core import application_digest as digests
from xknxeditor.proj.core.service import SecureSenderCandidate

_CT = ComObjectFlags(communication=True, transmit=True)
_CI = ComObjectFlags(communication=True, read_on_init=True)
_C = ComObjectFlags(communication=True)


@pytest.mark.parametrize(
    ("flags", "write", "scores"),
    [
        (_CT, True, (10, 5, 4)),
        (_C, True, (3, 2, 1)),
        (_CI, False, (10, 6, 4)),
        (_CT, False, (6, 5, 4)),
        (_C, False, (3, 2, 1)),
    ],
)
def test_the_scores(
    flags: ComObjectFlags, write: bool, scores: tuple[int, int, int]
) -> None:
    def score(transmit_only: bool, slow: bool) -> int:
        return _secure_sender_score(
            flags, write=write, transmit_only=transmit_only, slow=slow
        )

    # A device that only transmits counts before one that receives slowly.
    assert (score(False, False), score(False, True), score(True, True)) == scores


class _Project(ProjectService):
    """A project service with devices but no project file."""

    def __init__(self, candidates: list[SecureSenderCandidate], devices: list[Any]):
        self._pid = "p"
        self._io_lock = threading.RLock()
        self._svc = cast(
            Any, SimpleNamespace(secure_sender_candidates=lambda pid, ga: candidates)
        )
        self._stub_devices = devices

    @property
    def devices(self) -> list[Any]:  # type: ignore[override]
        return self._stub_devices

    def find_device_by_node_id(self, node_id: int) -> Any:
        return next(d for d in self._stub_devices if d.node_id == node_id)

    def _rf_capabilities(self, node_id: int) -> tuple[str | None, str | None]:
        return ("Ready", None) if node_id == 3 else (None, None)


def _candidate(device: int, com_object: int, **kwargs: Any) -> SecureSenderCandidate:
    values: dict[str, Any] = {
        "individual_address_loaded": True,
        "application_program_loaded": True,
        "rf": False,
    }
    return SecureSenderCandidate(
        device_id=device,
        com_object_id=com_object,
        address=0x1100 + device,
        **(values | kwargs),
    )


def _device(node_id: int, com_object: int, flags: ComObjectFlags) -> Any:
    return SimpleNamespace(
        node_id=node_id,
        com_objects=[SimpleNamespace(db_id=com_object, flags=flags)],
    )


def test_the_device_that_suits_best() -> None:
    devices = [
        _device(1, 11, _C),
        _device(2, 12, _CT),
        _device(3, 13, _CT),
        _device(4, 14, _CI),
        _device(5, 15, _CT),
    ]
    candidates = [
        _candidate(1, 11),
        _candidate(2, 12),
        _candidate(3, 13, rf=True),
        _candidate(4, 14),
        # Downloaded neither address nor application: never chosen.
        _candidate(5, 15, individual_address_loaded=False),
    ]
    project = _Project(candidates, devices)
    # A write from the one that transmits, a read from the one that reads on init.
    assert project.secure_group_sender(0x0801, write=True) is devices[1]
    assert project.secure_group_sender(0x0801, write=False) is devices[3]
    # Of equals the first, a device on RF that only transmits after the others.
    assert (
        _Project(candidates[2:3] + candidates[1:2], devices).secure_group_sender(
            0x0801, write=True
        )
        is devices[1]
    )
    assert (
        _Project([candidates[4]], devices).secure_group_sender(0x0801, write=True)
        is None
    )
    assert _Project([], devices).secure_group_sender(0x0801, write=True) is None


def _app(access: str, secure: bool) -> Any:
    interface = SimpleNamespace(
        id="M-1_A-1_BI-1", access_type=SimpleNamespace(value=access), address_index=0
    )
    return SimpleNamespace(
        source=None,
        facts=SimpleNamespace(is_secure_enabled=secure),
        program=_program([interface]),
    )


def _program(interfaces: list[Any]) -> Any:
    """An application program with only bus interfaces (what the program's digest reads)."""
    return SimpleNamespace(
        id="M-1_A-1",
        static=SimpleNamespace(
            com_object_table=None,
            com_object_refs=None,
            allocators=None,
            bus_interfaces=SimpleNamespace(bus_interface=interfaces),
        ),
        dynamic=None,
        module_defs=None,
    )


@pytest.mark.parametrize(
    ("app", "stored", "secure"),
    [
        (_app("Internal", True), False, True),
        (_app("Internal", False), True, False),
        (_app("Tunneling", False), True, True),
        (None, False, False),
    ],
)
def test_an_internal_bus_interface_follows_the_application(
    app: Any, stored: bool, secure: bool
) -> None:
    service = SimpleNamespace(_resolve_app=lambda program, application: app)
    context = _ProductSecurity(cast(Any, service))
    device = cast(
        Any,
        SimpleNamespace(hardware2program_ref_id="H", application_program_ref_id="A"),
    )
    assert context.interface_secure(device, "M-1_A-1_BI-1", stored) is secure


def test_the_same_product_is_the_same_hardware_and_application() -> None:
    """What is asked once per product (couplers, bus interfaces) depends on both."""
    context = _ProductSecurity(cast(Any, SimpleNamespace()))

    def product(hardware: str | None, application: str | None) -> object:
        device = SimpleNamespace(
            hardware2program_ref_id=hardware, application_program_ref_id=application
        )
        return context.product(cast(Any, device))

    assert product("H", "A") == product("H", "A")
    assert len({product("H", "A"), product("H", "B"), product("I", "A")}) == 3


class _Unloadable:
    """An application whose program must not be loaded (its digest is cached)."""

    def __init__(self, source: ApplicationSource) -> None:
        self.id = "M-1_A-1"
        self.version = "1"
        self.source = source

    @property
    def program(self) -> Any:
        pytest.fail("the program was loaded")


def test_the_bus_interfaces_come_from_the_cached_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Opening a project reads the bus interfaces of its IP interfaces for the security
    # domains: after the first read, without loading their programs again.
    monkeypatch.setattr(digests, "_cache", {})
    source = ApplicationSource("a" * 64, product_text_languages(), tmp_path)
    loaded = _app("Tunneling", False)
    loaded.id, loaded.version, loaded.source = "M-1_A-1", "1", source
    device = cast(
        Any,
        SimpleNamespace(hardware2program_ref_id="H", application_program_ref_id="A"),
    )
    apps = iter([loaded, _Unloadable(source), _Unloadable(source)])
    service = SimpleNamespace(_resolve_app=lambda program, application: next(apps))
    context = _ProductSecurity(cast(Any, service))

    assert context.interface_index(device, "M-1_A-1_BI-1") == 0
    assert context.interface_secure(device, "M-1_A-1_BI-1", False) is False
    digests._cache.clear()  # pyright: ignore[reportPrivateUsage]
    assert context.interface_index(device, "M-1_A-1_BI-1") == 0


def test_the_flags_of_the_application_decide_unless_the_project_sets_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = "M-1_A-1"
    communication, transmit = (
        1 << digests.FLAG_NAMES.index(name) for name in ("communication", "transmit")
    )
    digest = digests.SecurityDigest(
        app,
        {
            f"{app}_O-1_R-1": communication | transmit,
            f"{app}_O-2_R-2": communication,
            f"{app}_MD-1_O-1_R-1": communication | transmit,
        },
    )
    asked: list[object] = []

    def read(application: object) -> digests.SecurityDigest:
        asked.append(application)
        return digest

    monkeypatch.setattr(digests, "security_digest", read)
    apps: list[Any] = [object()]
    service = SimpleNamespace(_resolve_app=lambda program, application: apps[0])
    context = _ProductSecurity(cast(Any, service))

    def can_send(ref_id: str, **stored: bool) -> bool:
        flags = ("communication", "transmit", "read", "read_on_init")
        row = SimpleNamespace(
            device=SimpleNamespace(
                hardware2program_ref_id="H", application_program_ref_id="A"
            ),
            ref_id=f"{app}_{ref_id}",
            **{f"{name}_flag": stored.get(name) for name in flags},
        )
        return context.can_send(cast(Any, row))

    assert can_send("O-1_R-1")
    assert not can_send("O-1_R-1", transmit=False)
    assert not can_send("O-1_R-1", communication=False)
    assert not can_send("O-2_R-2")
    assert can_send("O-2_R-2", read=True)
    assert can_send("O-2_R-2", read_on_init=True)
    # An object of a module, with the module instance in its id.
    assert can_send("MD-1_M-1_MI-1_O-1_R-1")
    # One the application does not have counts as one that can.
    assert can_send("O-7_R-7")
    assert asked == apps
    # The application of a product imported again is another one.
    digest = digests.SecurityDigest(app, {f"{app}_O-1_R-1": 0})
    apps[0] = object()
    assert not can_send("O-1_R-1")
    assert len(asked) == 2
