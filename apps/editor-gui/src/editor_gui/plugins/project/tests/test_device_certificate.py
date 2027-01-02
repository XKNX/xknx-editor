"""Device certificate prompts, storage and commissioning choices."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import device_certificate as ui
from editor_gui.plugins.project.ui.device_certificate import (
    CertificateState,
    certificate_prompt,
)
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.fdsk import Fdsk
from xknxeditor.proj.core.service import DeviceKeys

_SERIAL = bytes.fromhex("00fa12345678")
_KEY = bytes(range(16))
_DEVICE = cast(Any, SimpleNamespace(node_id=7))


def test_without_a_device_only_the_code_is_asked_for() -> None:
    assert certificate_prompt(None) == [S.DEVICE_CERTIFICATE_ENTER]


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (
            CertificateState(None, key_in_use=False),
            [S.DEVICE_CERTIFICATE_NEEDED, S.DEVICE_CERTIFICATE_ENTER],
        ),
        (
            CertificateState(_SERIAL, key_in_use=False),
            [S.DEVICE_CERTIFICATE_NEEDED, S.DEVICE_CERTIFICATE_REPLACE],
        ),
        (
            CertificateState(_SERIAL, key_in_use=True),
            [S.DEVICE_CERTIFICATE_IN_USE, S.DEVICE_CERTIFICATE_REPLACE],
        ),
        (
            CertificateState(None, key_in_use=True),
            [S.DEVICE_CERTIFICATE_IN_USE, S.DEVICE_CERTIFICATE_ENTER],
        ),
    ],
)
def test_the_prompt_follows_the_key_state_and_the_stored_certificate(
    state: CertificateState, expected: list[str]
) -> None:
    assert certificate_prompt(state) == expected


def _project(keys: DeviceKeys | None) -> tuple[ProjectService, list[int]]:
    project = ProjectService(cast(Any, SimpleNamespace(io_lock=threading.RLock())))
    project._pid = "p"  # pyright: ignore[reportPrivateUsage]
    reads: list[int] = []

    def device_keys(device: Any) -> DeviceKeys | None:
        reads.append(device.node_id)
        return keys

    project.device_keys = device_keys  # type: ignore[method-assign]
    project._device_serial = lambda node_id: _SERIAL  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage]
    return project, reads


@pytest.mark.parametrize(
    ("keys", "expected"),
    [
        (None, (None, False)),
        (DeviceKeys(tool_key=_KEY, loaded_tool_key=None), (None, False)),
        (DeviceKeys(tool_key=_KEY, loaded_tool_key=None, fdsk=_KEY), (_SERIAL, False)),
        (DeviceKeys(tool_key=_KEY, loaded_tool_key=_KEY, fdsk=_KEY), (_SERIAL, True)),
        (DeviceKeys(tool_key=_KEY, loaded_tool_key=_KEY), (None, True)),
    ],
)
def test_certificate_state_of_a_device(
    keys: DeviceKeys | None, expected: tuple[bytes | None, bool]
) -> None:
    project, _ = _project(keys)
    assert project.device_certificate_state(_DEVICE) == expected


def test_certificate_state_is_read_once_per_revision() -> None:
    project, reads = _project(DeviceKeys(tool_key=_KEY, loaded_tool_key=_KEY))
    project.device_certificate_state(_DEVICE)
    project.device_certificate_state(_DEVICE)
    assert reads == [7]
    project._version += 1  # pyright: ignore[reportPrivateUsage]
    project.device_certificate_state(_DEVICE)
    assert reads == [7, 7]


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    catalog = CatalogService(tmp_path / "catalog.xknxcatalog")
    service = ProjectService(catalog)
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "test.xknx")
    service.set_project_password("test")
    yield service
    service.close()
    catalog.close_snapshot_catalog()


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _frame(dialog: ui.DeviceCertificateDialog) -> None:
    imgui.new_frame()
    dialog.render()
    imgui.end_frame()


@pytest.mark.usefixtures("context")
def test_refused_removal_keeps_the_certificate_visible(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    project.add_device_certificate(Fdsk(_SERIAL, _KEY).label)
    refused: list[str] = []
    project.set_programming_guard(
        lambda _: "busy", refused.append, certificate=lambda *_: "busy"
    )
    dialog = ui.DeviceCertificateDialog(
        lambda _: None, project.remove_device_certificate
    )
    dialog.open("Switch", state=ui.CertificateState(_SERIAL, False))
    prompts: list[str] = []
    monkeypatch.setattr(imgui, "text_wrapped", prompts.append)
    monkeypatch.setattr(
        imgui, "button", lambda label: label == S.PROJECT_CERTIFICATES_REMOVE
    )
    monkeypatch.setattr(ui, "dialog_buttons", lambda *labels, **kwargs: 0)
    _frame(dialog)
    assert refused == ["busy"]
    assert project.device_certificate_list() == [(_SERIAL, "")]
    monkeypatch.setattr(imgui, "button", lambda label: False)
    _frame(dialog)
    assert S.DEVICE_CERTIFICATE_REPLACE in prompts


@pytest.mark.usefixtures("context")
def test_retry_invalid_code_and_undo_addition(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = cast(
        Any,
        SimpleNamespace(
            _api=SimpleNamespace(project=project),
            _certificate_device=None,
            _certificate_session=project.download_generation,
        ),
    )
    dialog = ui.DeviceCertificateDialog(
        lambda code: ProjectPlugin._add_certificate(plugin, code)
    )
    actions: list[str] = []
    dialog.open("Switch", then=lambda: actions.append("resume"))
    errors: list[str] = []
    monkeypatch.setattr(imgui, "text_colored", lambda color, text: errors.append(text))
    code = Fdsk(_SERIAL, _KEY).label
    inputs = iter([(True, " "), (True, "invalid"), (False, "invalid"), (True, code)])
    monkeypatch.setattr(imgui, "input_text", lambda *_: next(inputs))
    _frame(dialog)
    _frame(dialog)
    assert not errors
    _frame(dialog)
    assert errors == [S.DEVICE_CERTIFICATE_INVALID]
    assert not actions
    assert project.device_certificate_list() == []
    _frame(dialog)
    _frame(dialog)
    assert actions == ["resume"]
    assert project.device_certificate_list() == [(_SERIAL, "")]
    assert project.undo()
    assert project.device_certificate_list() == []


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize(("choice", "expected"), [(1, ["plain"]), (2, [])])
def test_plain_and_cancel_do_not_submit_the_code(
    monkeypatch: pytest.MonkeyPatch, choice: int, expected: list[str]
) -> None:
    actions: list[str] = []
    dialog = ui.DeviceCertificateDialog(actions.append)
    dialog.open(
        "Switch",
        then=lambda: actions.append("resume"),
        plain=lambda: actions.append("plain"),
    )
    monkeypatch.setattr(imgui, "input_text", lambda *_: (False, "entered"))
    monkeypatch.setattr(ui, "dialog_buttons", lambda *labels, **kwargs: choice)
    _frame(dialog)
    assert actions == expected


@pytest.mark.usefixtures("context")
def test_later_remembers_only_the_current_choice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    choices: list[bool] = []
    dialog = ui.DeviceCertificateDialog(lambda _: pytest.fail("unexpected save"))
    monkeypatch.setattr(
        ui,
        "dialog_buttons",
        lambda *labels, **kwargs: labels.index(S.DEVICE_CERTIFICATE_LATER),
    )
    dialog.open("Switch", on_dont_ask=choices.append)
    with monkeypatch.context() as patch:
        patch.setattr(ui, "checkbox", lambda *_: (True, True))
        _frame(dialog)
    dialog.open("Dimmer", on_dont_ask=choices.append)
    _frame(dialog)
    assert choices == [True, False]


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("confirm", [False, True], ids=["cancel", "remove"])
def test_remove_requires_confirmation_and_can_be_undone(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch, confirm: bool
) -> None:
    project.add_device_certificate(Fdsk(_SERIAL, _KEY).label)
    dialog = ui.DeviceCertificateDialog(
        lambda _: None, project.remove_device_certificate
    )
    dialog.open("Switch", state=ui.CertificateState(_SERIAL, True))
    monkeypatch.setattr(
        imgui, "button", lambda label: label == S.PROJECT_CERTIFICATES_REMOVE
    )
    clicks = iter([None, 0 if confirm else 1, None])
    monkeypatch.setattr(ui, "dialog_buttons", lambda *labels, **kwargs: next(clicks))
    _frame(dialog)
    assert project.device_certificate_list() == [(_SERIAL, "")]
    monkeypatch.setattr(imgui, "button", lambda label: False)
    _frame(dialog)

    prompts: list[str] = []
    monkeypatch.setattr(imgui, "text_wrapped", prompts.append)
    _frame(dialog)
    if confirm:
        assert S.DEVICE_CERTIFICATE_ENTER in prompts
        assert project.device_certificate_list() == []
        assert project.undo()
    else:
        assert S.DEVICE_CERTIFICATE_REPLACE in prompts
    assert project.device_certificate_list() == [(_SERIAL, "")]
