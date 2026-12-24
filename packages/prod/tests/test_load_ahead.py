"""An application loaded ahead of its use takes only room that is free: it never drops another one,
and goes first when one that is used needs the room."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path
from weakref import WeakValueDictionary

import pytest

import xknxeditor.prod.application as application_module
from xknxeditor.prod.application import (
    Application,
    load_ahead,
    parse_application_xml,
)

_FIXTURE = Path(__file__).parent / "fixtures" / "fan_coil_application.xml"


@pytest.fixture(autouse=True)
def _isolated_residency(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(application_module, "_resident", OrderedDict())
    monkeypatch.setattr(application_module, "_loading", {})
    monkeypatch.setattr(application_module, "_evaluated", WeakValueDictionary())
    monkeypatch.setattr(application_module, "_memory", {})


def _parse() -> Application:
    return parse_application_xml(_FIXTURE.read_bytes(), "M-00FA")[0]


def _with_memory(memory: int) -> tuple[Application, list[int]]:
    """An application that is not loaded, whose loader first tells the memory it takes."""
    parsed = _parse()
    loads: list[int] = []

    def load() -> Application:
        with application_module._resident_lock:
            application_module._memory[app.id] = memory
            application_module._evict(keep_last=False)
        loads.append(1)
        return _parse()

    app = Application.unloaded(
        f"{parsed.id}-{memory}", "", parsed.version, parsed.manufacturer_id, load
    )
    return app, loads


def test_loading_ahead_takes_only_free_room(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(application_module, "_budget", [1_000_000_000])
    used, _ = _with_memory(100_000_000)
    used.resolved()
    fits, _ = _with_memory(200_000_000)
    large, large_loads = _with_memory(205_000_000)

    assert load_ahead(fits, most=300_000_000)
    assert fits.loaded and used.loaded
    # Its size is known before it is decoded.
    assert not load_ahead(large, most=300_000_000)
    assert not large.loaded and large_loads == []
    assert fits.loaded and used.loaded
    assert application_module._loading == {}
    # Later used, it is loaded as any other.
    large.resolved()
    assert large.loaded


def test_what_was_loaded_ahead_goes_before_what_was_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(application_module, "_budget", [300_000_000])
    used, _ = _with_memory(100_000_000)
    used.resolved()
    ahead, loads = _with_memory(100_000_005)
    assert load_ahead(ahead, most=300_000_000)
    assert load_ahead(ahead, most=0)  # in memory already
    assert loads == [1]
    third, _ = _with_memory(150_000_000)
    third.resolved()
    assert used.loaded and third.loaded
    assert not ahead.loaded


def test_a_load_ahead_gives_way_to_what_the_user_opens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(application_module, "_budget", [600_000_000])
    used, _ = _with_memory(50_000_000)
    used.resolved()
    ahead, _ = _with_memory(200_000_000)
    opened, _ = _with_memory(365_000_000)
    reload = ahead._reloader
    assert reload is not None

    def meanwhile() -> object:
        loaded = reload()
        user = threading.Thread(target=opened.resolved)
        user.start()
        user.join(20)
        return loaded

    monkeypatch.setattr(ahead, "_reloader", meanwhile)
    assert not load_ahead(ahead, most=300_000_000)
    assert used.loaded and opened.loaded and not ahead.loaded


def test_a_load_ahead_that_fails_tells_why() -> None:
    def broken() -> Application:
        raise LookupError("product data missing")

    app = Application.unloaded("A-1", "", "20", "M-0001", broken)
    with pytest.raises(LookupError):
        load_ahead(app, most=1_000_000_000)
    # The thread loads as ever then.
    assert not hasattr(application_module._ahead, "most")
    assert application_module._loading == {}
