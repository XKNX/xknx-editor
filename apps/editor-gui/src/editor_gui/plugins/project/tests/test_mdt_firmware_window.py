"""The firmware part of Plugin Config with a simulated device: what every end of a read shows,
that the version shown is the one of the device shown, and that the device is only read."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui import file_dialogs
from editor_gui.plugins.project.strings import S
from editor_gui.strings import get_locale, set_locale
from packages.vendor.tests.mdt_firmware_support import metadata_archive
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import OperationState
from xknxeditor.app.plugins.project.tests._mdt_firmware_bus import (
    ADDRESS,
    FirmwareEditor,
    application,
    firmware_editor,
    not_a_read,
)
from xknxeditor.vendor.mdt.firmware import FirmwareInfo

from ._mdt_firmware_bus import OTHER_ADDRESS, FirmwareWindow

INSTALLED = f"{S.MDT_FIRMWARE_INSTALLED}: "


@pytest.fixture
def editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FirmwareEditor]:
    with firmware_editor(tmp_path, monkeypatch) as made:
        yield made


@pytest.fixture
def window(
    editor: FirmwareEditor, monkeypatch: pytest.MonkeyPatch
) -> Iterator[FirmwareWindow]:
    made = FirmwareWindow(editor, monkeypatch)
    yield made
    made.close()


def _read(window: FirmwareWindow) -> list[str]:
    """Click Read Firmware Version, wait for its end, and what is shown then."""
    before = window.item()
    window.click(M.MDT_FIRMWARE_READ)
    item = window.item()
    assert item is not before
    window.editor.wait_for(item)
    return window.draw()


def _refuse_as_other_manufacturer(editor: FirmwareEditor) -> None:
    editor.device.properties[12] = b"\x00\x07"


def _disconnected(editor: FirmwareEditor) -> None:
    editor.connection.set_connection(None, None)


@pytest.mark.parametrize(
    ("spoil", "message"),
    [
        (_refuse_as_other_manufacturer, M.MDT_FIRMWARE_OTHER_MANUFACTURER),
        (_disconnected, M.SCRIPT_NOT_CONNECTED),
        (lambda e: e.device.fail("silent", 1), M.NO_RESPONSE_HINT),
        # The device goes away after it told its manufacturer.
        (lambda e: e.device.fail("silent", 2), M.NO_RESPONSE_HINT),
        (lambda e: e.device.fail("drop", 1), M.CONNECTION_ENDED),
        (lambda e: e.device.fail("drop", 2), M.CONNECTION_ENDED),
    ],
    ids=["other", "no bus", "silent", "silent later", "dropped", "dropped later"],
)
def test_a_failed_read_says_why_keeps_the_last_version_and_can_be_repeated(
    editor: FirmwareEditor,
    window: FirmwareWindow,
    spoil: Callable[[FirmwareEditor], None],
    message: str,
) -> None:
    assert INSTALLED + "4.10" in _read(window)
    before = editor.project.mdt_firmware(editor.node)
    xknx, loop = editor.connection.xknx, editor._loop
    spoil(editor)
    shown = _read(window)
    item = window.item()
    assert item is not None and item.state is OperationState.FAILED
    assert item.message is not None and message in item.message
    assert item.message in shown
    assert INSTALLED + "4.10" in shown
    assert editor.project.mdt_firmware(editor.node) == before
    editor.connection.set_connection(xknx, loop)
    editor.device.work()
    editor.device.properties[12] = b"\x00\x83"
    editor.device.properties[15] = bytes(8) + b"\x00\x49"
    shown = _read(window)
    assert INSTALLED + "4.9" in shown
    assert S.MDT_FIRMWARE_STATUS["update_available"] in shown
    assert item.message not in shown


def test_a_read_shows_the_version_and_changes_nothing(
    editor: FirmwareEditor, window: FirmwareWindow
) -> None:
    stored = editor.stored()
    assert INSTALLED + "-" in window.draw()
    assert not editor.device.frames
    shown = _read(window)
    assert INSTALLED + "4.10" in shown
    assert f"{S.MDT_FIRMWARE_COMPATIBLE}: 4.10" in shown
    assert S.MDT_FIRMWARE_STATUS["up_to_date"] in shown
    assert editor.stored() == stored
    # Block Bus Writes does not stand in the way of a read.
    editor.connection.block_bus_writes = True
    editor.device.properties[15] = bytes(8) + b"\x00\x49"
    assert INSTALLED + "4.9" in _read(window)
    # Connected and disconnected again, each time.
    assert editor.device.connections == 2


@pytest.mark.parametrize("missing", [15, 25, 78])
def test_a_property_the_device_does_not_have_is_no_failure(
    editor: FirmwareEditor, window: FirmwareWindow, missing: int
) -> None:
    editor.device.properties[15] = bytes(8) + b"\xff\x00"
    editor.device.properties[missing] = b""
    shown = _read(window)
    item = window.item()
    assert item is not None and item.state is OperationState.FINISHED
    version = "1.2.3" if missing == 78 else "-"
    assert INSTALLED + version in shown
    status = "update_available" if missing == 78 else "installed_version_unknown"
    assert S.MDT_FIRMWARE_STATUS[status] in shown


def test_a_device_without_the_identity_shows_its_version_and_says_what_is_missing(
    editor: FirmwareEditor, window: FirmwareWindow
) -> None:
    editor.device.identity = None
    shown = _read(window)
    assert INSTALLED + "4.10" in shown
    assert S.MDT_FIRMWARE_STATUS["hardware_identity_not_read"] in shown
    assert M.MDT_FIRMWARE_IDENTITY_PROBLEMS["unavailable"] in shown


@pytest.mark.parametrize("how", ["silent", "drop", "hang up"])
def test_an_identity_that_breaks_off_is_explained(
    editor: FirmwareEditor, window: FirmwareWindow, how: str
) -> None:
    # The manufacturer, two properties, the description and the first part are answered.
    editor.device.fail(how, 6)
    shown = _read(window)
    assert INSTALLED + "4.10" in shown
    assert S.MDT_FIRMWARE_STATUS["hardware_identity_not_read"] in shown
    assert M.MDT_FIRMWARE_IDENTITY_PROBLEMS["unanswered"] in shown


def test_a_canceled_read_keeps_the_last_version(
    editor: FirmwareEditor, window: FirmwareWindow
) -> None:
    assert INSTALLED + "4.10" in _read(window)
    editor.device.properties[15] = bytes(8) + b"\x00\x49"

    def click() -> object:
        window.click(M.MDT_FIRMWARE_READ)
        return window.item()

    item = editor.start_and_hold(click)
    # One read at a time.
    window.click(M.MDT_FIRMWARE_READ)
    assert window.item() is item
    assert not editor.operations.program_queue.queued
    editor.operations.cancel(item)
    editor.wait_for(item)
    assert item.state is OperationState.CANCELED
    shown = window.draw()
    assert INSTALLED + "4.10" in shown
    assert M.OPERATION_CANCELED_BY_USER in shown
    editor.let_go_on()
    shown = _read(window)
    assert INSTALLED + "4.9" in shown
    assert M.OPERATION_CANCELED_BY_USER not in shown


def test_a_waiting_read_can_be_canceled_and_never_reaches_the_device(
    editor: FirmwareEditor, window: FirmwareWindow
) -> None:
    assert editor.connection.begin_operation("recover", "1.1.200")
    window.click(M.MDT_FIRMWARE_READ)
    item = window.item()
    assert item is not None and item.state is OperationState.WAITING
    editor.operations.cancel(item)
    editor.connection.end_operation()
    assert M.OPERATION_CANCELED_BY_USER in window.draw()
    assert not editor.device.frames
    assert INSTALLED + "4.10" in _read(window)


def test_another_device_chosen_meanwhile_shows_nothing_of_the_first(
    editor: FirmwareEditor, window: FirmwareWindow
) -> None:
    second = editor.add_device(OTHER_ADDRESS)

    def click() -> object:
        window.click(M.MDT_FIRMWARE_READ)
        return window.item()

    item = editor.start_and_hold(click)
    window.node = second
    window.draw()
    editor.let_go_on()
    editor.wait_for(item)
    assert INSTALLED + "-" in window.draw()
    window.node = editor.node
    assert INSTALLED + "4.10" in window.draw()
    # A failure stays with its device, too.
    editor.device.fail("silent", 1)
    shown = _read(window)
    message = window.item()
    assert message is not None and message.message in shown
    window.node = second
    assert message.message not in window.draw()


def _give_other_address(editor: FirmwareEditor) -> None:
    editor.give_address(editor.node, OTHER_ADDRESS)


def _delete(editor: FirmwareEditor) -> None:
    editor.project.remove_device(editor.node)


def _open_another_project(editor: FirmwareEditor) -> None:
    editor.project.new(editor.folder / "other.xknx")
    # The same address, the same product and even the same number in the project.
    assert editor.add_device(ADDRESS) == editor.node


@pytest.mark.parametrize("ends", ["answered", "silent"])
@pytest.mark.parametrize(
    "change", [_give_other_address, _delete, _open_another_project]
)
def test_a_device_changed_while_it_is_read_does_not_get_the_version(
    editor: FirmwareEditor,
    window: FirmwareWindow,
    change: Callable[[FirmwareEditor], None],
    ends: str,
) -> None:
    def click() -> object:
        window.click(M.MDT_FIRMWARE_READ)
        return window.item()

    item = editor.start_and_hold(click)
    change(editor)
    window.draw()
    if ends == "silent":
        # The device answers what it held back, and is gone then.
        async def gone() -> None:
            editor.device.go_on()
            editor.device.fail("silent", 1)
            editor.device.properties[12] = b""

        editor.on_bus(gone())
    else:
        editor.let_go_on()
    editor.wait_for(item)
    assert not editor.project._mdt_firmware_reads
    shown = window.draw()
    if change is _delete:
        assert item.state is OperationState.FAILED
        assert shown == []
        return
    assert INSTALLED + "-" in shown
    if change is _open_another_project:
        assert item.message not in shown
        return
    assert item.state is OperationState.FAILED
    assert M.DEVICE_CHANGED in shown
    # Nothing is said about the old address any more, and the next try works.
    if ends == "silent":
        assert item.message not in shown
    editor.move_device(OTHER_ADDRESS)
    shown = _read(window)
    assert INSTALLED + "4.10" in shown
    assert M.DEVICE_CHANGED not in shown


def test_a_message_is_dropped_with_the_address_it_was_about(
    editor: FirmwareEditor, window: FirmwareWindow
) -> None:
    editor.device.fail("silent", 1)
    shown = _read(window)
    item = window.item()
    assert item is not None and item.message in shown
    editor.give_address(editor.node, OTHER_ADDRESS)
    assert item.message not in window.draw()


def test_a_message_is_dropped_with_a_newer_version(
    editor: FirmwareEditor, window: FirmwareWindow
) -> None:
    """An MCP client can read the device after the window's try failed."""
    editor.device.fail("silent", 1)
    shown = _read(window)
    item = window.item()
    assert item is not None and item.message in shown
    editor.device.work()
    editor.read()
    shown = window.draw()
    assert INSTALLED + "4.10" in shown
    assert item.message not in shown


