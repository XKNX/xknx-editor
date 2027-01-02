"""Full-download commissioning of a virgin device.

A device that was never programmed still answers on the default address, not on its
configured one, so a point-to-point download to the configured address gets no ACK. A
``FULL`` download with ``commission=True`` first writes the configured address to the
single device in programming mode (only when nothing already answers there), then runs
the load procedure. Partial scopes never commission.
"""

from __future__ import annotations

import importlib
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX

import xknxeditor.download.commissioning as commissioning
from xknxeditor.download.scope import DownloadScope

# The package re-exports the ``download`` function, which shadows the submodule name on
# attribute access, so import the module object explicitly to monkeypatch its internals.
dl = importlib.import_module("xknxeditor.download.download")


async def _run(
    monkeypatch: pytest.MonkeyPatch,
    *,
    present: bool,
    scope: DownloadScope,
    commission: bool,
    secure: bool = False,
    memory_progress: Any = None,
    domain_address: bytes | None = None,
) -> list[str]:
    """Run ``download`` with the network stack faked out, returning the event trace."""
    trace: list[str] = []

    async def fake_descriptor(*_args: Any) -> int | None:
        trace.append("probe")
        return 0x07B0 if present else None

    async def fake_program(
        xknx: XKNX,
        address: Any,
        *,
        serial_number: bytes | None = None,
        domain_address: bytes | None = None,
        security: Any = None,
        ip_system_broadcast: bool = False,
        serial_number_known: bool = False,
        confirm_serial_number: Any = None,
        project_serial_number: bytes | None = None,
        confirm_shared_serial_number: Any = None,
        mask_check: Any = None,
        restart: bool = False,
    ) -> None:
        trace.append(f"assign:{address}")
        if domain_address is not None:
            trace.append(f"domain:{domain_address.hex()}")

    async def fake_after_unload(
        *args: Any, unload_address: bool, **kwargs: Any
    ) -> None:
        trace.append("reset" if unload_address else "unload")

    class FakeRunner:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.property_reads: dict[tuple[int, int, int], bytes] = {}
            self.shortened = False
            self.longest_frame = 0

        restarted = False
        reset_unconfirmed = False
        restart_doubt = None
        reset_sent = False
        state_mutated = False
        tool_key_loaded = False
        tool_key_sent = False

        def prevalidate(self) -> list[object]:
            trace.append("check")
            return []

        async def run(self, progress: Any = None, memory_progress: Any = None) -> None:
            trace.append("run")
            if memory_progress is not None:
                memory_progress(12, 40)

        def captured_property(self, object_type: int, property_id: int) -> None:
            return None

    def fake_resolve(*args: Any, **kwargs: Any) -> list[Any]:
        return []

    async def same_image(*args: Any, **_kwargs: Any) -> Any:
        return args[3]

    async def same_scope(*args: Any) -> Any:
        return dl._ScopeCheck(args[5])  # pyright: ignore[reportPrivateUsage]

    async def fake_serial(*_args: Any) -> tuple[None, None]:
        trace.append("serial")
        return None, None

    monkeypatch.setattr(dl, "_device_descriptor", fake_descriptor)
    monkeypatch.setattr(dl, "_device_serial_number", fake_serial)
    monkeypatch.setattr(commissioning, "program_individual_address", fake_program)
    monkeypatch.setattr(dl, "_after_unload_procedure", fake_after_unload)
    monkeypatch.setattr(dl, "_resolve_controls", fake_resolve)
    monkeypatch.setattr(dl, "_device_association_format", same_image)
    monkeypatch.setattr(dl, "_partial_scope", same_scope)
    monkeypatch.setattr(dl, "_tables_left_out", lambda *_: ())
    monkeypatch.setattr(dl, "LoadProcedureRunner", FakeRunner)

    await dl.download(
        cast("XKNX", object()),
        "1.1.24",
        cast(
            "Any",
            SimpleNamespace(
                manufacturer_id="M-00FA",
                load_procedures=None,
                program=SimpleNamespace(
                    id="M-00FA_A-1000-10-0001",
                    original_manufacturer=None,
                    static=SimpleNamespace(options=None),
                    mask_version="MV-07B0",
                    is_secure_enabled=secure,
                    linkable=False,
                ),
            ),
        ),
        image=cast("Any", object()),
        scope=scope,
        commission=commission,
        commission_domain_address=domain_address,
        memory_progress=memory_progress,
    )
    return trace


async def test_full_download_assigns_address_when_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace = await _run(
        monkeypatch, present=False, scope=DownloadScope.FULL, commission=True
    )
    assert trace == ["probe", "check", "assign:1.1.24", "run"]


async def test_full_download_gives_a_new_rf_device_its_domain_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace = await _run(
        monkeypatch,
        present=False,
        scope=DownloadScope.FULL,
        commission=True,
        domain_address=bytes.fromhex("00fa12345678"),
    )
    assert trace == [
        "probe",
        "check",
        "assign:1.1.24",
        "domain:00fa12345678",
        "run",
    ]


@pytest.mark.usefixtures("no_programming_mode")
async def test_full_download_skips_assign_when_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace = await _run(
        monkeypatch, present=True, scope=DownloadScope.FULL, commission=True
    )
    assert trace == ["probe", "serial", "run"]


async def test_partial_download_never_commissions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace = await _run(
        monkeypatch, present=False, scope=DownloadScope.PARAMETERS, commission=True
    )
    assert trace == ["run"]


async def test_commission_disabled_never_probes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace = await _run(
        monkeypatch, present=False, scope=DownloadScope.FULL, commission=False
    )
    assert trace == ["run"]


async def test_unload_all_resets_address_after_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace = await _run(
        monkeypatch, present=True, scope=DownloadScope.UNLOAD_ALL, commission=False
    )
    assert trace == ["run", "reset"]


async def test_plain_unload_leaves_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace = await _run(
        monkeypatch, present=True, scope=DownloadScope.UNLOAD, commission=False
    )
    assert trace == ["run", "unload"]


async def test_unload_all_of_a_secure_device_is_a_factory_reset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Master Reset takes the address too: nothing is reset afterwards."""
    trace = await _run(
        monkeypatch,
        present=True,
        scope=DownloadScope.UNLOAD_ALL,
        commission=False,
        secure=True,
    )
    assert trace == ["run"]


def test_a_secure_device_is_unloaded_by_a_factory_reset() -> None:
    from xknxeditor.namespaces.intermediate.ld_ctrl_master_reset_t import (
        LdCtrlMasterReset,
    )

    def application(mask: str, secure: bool) -> Any:
        return SimpleNamespace(
            program=SimpleNamespace(mask_version=mask, is_secure_enabled=secure)
        )

    image = cast("Any", SimpleNamespace(procedure_parameters={}))
    secure = application("MV-07B0", True)
    for scope, erase_code in ((DownloadScope.UNLOAD_ALL, 2), (DownloadScope.UNLOAD, 7)):
        (control,) = dl._resolve_procedure(secure, None, image, scope)  # pyright: ignore[reportPrivateUsage]
        assert isinstance(control, LdCtrlMasterReset)
        assert (control.erase_code, control.channel_number) == (erase_code, 0)
    assert dl.unloads_by_master_reset(application("MV-FFFF", False))
    assert not dl.unloads_by_master_reset(application("MV-07B0", False))


async def test_the_memory_progress_reaches_the_procedure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reported: list[tuple[int, int]] = []
    await _run(
        monkeypatch,
        present=True,
        scope=DownloadScope.PARAMETERS,
        commission=False,
        memory_progress=lambda done, total: reported.append((done, total)),
    )
    assert reported == [(12, 40)]
