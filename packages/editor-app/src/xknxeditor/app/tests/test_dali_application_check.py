"""Which DALI gateways are asked for their application before an operation reaches them."""

from __future__ import annotations

from typing import Any

import pytest
from xknx.exceptions import ManagementConnectionTimeout

from xknxeditor.app import programming_dali
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.tests.management_session_support import _patch_session
from xknxeditor.dali import MdtDaliCommissioner
from xknxeditor.dali.connection import DaliCommissioningError

_PRO64 = "M-0083_A-0153-21-8829-O00EF"
_SCHNEIDER = "M-0064_A-7313-40-94C6-O00EF"
_SCHNEIDER_1CH = "M-0064_A-7312-40-C823-O00EF"
_SCHNEIDER_1CH_11 = "M-0064_A-7312-11-E511-O00EF"
_THEBEN_P64 = "M-0048_A-DA11-21-9400-O00EF"
_IPAS = "M-00EF_A-DA11-22-A545"
_THEBEN_S64 = "M-0048_A-DA22-21-9D41-O00EF"
_THEBEN_S128 = "M-0048_A-DA23-21-174E-O00EF"
# The siblings of other brands: the application of each, and what it is told as.
_SIBLINGS = [
    ("M-00EF_A-DA22-11-9CCD", "00EFDA2211"),  # IPAS, one line
    ("M-00EF_A-DA23-11-6593", "00EFDA2311"),  # IPAS, two lines
    ("M-00B6_A-DA22-11-489B-O00EF", "00B6DA2211"),  # Ekinex, one line
    ("M-00B6_A-DA23-11-18C6-O00EF", "00B6DA2311"),  # Ekinex, two lines
    ("M-019C_A-C030-11-DF04-O00EF", "019CC03011"),  # Johnson Controls, two lines, v1.1
    ("M-019C_A-C02F-40-462D-O00EF", "019CC02F40"),  # Johnson Controls, one line
    ("M-019C_A-C030-40-B402-O00EF", "019CC03040"),  # Johnson Controls, two lines
    ("M-006C_A-C02F-40-06FB-O00EF", "006CC02F40"),  # Eelectron, one line
]
# Siblings of the Theben P64 V2, on object 7.
_P64_SIBLINGS = [
    ("M-0064_A-7311-21-35AD-O00EF", "0064731121"),  # Schneider
    ("M-006C_A-C031-21-DA28-O00EF", "006CC03121"),  # Eelectron
    ("M-019C_A-C031-21-9348-O00EF", "019CC03121"),  # Johnson Controls
    ("M-0077_A-DA11-21-A287-O00EF", "0077DA1121"),  # Intesis
]


class _Gateway:
    """The bus side: the application it runs, and what is read from and written to it."""

    def __init__(self, application: bytes) -> None:
        self.application = application
        self.identified = 0
        self.lost = False  # the connection ends while the application is read
        self.written: list[tuple[int, int, bytes]] = []

    async def locate_object(self, object_type: int) -> int:
        assert object_type == 3  # the application program
        return 4

    async def read_property(
        self, object_index: int, property_id: int, **_: Any
    ) -> bytes:
        if (object_index, property_id) == (4, 13):
            self.identified += 1
            if self.lost:
                raise ManagementConnectionTimeout("no answer")
            return self.application
        return bytes(3)  # a command that is done

    async def write_property(
        self, object_index: int, property_id: int, data: bytes, **_: Any
    ) -> bytes:
        self.written.append((object_index, property_id, data))
        return data


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch) -> Any:
    async def run(
        app_id: str, application: str, op: Any, *, lost: bool = False
    ) -> _Gateway:
        gateway = _Gateway(bytes.fromhex(application))
        gateway.lost = lost
        programmers = _patch_session(monkeypatch, programming_dali, 254)
        made = programming_dali.DeviceProgrammer

        def programmer(*args: Any, **kwargs: Any) -> Any:
            value: Any = made(*args, **kwargs)
            value.locate_object = gateway.locate_object
            value.read_property = gateway.read_property
            value.write_property = gateway.write_property
            return value

        monkeypatch.setattr(programming_dali, "DeviceProgrammer", programmer)
        try:
            await programming_dali.run_dali_operation(
                object(),  # type: ignore[arg-type]
                "1.1.5",
                None,
                0,
                op,
                app_id=app_id,
            )
        finally:
            assert len(programmers) == 1
            run.gateway = gateway  # type: ignore[attr-defined]
        return gateway

    return run


async def _all_on(commissioner: MdtDaliCommissioner) -> None:
    await commissioner.broadcast(True)