def test_the_button_needs_an_mdt_device_with_an_address(
    editor: FirmwareEditor, window: FirmwareWindow
) -> None:
    without = editor.project.add_device(
        "P-1", "HP-1", "New", application(), unassigned=True
    )
    assert without is not None
    device = editor.project.find_device_by_node_id(without)
    assert device is not None and not device.individual_address
    window.node = without
    window.click(M.MDT_FIRMWARE_READ)
    assert window.item() is None
    other = editor.project.add_device(
        "P-1", "HP-1", "Other", application(b"M-0007_A-0054-00")
    )
    assert other is not None
    window.node = other
    assert window.draw() == []


_RELEASE = {
    "filename": "LED.hex",
    "product": "AKD-0424R.02",
    "specific_product": "none",
    "hardware_key": "83000440",
    "modified": "2020-01-01T00:00:00+00:00",
    "source": "Public",
    "blacklisted": False,
}


@pytest.mark.parametrize(
    ("releases", "latest", "status"),
    [
        (["4.9", "4.2"], "4.9", "newer_than_catalog"),
        (["4.10"], "4.10", "up_to_date"),
        (["4.10.0"], "4.10.0", "up_to_date"),
        (["4.10", "4.10-beta"], "4.10", "up_to_date"),
        (["4.9", "4.11-beta"], "4.11-beta", "update_available"),
        (["4.10", "4.10.0.1"], "4.10.0.1", "update_available"),
        (["10.0", "9.9"], "10.0", "update_available"),
    ],
)
def test_the_version_is_compared_with_the_catalog_of_the_project(
    editor: FirmwareEditor,
    window: FirmwareWindow,
    releases: list[str],
    latest: str,
    status: str,
) -> None:
    catalog = {
        "source": "Old.zip",
        "releases": [{**_RELEASE, "version": version} for version in releases],
    }
    editor.store_catalog(json.dumps(catalog).encode())
    shown = _read(window)
    assert f"{S.MDT_FIRMWARE_COMPATIBLE}: {latest}" in shown
    text = S.MDT_FIRMWARE_STATUS[status].format(installed="4.10", catalog=latest)
    assert text in shown
    assert any("Old.zip" in line for line in shown)


