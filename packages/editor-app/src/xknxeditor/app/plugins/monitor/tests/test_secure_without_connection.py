"""Telegrams secured with KNX Data Secure are readable with the keys of the open project or of a
loaded keyring, without a connection, whichever came first."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import pytest
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt import DPTBinary
from xknx.secure.data_secure import DataSecure
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import GroupValueWrite

from xknxeditor.app.plugins.connection.service import LinkInfo
from xknxeditor.app.plugins.health.service import CHECK_NO_VALUE_SOURCE, HealthService
from xknxeditor.app.plugins.health.tests.service_support import (
    _no_source_project,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.app.plugins.keyring.tests.rings import (
    GROUP_KEY,
    PASSWORD,
    write_keyring,
)
from xknxeditor.app.plugins.monitor import frames, records
from xknxeditor.app.plugins.monitor.formatting import (
    COLUMN_INDEX,
    ProjectIndex,
    record_cells,
    shared_cells,
)
from xknxeditor.app.plugins.monitor.group_keys import GroupKeys
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.replay import build_plan
from xknxeditor.app.plugins.monitor.service import MonitorKind
from xknxeditor.app.plugins.monitor.xmlio import export_xml, import_xml
from xknxeditor.app.runtime import Runtime, RuntimeHooks, build_runtime
from xknxeditor.app.runtime.wiring import use_health_senders
from xknxeditor.prod import MasterData
from xknxeditor.proj.models import GroupAddress as StoredGroupAddress

# pyright: reportPrivateUsage=false

_ADDRESS = "1/0/1"
_RAW = GroupAddress(_ADDRESS).raw
_PASSWORD = "Projekt-Passwort-9"


def secured(key: bytes, address: str = _ADDRESS, ticks: int = 100) -> MonitorRecord:
    """A received write of 1, secured with ``key``."""
    group = GroupAddress(address)
    sender = DataSecure(group_key_table={group: key}, individual_address_table={})
    data = sender.outgoing_cemi(
        CEMILData.init_from_telegram(
            Telegram(destination_address=group, payload=GroupValueWrite(DPTBinary(1))),
            src_addr=IndividualAddress("1.1.250"),
        )
    )
    raw = CEMIFrame(code=CEMIMessageCode.L_DATA_IND, data=data).to_knx()
    return MonitorRecord(RecordKind.TELEGRAM, ticks, raw)


def _runtime(folder: Path) -> Runtime:
    return build_runtime(
        folder / "catalog.xknxcatalog", RuntimeHooks(), master=MasterData(None)
    )


@pytest.fixture
def rt(tmp_path: Path) -> Iterator[Runtime]:
    hooks = frames.secure_group_keys, frames.group_keys_version
    runtime = _runtime(tmp_path)
    yield runtime
    runtime.project.close()
    frames.secure_group_keys, frames.group_keys_version = hooks


def _new_project(rt: Runtime, path: Path, address: str = _ADDRESS) -> tuple[int, bytes]:
    """An open project with the secured group address ``address``: its id and its key."""
    rt.project.new(path)
    rt.project.set_project_password(_PASSWORD)
    ga = rt.project.create_group_address(address, "Light")
    assert ga is not None
    rt.project.set_group_address_security(ga, "On")
    return ga, rt.project.stored_group_keys()[GroupAddress(address).raw]


def _load(rt: Runtime, *telegrams: MonitorRecord) -> list[MonitorRecord]:
    """Load a recording as a file has it."""
    rt.monitor.load(MonitorKind.GROUP, import_xml(export_xml(telegrams)).records)
    return [
        r for r in rt.monitor.channel(MonitorKind.GROUP).log.snapshot() if r.is_telegram
    ]


def _types(telegrams: list[MonitorRecord]) -> list[str]:
    return [r.frame.type_name for r in telegrams if r.frame is not None]


def test_a_loaded_recording_is_readable_with_the_open_project(
    rt: Runtime, tmp_path: Path
) -> None:
    _, key = _new_project(rt, tmp_path / "p.xknx")
    rt.tick()
    (record,) = _load(rt, secured(key))
    assert rt.connection.xknx is None
    cells = shared_cells(record, ProjectIndex())
    assert cells[COLUMN_INDEX["type"]] == "GroupValueWrite"
    assert cells[COLUMN_INDEX["raw_value"]] != ""
    assert cells[COLUMN_INDEX["security"]] != ""
    (telegram,) = rt.monitor.telegrams()
    assert (telegram.destination, telegram.payload) == (_ADDRESS, DPTBinary(1))
    assert rt.monitor.group_writers()[1] == {_RAW: {IndividualAddress("1.1.250").raw}}


def test_what_was_loaded_before_the_project_was_opened_becomes_readable(
    rt: Runtime, tmp_path: Path
) -> None:
    path = tmp_path / "p.xknx"
    _, key = _new_project(rt, path)
    rt.project.close()
    rt.tick()
    telegrams = _load(rt, secured(key))
    # Everything that keeps something of it has seen it encrypted.
    key_before = frames.group_keys_version()
    cells = record_cells(telegrams[0], ProjectIndex(), key_before)
    assert cells[COLUMN_INDEX["type"]] == "SecureService"
    assert rt.monitor.telegrams() == []
    assert rt.monitor.group_writers()[1] == {}
    seen = rt.monitor.group_writers()[0]
    part = rt.monitor.read_group_log(None)

    rt.project.open(path, _PASSWORD)
    rt.tick()
    assert _types(telegrams) == ["GroupValueWrite"]
    assert frames.group_keys_version() != key_before
    cells = record_cells(telegrams[0], ProjectIndex(), frames.group_keys_version())
    assert cells[COLUMN_INDEX["type"]] == "GroupValueWrite"
    assert len(rt.monitor.telegrams()) == 1
    version, writers = rt.monitor.group_writers()
    assert version != seen and set(writers) == {_RAW}
    assert rt.monitor.read_group_log(None).keys_version != part.keys_version


def test_restored_telegrams_are_readable(rt: Runtime, tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    _, key = _new_project(rt, path)
    rt.monitor_log.set_persist(True)
    rt.monitor.on_foreign_cemi(
        secured(key).raw,
        datetime.now(),
        LinkInfo("Other", "10.0.0.2", 3671, "IpTunneling"),
    )
    rt.tick()
    rt.project.close()
    # The editor is started again: the project's file brings them back.
    later = _runtime(tmp_path)
    later.project.open(path, _PASSWORD)
    later.tick()
    assert len(later.monitor.telegrams()) == 1
    later.project.close()


def test_health_counts_the_sender_of_a_secured_telegram(
    rt: Runtime, tmp_path: Path
) -> None:
    path = tmp_path / "p.xknx"
    # The address of the health project that only a program outside writes to.
    _, key = _new_project(rt, path, "1/1/2")
    rt.project.close()
    health = HealthService(cast(Any, _no_source_project()))
    use_health_senders(health, rt.monitor, ())

    def without_source() -> list[int | None]:
        return [f.ga_id for f in health.findings() if f.check == CHECK_NO_VALUE_SOURCE]

    _load(rt, secured(key, "1/1/2"))
    assert without_source() == [2, 3]
    rt.project.open(path, _PASSWORD)
    # Also before the next frame.
    assert without_source() == [3]


def test_a_keyring_is_enough(rt: Runtime, tmp_path: Path) -> None:
    telegrams = _load(rt, secured(GROUP_KEY))
    assert _types(telegrams) == ["SecureService"]
    rt.keyring.load(write_keyring(tmp_path / "k.knxkeys"), PASSWORD)
    rt.tick()
    assert _types(telegrams) == ["GroupValueWrite"]
    # Another telegram is not decrypted with a keyring that was cleared.
    rt.keyring.clear()
    rt.tick()
    assert _types(telegrams) == ["GroupValueWrite"]
    assert _types([secured(GROUP_KEY)]) == ["SecureService"]


def test_the_keys_of_the_project_come_before_the_keyrings(
    rt: Runtime, tmp_path: Path
) -> None:
    rt.keyring.load(write_keyring(tmp_path / "k.knxkeys"), PASSWORD)
    # The keyring helps a project without keys ...
    rt.project.new(tmp_path / "plain.xknx")
    rt.tick()
    assert _types([secured(GROUP_KEY)]) == ["GroupValueWrite"]
    # ... and not one that has its own.
    _, key = _new_project(rt, tmp_path / "p.xknx")
    rt.tick()
    assert _types([secured(GROUP_KEY), secured(key)]) == [
        "SecureService",
        "GroupValueWrite",
    ]


def test_keys_of_a_closed_project_decrypt_nothing_new(
    rt: Runtime, tmp_path: Path
) -> None:
    _, key = _new_project(rt, tmp_path / "p.xknx")
    rt.tick()
    telegrams = _load(rt, secured(key))
    assert _types(telegrams) == ["GroupValueWrite"]
    rt.project.close()
    # At once, not only with the next frame.
    assert _types([secured(key)]) == ["SecureService"]
    rt.tick()
    assert _types(telegrams) == ["GroupValueWrite"]
    _new_project(rt, tmp_path / "other.xknx")
    rt.tick()
    # The other project has another key for the same address.
    assert _types([*telegrams, secured(key)]) == ["GroupValueWrite", "SecureService"]


def test_a_key_changed_in_the_project(rt: Runtime, tmp_path: Path) -> None:
    ga, old = _new_project(rt, tmp_path / "p.xknx")
    rt.tick()
    known, late = secured(old), secured(old)
    assert _types([known]) == ["GroupValueWrite"]
    rt.project.undo()
    rt.project.set_group_address_security(ga, "On")
    new = rt.project.stored_group_keys()[_RAW]
    assert new != old
    early = secured(new)
    assert _types([early]) == ["SecureService"]
    rt.tick()
    assert _types([known, late, early]) == [
        "GroupValueWrite",
        "SecureService",
        "GroupValueWrite",
    ]


def test_a_damaged_key_leaves_the_others_usable(rt: Runtime, tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    ga, damaged = _new_project(rt, path)
    other = rt.project.create_group_address("1/0/2", "Blind")
    assert other is not None
    rt.project.set_group_address_security(other, "On")
    good = rt.project.stored_group_keys()[GroupAddress("1/0/2").raw]
    core, pid = rt.project._svc, rt.project.pid
    assert pid is not None
    session = core._state(pid).session
    row = session.get_one(StoredGroupAddress, ga)
    assert row.security_key is not None
    row.security_key = row.security_key[:12]
    session.commit()
    rt.project.close()
    rt.project.open(path, _PASSWORD)
    rt.tick()
    telegrams = _load(rt, secured(damaged), secured(good, "1/0/2"))
    assert _types(telegrams) == ["SecureService", "GroupValueWrite"]


def test_showing_a_recording_makes_no_key(rt: Runtime, tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    ga, key = _new_project(rt, path)
    core, pid = rt.project._svc, rt.project.pid
    assert pid is not None
    # Secured, but without a key yet, as after an import.
    session = core._state(pid).session
    session.get_one(StoredGroupAddress, ga).security_key = None
    session.commit()
    rt.project.close()
    rt.project.open(path, _PASSWORD)
    rt.tick()
    before = path.read_bytes(), rt.project.revision, rt.project.can_undo
    telegrams = _load(rt, secured(key))
    for _ in range(2):
        assert _types(telegrams) == ["SecureService"]
        assert rt.monitor.telegrams() == []
        rt.health.findings()
        rt.tick()
    assert rt.project.stored_group_keys() == {}
    assert (path.read_bytes(), rt.project.revision, rt.project.can_undo) == before
    # A connection makes it, which counts at once for what it receives.
    tables = rt.project.data_secure_tables()
    assert tables is not None
    rt.connection.data_secure()
    assert _types([secured(tables[0][_RAW])]) == ["GroupValueWrite"]


def test_a_replay_skips_decrypted_telegrams(rt: Runtime, tmp_path: Path) -> None:
    _, key = _new_project(rt, tmp_path / "p.xknx")
    rt.tick()
    telegrams = _load(rt, secured(key))
    assert _types(telegrams) == ["GroupValueWrite"]
    plan = build_plan(telegrams)
    assert (plan.items, plan.skipped_secure) == ([], 1)
    sent: list[bytes] = []
    with patch.object(rt.connection, "send_cemi", sent.append):
        assert rt.monitor.start_replay(telegrams).items == []
    assert sent == [] and not rt.monitor.replaying


def test_an_export_keeps_the_telegram_as_it_was_recorded(
    rt: Runtime, tmp_path: Path
) -> None:
    _, key = _new_project(rt, tmp_path / "p.xknx")
    telegram = secured(key)
    before = export_xml([telegram])
    rt.tick()
    assert _types([telegram]) == ["GroupValueWrite"]
    assert export_xml([telegram]) == before


def test_an_edit_decodes_no_telegram_again(rt: Runtime, tmp_path: Path) -> None:
    _, key = _new_project(rt, tmp_path / "p.xknx")
    rt.tick()
    telegrams = _load(
        rt,
        *(secured(key, ticks=t) for t in range(20)),
        *(secured(bytes(16), ticks=t) for t in range(20)),
        *(secured(key, "1/0/7", ticks=t) for t in range(20)),
    )
    expected = ["GroupValueWrite"] * 20 + ["SecureService"] * 40
    assert _types(telegrams) == expected
    version = frames.group_keys_version()
    with patch.object(records, "decode_cemi", wraps=records.decode_cemi) as decode:
        plain = rt.project.create_group_address("1/0/2", "Plain")
        rt.tick()
        assert _types(telegrams) == expected
        assert frames.group_keys_version() == version
        decode.assert_not_called()
        # With a new key only those are tried again that are on an address with one and
        # could not be read.
        assert plain is not None
        rt.project.set_group_address_security(plain, "On")
        rt.tick()
        assert frames.group_keys_version() != version
        assert _types(telegrams) == expected
        assert decode.call_count == 20


def test_keys_are_read_once_per_change() -> None:
    stamp: list[object] = [1]
    given: list[dict[int, bytes] | None] = [{1: b"a"}]
    reads: list[int] = []

    def read() -> dict[int, bytes] | None:
        reads.append(1)
        return given[0]

    keys = GroupKeys(lambda: stamp[0], read)
    keys.refresh()
    keys.refresh()
    assert (keys.current(), keys.version, len(reads)) == ({1: b"a"}, 1, 1)
    # A finished copy: what is read later does not change it.
    assert given[0] is not None
    given[0][2] = b"b"
    assert keys.current() == {1: b"a"}
    # Another thread has the project: the keys stay.
    stamp[0] = None
    keys.refresh()
    assert (keys.version, len(reads)) == (1, 1)
    stamp[0] = 2
    keys.refresh()
    assert (keys.current(), keys.version) == ({1: b"a", 2: b"b"}, 2)
    keys.forget()
    assert (keys.current(), keys.version) == ({}, 3)
    keys.refresh()
    assert (keys.version, len(reads)) == (4, 3)
    # It took the project only after the stamp: tried again the next time.
    given[0], stamp[0] = None, 3
    keys.refresh()
    assert keys.version == 4
    given[0] = {}
    keys.refresh()
    assert (keys.current(), keys.version, len(reads)) == ({}, 5, 5)