@pytest.mark.parametrize(
    ("app_id", "application", "object_index"),
    [
        (_PRO64, "0083015321", 7),
        (_THEBEN_P64, "0048DA1121", 7),
        (_IPAS, "00EFDA1122", 7),
        (_SCHNEIDER, "0064731340", 6),
    ],
)
async def test_a_checked_gateway_is_written_on_its_own_object(
    run: Any, app_id: str, application: str, object_index: int
) -> None:
    gateway = await run(app_id, application, _all_on)
    assert gateway.identified
    assert [(index, prop) for index, prop, _ in gateway.written] == [
        (object_index, 218)
    ]


@pytest.mark.parametrize(
    ("app_id", "application"),
    [
        (_PRO64, "0083015310"),  # version 1 of the same application
        (_PRO64, "0083015440"),  # another gateway at this address
        (_PRO64, "0048DA1121"),
        (_PRO64, ""),  # nothing loaded
        (_THEBEN_P64, "0048DA1110"),  # version 1, with another layout
        (_THEBEN_P64, "00EFDA1121"),  # its IPAS sibling
        (_THEBEN_P64, ""),
        (_IPAS, "00EFDA1110"),
        (_SCHNEIDER, "0064731311"),  # an older version, for an older firmware
        (_SCHNEIDER, "0083015440"),  # its MDT sibling
        (_SCHNEIDER, ""),
        (_THEBEN_S64, "0048DA2010"),  # version 1 hardware
        (_THEBEN_S64, "0048DA2321"),  # the two-channel sibling
        (_THEBEN_S64, ""),
        (_THEBEN_S128, "0048DA2110"),  # version 1 hardware
        (_THEBEN_S128, "0048DA2310"),  # replaced version 1.0
        (_THEBEN_S128, ""),
        (_SCHNEIDER_1CH, "0064731211"),  # older firmware version
        (_SCHNEIDER_1CH, "0064730810"),  # older non-modular generation
        (_SCHNEIDER_1CH, ""),
        (_SCHNEIDER_1CH_11, "0064731240"),
        (_SCHNEIDER_1CH_11, "0064731210"),
        (_SCHNEIDER_1CH_11, ""),
        *(
            (app_id, other)
            for siblings in (_SIBLINGS, _P64_SIBLINGS)
            for app_id, own in siblings
            for other in ("", *(p for _, p in siblings if p != own))
        ),
        ("M-0064_A-7311-21-35AD-O00EF", "0064731120"),  # an older version
        ("M-006C_A-C031-21-DA28-O00EF", "006CC03122"),
        ("M-0077_A-DA11-21-A287-O00EF", "0048DA1121"),  # its Theben sibling
        ("M-00EF_A-DA22-11-9CCD", "00EFDA2210"),  # version 1.0
        ("M-00B6_A-DA23-11-18C6-O00EF", "00B6DA2310"),
        ("M-019C_A-C02F-40-462D-O00EF", "019CC02F11"),
        ("M-006C_A-C02F-40-06FB-O00EF", "006CC03040"),  # the one with two lines
        ("M-019C_A-C030-40-B402-O00EF", "0083015440"),  # its MDT sibling
    ],
)
async def test_another_application_in_a_checked_gateway_is_refused(
    run: Any, app_id: str, application: str
) -> None:
    started: list[Any] = []

    async def op(commissioner: MdtDaliCommissioner) -> None:
        started.append(commissioner)

    with pytest.raises(DaliCommissioningError) as refused:
        await run(app_id, application, op)
    assert str(refused.value) == S.OTHER_APPLICATION_LOADED
    assert not started and not run.gateway.written


@pytest.mark.parametrize(
    ("app_id", "application", "object_index"),
    [
        (_THEBEN_S64, "0048DA2221", 6),
        (_THEBEN_S128, "0048DA2321", 6),
        (_SCHNEIDER_1CH, "0064731240", 6),
        (_SCHNEIDER_1CH_11, "0064731211", 6),
        *((*sibling, 6) for sibling in _SIBLINGS),
        *((*sibling, 7) for sibling in _P64_SIBLINGS),
    ],
)
async def test_read_only_checked_gateways_read_on_their_object_and_refuse_writes(
    run: Any, app_id: str, application: str, object_index: int
) -> None:
    seen: list[int] = []

    async def read_op(commissioner: MdtDaliCommissioner) -> None:
        seen.append(commissioner.connection.object_index)
        await commissioner.connection.read_firmware()

    gateway = await run(app_id, application, read_op)
    assert gateway.identified and seen == [object_index] and not gateway.written
    with pytest.raises(DaliCommissioningError, match="only read"):
        await run(app_id, application, _all_on)
    assert not run.gateway.written


async def test_a_lost_connection_is_not_told_as_another_application(run: Any) -> None:
    with pytest.raises(ManagementConnectionTimeout):
        await run(_PRO64, "0083015321", _all_on, lost=True)
    assert not run.gateway.written