@pytest.mark.parametrize(
    "stored",
    [
        b"",
        b"{",
        b"[]",
        b'{"source": "x", "releases": []}',
        json.dumps(
            {"source": "x", "releases": [{**_RELEASE, "version": "new"}]}
        ).encode(),
    ],
    ids=["empty", "cut off", "list", "no releases", "strange version"],
)
def test_a_damaged_catalog_of_the_project_does_not_hide_the_version(
    editor: FirmwareEditor, window: FirmwareWindow, stored: bytes
) -> None:
    own = editor.project.mdt_firmware_catalog().source
    editor.store_catalog(stored)
    shown = _read(window)
    item = window.item()
    assert item is not None and item.state is OperationState.FINISHED
    assert INSTALLED + "4.10" in shown
    assert S.MDT_FIRMWARE_STATUS["up_to_date"] in shown
    assert any(own in line for line in shown)
    error = editor.project.mdt_firmware(editor.node)["catalog_error"]
    assert error and error in shown
    # Importing one again repairs it.
    editor.project.import_mdt_firmware_catalog(metadata_archive(), "new.zip")
    shown = window.draw()
    assert error not in shown
    assert editor.project.mdt_firmware(editor.node)["catalog_error"] is None
    assert any("new.zip" in line for line in shown)


def test_the_messages_follow_the_language_of_the_window(
    editor: FirmwareEditor, window: FirmwareWindow
) -> None:
    before = get_locale()
    try:
        set_locale("en")
        editor.device.identity = None
        editor.store_catalog(b"{")
        shown = _read(window)
        english = (
            M.MDT_FIRMWARE_CATALOG_DAMAGED,
            M.MDT_FIRMWARE_IDENTITY_PROBLEMS["unavailable"],
        )
        assert set(english) <= set(shown)
        # Without another read or edit: nothing keeps the English texts.
        set_locale("de")
        shown = window.draw()
        assert not set(english) & set(shown)
        assert any("Firmware-Katalog ist beschädigt" in line for line in shown)
        assert any("stellt seine Hardware-/Software-Kennung" in line for line in shown)
        _refuse_as_other_manufacturer(editor)
        assert any("ist nicht von MDT" in line for line in _read(window))
        target = editor.project.prepare_mdt_firmware_read(editor.node)
        editor.give_address(editor.node, OTHER_ADDRESS)
        with pytest.raises(ValueError, match="während des Auslesens geändert"):
            editor.project.apply_mdt_firmware_read(
                target, FirmwareInfo(131, None, None, None, None)
            )
    finally:
        set_locale(before)


