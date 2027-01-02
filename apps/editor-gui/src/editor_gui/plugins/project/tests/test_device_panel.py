"""The Device and Manufacturer panels used with the mouse and the keyboard: what is typed or chosen
in them is in the project as one undo step, and what the project refuses is told."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.widgets.icon_button import ICON_COPY
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service_mixins.security_rules import (
    IpSecureSettings,
)
from xknxeditor.app.plugins.project.tests.application_change_tunnels_support import (
    _HW,
    _OLD,
    _application,
    _program,
)
from xknxeditor.namespaces.intermediate import ApplicationProgram

from ._parameter_window import APP, ParameterWindow, application, open_window

ADDRESS = "##individual_address"
SERIAL = "##serial_number"
SECURE = "##secure_commissioning"


@pytest.fixture
def window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[ParameterWindow]:
    with open_window(tmp_path, monkeypatch) as window:
        window.draw = window.panel.render_device
        yield window


def _choose(window: ParameterWindow, combo: str, choice: str) -> None:
    window.click(combo)
    window.click(choice)


# --- Address and serial number ----------------------------------------------------------------


def test_a_typed_address_is_one_undo_step(window: ParameterWindow) -> None:
    node_id = window.add("Lamp", application())
    window.select(node_id)
    before, steps = window.device(node_id).individual_address, window.steps
    window.enter(ADDRESS, "1.1.77")
    assert window.device(node_id).individual_address == "1.1.77"
    assert window.steps == steps + 1
    window.project.undo()
    assert window.device(node_id).individual_address == before


@pytest.mark.parametrize("text", ["1.1", "1.1.256", "lamp"])
def test_an_address_that_is_none_is_told_and_not_stored(
    window: ParameterWindow, text: str
) -> None:
    node_id = window.add("Lamp", application())
    window.select(node_id)
    before, steps = window.device(node_id).individual_address, window.steps
    window.enter(ADDRESS, text)
    assert window.device(node_id).individual_address == before
    assert window.steps == steps
    (warning,) = window.warned
    assert text in warning


def test_the_address_of_another_device_is_refused(window: ParameterWindow) -> None:
    app = application()
    first, second = window.add("First", app), window.add("Second", app)
    window.select(second)
    before, taken = (window.device(n).individual_address for n in (second, first))
    window.enter(ADDRESS, taken)
    assert window.device(second).individual_address == before
    assert len(window.warned) == 1


def _serial(window: ParameterWindow, node_id: int) -> str:
    """The serial number the panel shows for the device in its field."""
    info = window.project.get_device_info(node_id)
    assert info is not None
    return info.serial_number or ""


def test_a_serial_number_is_stored_and_emptied(window: ParameterWindow) -> None:
    node_id = window.add("Lamp", application())
    window.select(node_id)
    assert _serial(window, node_id) == ""
    steps = window.steps
    window.enter(SERIAL, " 00fa:12345678 ")
    stored = _serial(window, node_id)
    assert stored != ""
    assert window.steps == steps + 1
    # The same number typed again is no change.
    window.enter(SERIAL, "00FA:12345678")
    assert window.steps == steps + 1
    window.enter(SERIAL, "")
    assert _serial(window, node_id) == ""
    window.project.undo()
    assert _serial(window, node_id) == stored
    assert window.warned == []


def test_a_serial_number_that_is_none_is_told(window: ParameterWindow) -> None:
    node_id = window.add("Lamp", application())
    window.select(node_id)
    steps = window.steps
    window.enter(SERIAL, "00FA:12")
    assert window.warned == [S.SERIAL_NUMBER_INVALID]
    assert _serial(window, node_id) == ""
    assert window.steps == steps


# --- A KNX IP Secure interface ------------------------------------------------------------------


@pytest.fixture
def interface(window: ParameterWindow, monkeypatch: pytest.MonkeyPatch) -> int:
    """A KNX IP Secure interface with two tunnels in a project with a password, shown."""
    app: ApplicationProgram = _application(_OLD)
    catalog = window.project._catalog
    monkeypatch.setattr(catalog, "get_application", {_OLD: app}.get)
    monkeypatch.setattr(
        catalog, "get_program_application_id", {_program(_OLD).id: _OLD}.get
    )
    monkeypatch.setattr(catalog, "hardware_is_ip_enabled", lambda _id: True)
    window.project.set_project_password("Project-1")
    node_id = _add_interface(window, app)
    window.select(node_id)
    return node_id


def _add_interface(window: ParameterWindow, app: ApplicationProgram) -> int:
    node_id = window.project.add_device(
        f"{_HW}_P-1", _program(_OLD).id, "Interface", app
    )
    assert node_id is not None
    return node_id


def _another_device(window: ParameterWindow, shown: int) -> None:
    """Show another interface."""
    app = window.device(shown).app
    assert app is not None
    window.select(_add_interface(window, app))


def _project_opened_again(window: ParameterWindow, shown: int) -> None:
    path = window.project.path
    assert path is not None
    window.project.open(path, "Project-1")
    window.select(shown)


_LEFT = pytest.mark.parametrize(
    "leave",
    [_another_device, _project_opened_again],
    ids=["another device", "project opened again"],
)


def _settings(window: ParameterWindow, node_id: int) -> IpSecureSettings:
    settings = window.project.ip_secure_settings(window.device(node_id))
    assert settings is not None
    return settings


def _open_ip_secure(window: ParameterWindow, node_id: int) -> IpSecureSettings:
    assert window.project.set_secure_commissioning(window.device(node_id), True)
    window.frames(3)
    window.click(S.CONFIGURE_IP_SECURE, x=0.1)
    return _settings(window, node_id)


def test_secure_commissioning_is_switched_as_one_undo_step(
    window: ParameterWindow, interface: int
) -> None:
    def activated() -> bool | None:
        return window.project.secure_commissioning(window.device(interface))

    before, steps = activated(), window.steps
    names = {True: S.SECURE_COMMISSIONING_ON, False: S.SECURE_COMMISSIONING_OFF}
    assert before is not None
    # The state it has already is no change.
    _choose(window, SECURE, names[before])
    assert window.steps == steps
    _choose(window, SECURE, names[not before])
    assert activated() is not before
    assert window.steps == steps + 1
    window.project.undo()
    assert activated() is before


def test_ip_secure_settings_are_edited(window: ParameterWindow, interface: int) -> None:
    old = _open_ip_secure(window, interface)
    steps = window.steps
    window.enter("##ip_secure_commissioning_password", "Commission-1")
    window.enter("##ip_secure_authentication_code", "Authenticate-1")
    tunnel = next(i for i in old.interfaces if i.user_id is not None)
    window.enter(f"##ip_secure_interface:{tunnel.ref_id}", "Tunnel-1")
    window.click(S.CONFIGURE_IP_SECURE_TUNNELLING, x=0.02)
    new = _settings(window, interface)
    assert new.commissioning_password == "Commission-1"
    assert new.authentication_code == "Authenticate-1"
    assert new.secure_tunnelling is not old.secure_tunnelling
    assert {i.ref_id: i.password for i in new.interfaces} == {
        i.ref_id: "Tunnel-1" if i.ref_id == tunnel.ref_id else i.password
        for i in old.interfaces
    }
    assert window.warned == []
    # They are stored like the generated ones, outside the history.
    assert window.steps == steps


def test_a_refused_ip_secure_setting_is_told(
    window: ParameterWindow, interface: int
) -> None:
    old = _open_ip_secure(window, interface)
    steps = window.steps
    window.enter("##ip_secure_commissioning_password", "x" * 200)
    assert len(window.warned) == 1
    assert _settings(window, interface) == old
    assert window.steps == steps


@_LEFT
def test_shown_ip_secure_passwords_are_hidden_again(
    window: ParameterWindow,
    interface: int,
    monkeypatch: pytest.MonkeyPatch,
    leave: Callable[[ParameterWindow, int], None],
) -> None:
    hidden: dict[str, bool] = {}
    draw = imgui.input_text

    def noted(label: str, value: str, flags: int = 0) -> tuple[bool, str]:
        hidden[label] = bool(flags & imgui.InputTextFlags_.password)
        return draw(label, value, flags)

    monkeypatch.setattr(imgui, "input_text", noted)
    _open_ip_secure(window, interface)
    field = "##ip_secure_commissioning_password"
    assert hidden[field]
    window.click(S.CONFIGURE_IP_SECURE_SHOW, x=0.02)
    assert not hidden[field]
    leave(window, interface)
    device = window.project.selected_device
    assert device is not None
    window.project.set_secure_commissioning(device, True)
    hidden.clear()
    window.frames(3)
    assert hidden[field]


def test_an_ip_secure_password_is_copied(
    window: ParameterWindow, interface: int
) -> None:
    settings = _open_ip_secure(window, interface)
    window.click(f"{ICON_COPY}##copy_ip_secure_commissioning_password")
    assert imgui.get_clipboard_text() == settings.commissioning_password != ""
    assert window.notified == [S.CONFIGURE_COPIED]


def test_additional_addresses_are_edited(
    window: ParameterWindow, interface: int
) -> None:
    window.click(M.CONFIGURE_ADDITIONAL_ADDRESSES, x=0.1)
    steps = window.steps
    line = window.device(interface).individual_address.rpartition(".")[0]
    window.enter("##additional_address:1", f"{line}.200")
    window.enter("##additional_name:1", "Visualisation")
    window.enter("##additional_description:1", "Tablet")
    first = window.project.additional_addresses(interface)[0]
    assert (first.address, first.name, first.description) == (
        f"{line}.200",
        "Visualisation",
        "Tablet",
    )
    assert window.steps == steps + 3
    # The address is taken by the first tunnel now.
    window.enter("##additional_address:2", f"{line}.200")
    assert window.project.additional_addresses(interface)[1].address != f"{line}.200"
    assert window.steps == steps + 3
    assert any(f"{line}.200" in text for text in window.texts)


def test_missing_additional_addresses_are_assigned(
    window: ParameterWindow, interface: int
) -> None:
    window.click(M.CONFIGURE_ADDITIONAL_ADDRESSES, x=0.1)
    window.enter("##additional_address:1", "")
    addresses = [e.address for e in window.project.additional_addresses(interface)]
    assert addresses[0] is None
    window.click(S.BTN_ASSIGN_ADDITIONAL_ADDRESSES)
    after = [e.address for e in window.project.additional_addresses(interface)]
    assert None not in after
    assert after[1] == addresses[1]
    assert len(set(after)) == 2


def test_ip_settings_are_edited(window: ParameterWindow, interface: int) -> None:
    window.click(M.CONFIGURE_IP_CONFIG, x=0.1)
    window.click(S.CONFIGURE_IP_STATIC, x=0.02)
    window.enter("##ip_ip_address", "192.168.1.20")
    settings = window.project.ip_settings(interface)
    assert settings is not None
    assert settings.ip_address == "192.168.1.20"
    steps = window.steps
    window.enter("##ip_subnet_mask", "lamp")
    assert window.steps == steps
    window.click(S.CONFIGURE_IP_AUTOMATIC, x=0.02)
    settings = window.project.ip_settings(interface)
    assert settings is not None
    assert settings.assign == "Auto"


@_LEFT
def test_a_refused_ip_address_goes_with_the_device_it_was_typed_for(
    window: ParameterWindow,
    interface: int,
    leave: Callable[[ParameterWindow, int], None],
) -> None:
    window.click(M.CONFIGURE_IP_CONFIG, x=0.1)
    window.click(S.CONFIGURE_IP_STATIC, x=0.02)
    window.enter("##ip_subnet_mask", "lamp")
    assert M.CONFIGURE_IP_INVALID in window.texts
    leave(window, interface)
    assert M.CONFIGURE_IP_CONFIG in window.rects
    assert M.CONFIGURE_IP_INVALID not in window.texts
    window.select(interface)
    assert "##ip_subnet_mask" in window.rects
    assert M.CONFIGURE_IP_INVALID not in window.texts


# --- Actions and details -----------------------------------------------------------------------


def test_restart_is_queued_for_a_device_with_an_address(
    window: ParameterWindow,
) -> None:
    app = application()
    parked, placed = window.add("Parked", app), window.add("Placed", app)
    window.project.park_device(parked)
    queue = window.plugin.operations.program_queue
    window.select(parked)
    window.click(M.BTN_RESTART_DEVICE)
    assert [*queue.active, *queue.history] == []
    window.select(placed)
    window.click(M.BTN_RESTART_DEVICE)
    (item,) = (*queue.active, *queue.history)
    assert item.node_id == placed
    assert item.action is not None
    assert item.action.kind == "restart"


def test_a_click_on_a_detail_copies_it(window: ParameterWindow) -> None:
    window.draw = window.panel.render_manufacturer
    node_id = window.add("Lamp", application())
    window.select(node_id)
    value = next(label for label in window.rects if label.startswith(APP))
    window.click(value, x=0.1)
    assert imgui.get_clipboard_text() == APP
    assert window.notified == [S.CONFIGURE_COPIED]