@pytest.mark.parametrize(
    ("app_id", "object_index"),
    [
        ("M-0083_A-0154-40-0F69-O00EF", 6),
        ("M-0083_A-0155-11-FA68-O00EF", 6),
    ],
)
async def test_the_other_gateways_work_as_before(
    run: Any, app_id: str, object_index: int
) -> None:
    gateway = await run(app_id, "", _all_on)
    assert not gateway.identified
    assert [(index, prop) for index, prop, _ in gateway.written] == [
        (object_index, 218)
    ]


_GIRA = "M-0008_A-C030-22-8D1A-O000A"


@pytest.fixture
def run_gira(monkeypatch: pytest.MonkeyPatch) -> Any:
    async def run(app_id: str | None, application: str, *, lost: bool = False) -> Any:
        gateway = _Gateway(bytes.fromhex(application))
        gateway.lost = lost
        run.gateway = gateway  # type: ignore[attr-defined]
        _patch_session(monkeypatch, programming_dali, 254)
        made = programming_dali.DeviceProgrammer

        def programmer(*args: Any, **kwargs: Any) -> Any:
            value: Any = made(*args, **kwargs)
            value.locate_object = gateway.locate_object
            value.read_property = gateway.read_property
            value.write_property = gateway.write_property
            return value

        monkeypatch.setattr(programming_dali, "DeviceProgrammer", programmer)

        async def reset(programmer: Any) -> None:
            await programmer.write_property(11, 209, bytes(4))

        await programming_dali.run_gira_dali_operation(
            object(),  # type: ignore[arg-type]
            "1.1.5",
            None,
            reset,
            app_id=app_id,
        )
        return gateway

    return run


@pytest.mark.parametrize(
    ("app_id", "application"),
    [
        (_GIRA, "0008C03022"),
        ("M-0004_A-C030-22-EE1A-O000A", "0004C03022"),  # Jung
        ("M-0009_A-E80A-22-7594-O000A", "0009E80A22"),  # Hager
        ("M-008E_A-C030-22-0932-O000A", "008EC03022"),  # Steinel
        ("M-001E_A-C030-22-BDB1-O000A", "001EC03022"),  # Feller v2.2
        ("M-001E_A-C031-21-7C13-O000A", "001EC03121"),  # Feller v2.1
        ("M-00C9_A-10CB-11-3754-O000A", "00C910CB11"),  # Elsner L2 v1.1
        ("M-00C9_A-10CA-10-E73A-O000A", "00C910CA10"),  # Elsner L1 v1.0
        ("M-0009_A-E809-21-C2A6-O000A", "0009E80921"),  # Hager v2.1
        ("M-000A_A-C030-2A-3E2B", "000AC0302A"),  # Insta
        ("M-021B_A-C031-2A-3F10-O000A", "021BC0312A"),  # Stiliger
        ("M-00A0_A-C030-22-EB00-O000A", "00A0C03022"),  # Blumotix
        ("M-0346_A-C031-22-F207-O000A", "0346C03122"),  # Casambi
    ],
)
async def test_a_gira_gateway_with_the_projected_application_is_written(
    run_gira: Any, app_id: str, application: str
) -> None:
    gateway = await run_gira(app_id, application)
    assert gateway.identified and len(gateway.written) == 1


@pytest.mark.parametrize(
    "application",
    [
        "0008C03021",  # another version, without the tables of the sensors
        "0008C03122",  # the gateway with one line
        "006CC03040",  # the same number of Eelectron, a gateway of another kind
        "",  # nothing loaded
    ],
)
async def test_another_application_in_a_gira_gateway_is_refused(
    run_gira: Any, application: str
) -> None:
    with pytest.raises(DaliCommissioningError) as refused:
        await run_gira(_GIRA, application)
    assert str(refused.value) == S.OTHER_APPLICATION_LOADED
    assert not run_gira.gateway.written


async def test_a_sibling_in_place_of_the_projected_gateway_is_refused(
    run_gira: Any,
) -> None:
    with pytest.raises(DaliCommissioningError):
        await run_gira("M-0009_A-E80A-22-7594-O000A", "0008C03022")
    assert not run_gira.gateway.written


async def test_a_connection_lost_during_the_check_of_a_gira_gateway_is_told(
    run_gira: Any,
) -> None:
    with pytest.raises(ManagementConnectionTimeout):
        await run_gira(_GIRA, "0008C03022", lost=True)
    assert not run_gira.gateway.written


@pytest.mark.parametrize(
    "app_id",
    [
        "M-0008_A-C020-12-ACB7-O000A",  # checks its application itself
        "M-0002_A-A0AA-14-2BB7",  # a device of the ABB i-bus Tool
        None,
    ],
)
async def test_the_other_devices_of_this_connection_are_not_asked(
    run_gira: Any, app_id: str | None
) -> None:
    gateway = await run_gira(app_id, "")
    assert not gateway.identified and len(gateway.written) == 1