def test_a_file_too_large_for_a_catalog_is_refused(
    editor: FirmwareEditor, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.vendor.mdt import firmware

    monkeypatch.setattr(firmware, "MAX_ARCHIVE_SIZE", 10)
    stored = editor.stored()
    with pytest.raises(ValueError, match=re.escape(M.PLUGIN_ACTION_FILE_TOO_LARGE)):
        editor.project.import_mdt_firmware_catalog(metadata_archive(), "large.zip")
    assert editor.stored() == stored


def test_importing_a_catalog_in_the_window(
    editor: FirmwareEditor,
    window: FirmwareWindow,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    chosen: list[str] = []
    ready = False
    monkeypatch.setattr(
        file_dialogs,
        "open_file",
        lambda **_: SimpleNamespace(ready=lambda: ready, result=lambda: list(chosen)),
    )

    def choose(*names: str, meanwhile: Callable[[], object] | None = None) -> list[str]:
        nonlocal ready
        ready = False
        window.click(M.MDT_FIRMWARE_IMPORT)
        chosen[:] = [str(tmp_path / name) for name in names]
        if meanwhile is not None:
            meanwhile()
        ready = True
        return window.draw()

    (tmp_path / "bad.zip").write_bytes(b"no archive")
    (tmp_path / "good.zip").write_bytes(metadata_archive())
    before = editor.project.mdt_firmware_catalog()
    stored = editor.stored()
    assert M.MDT_FIRMWARE_CATALOG_INVALID in choose("bad.zip")
    # Closed without a choice, and a file that is gone.
    choose()
    choose("missing.zip")
    assert editor.stored() == stored
    shown = choose(
        "good.zip", meanwhile=lambda: editor.give_address(editor.node, OTHER_ADDRESS)
    )
    assert S.MDT_IMPORT_STALE in shown
    assert editor.project.mdt_firmware_catalog() == before
    shown = choose("good.zip")
    assert S.MDT_IMPORT_STALE not in shown
    assert editor.project.mdt_firmware_catalog().source == "good.zip"
    assert any("good.zip" in line for line in shown)
    assert editor.project.undo()
    assert editor.project.mdt_firmware_catalog() == before


def test_the_check_for_writes_notices_one(editor: FirmwareEditor) -> None:
    """What the fixture looks for at the end of every test here."""
    from xknx.telegram import apci, tpci

    editor.read()
    frames = editor.device.frames
    assert {type(f.payload) for f in frames} == {
        type(None),
        apci.PropertyValueRead,
        apci.PropertyDescriptionRead,
        apci.FunctionPropertyCommand,
    }
    assert not any(map(not_a_read, frames))
    for payload in (
        apci.PropertyValueWrite(object_index=0, property_id=54, data=b"\x01"),
        apci.MemoryWrite(0x4000, b"\x01"),
        apci.Restart(),
        apci.FunctionPropertyCommand(
            object_index=0, property_id=242, data=b"\x00\x10\x00"
        ),
        apci.FunctionPropertyCommand(
            object_index=0, property_id=241, data=b"\x00\x11\x00"
        ),
    ):
        assert not_a_read(
            SimpleNamespace(tpci=tpci.TDataConnected(0), payload=payload)
        ), payload


# What an AKD-0424R.02 with firmware 4.10 gives as its order information.
_LED = bytes.fromhex("213034323452ff020f4a")


def _other_product(product: str) -> str:
    return S.MDT_FIRMWARE_OTHER_PRODUCT.format(reported="0424R", product=product)


def test_another_product_at_the_address_is_shown_with_both_names(
    editor: FirmwareEditor, window: FirmwareWindow
) -> None:
    editor.device.properties[15] = _LED
    window.node = editor.node = editor.add_device(
        OTHER_ADDRESS, order_number="AKH-0800.03"
    )
    editor.move_device(OTHER_ADDRESS)
    editor.device.properties[15] = _LED
    warning = _other_product("AKH-0800.03")
    assert warning not in window.draw()
    shown = _read(window)
    assert "0424R" in warning and "AKH-0800.03" in warning
    assert warning in shown
    # The version is still shown.
    assert INSTALLED + "4.10" in shown
    view = editor.project.mdt_firmware(editor.node)
    assert (view["reported_product"], view["other_product"]) == ("0424R", True)
    # The right device is connected there: the next read drops the warning.
    editor.device.properties[15] = b'"0800\xff\xff\x02\x0f\x31'
    editor.device.identity = None
    assert warning not in _read(window)
    view = editor.project.mdt_firmware(editor.node)
    assert (view["reported_product"], view["other_product"]) == ("0800", False)


@pytest.mark.parametrize(
    ("order", "reported"),
    [(_LED, "0424R"), (b"", None), (bytes(8) + b"\x00\x4a", None)],
    ids=["same product", "missing", "unclear"],
)
def test_nothing_is_claimed_about_the_right_or_an_unknown_product(
    editor: FirmwareEditor,
    window: FirmwareWindow,
    order: bytes,
    reported: str | None,
) -> None:
    before = editor.project.mdt_firmware(editor.node)
    assert (before["reported_product"], before["other_product"]) == (None, False)
    editor.device.properties[15] = order
    shown = _read(window)
    assert not any(line.startswith("Another product") for line in shown)
    view = editor.project.mdt_firmware(editor.node)
    assert (view["reported_product"], view["other_product"]) == (reported, False)


def test_the_other_order_numbers_of_a_hardware_are_taken_from_the_catalog(
    editor: FirmwareEditor, window: FirmwareWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.node = editor.node = editor.add_device(
        OTHER_ADDRESS, order_number="AKH-0800.03", product_ref="M-0083_H-1-1_P-A"
    )
    editor.move_device(OTHER_ADDRESS)
    editor.device.properties[15] = _LED
    products: list[Any] = [
        SimpleNamespace(product_ref_id="M-0083_H-1-1_P-B", order_number=None),
        SimpleNamespace(product_ref_id="M-0083_H-2-1_P-A", order_number="AKD-0424R.02"),
    ]
    monkeypatch.setattr(editor.catalog, "get_products", lambda: products)
    warning = _other_product("AKH-0800.03")
    assert warning in _read(window)
    # An import adds the product data that has it as a second one of the same hardware.
    products[0].order_number = "AKD-0424R.02"
    assert warning in window.draw()
    editor.catalog.generation += 1
    assert warning not in window.draw()


def test_the_product_is_told_without_another_telegram(
    editor: FirmwareEditor, window: FirmwareWindow
) -> None:
    _read(window)
    usual = len(editor.device.frames)
    editor.device.frames.clear()
    editor.device.properties[15] = _LED
    _read(window)
    assert editor.project.mdt_firmware(editor.node)["reported_product"] == "0424R"
    assert len(editor.device.frames) == usual
