"""The Export Project window: what the file is for comes first, only what that needs is shown, and
what it says about ETS before the export is what the summary says afterwards."""

from __future__ import annotations

import zipfile
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui

from editor_gui import classic as main
from editor_gui import web
from editor_gui.app import export_signing
from editor_gui.app.export_ways import WAYS, ExportWay, chosen_way, way_outcome
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.tests.project_switch_dialogs_support import _FileDialog
from editor_gui.tests.project_switch_exports_support import (
    _choose,
    _ExportApp,
    app,
    dialog,
    target,
)
from xknxeditor.app import export_snapshot, settings
from xknxeditor.app.export_outcome import (
    ExportTarget,
    Opens,
    Reason,
    result_outcome,
    stored_for_editor,
)
from xknxeditor.proj import EtsAddResult, EtsDetection, EtsInstall, export_knxproj
from xknxeditor.proj.core.knxproj_export import ExportResult

# pyright: reportPrivateUsage=false

__all__ = ["app", "dialog", "target"]  # the fixtures

ETS6, ETS5, EDITOR = ExportTarget.ETS6, ExportTarget.ETS5, ExportTarget.EDITOR
_VERSIONS = [ETS6, ETS5]
_INSTALL = EtsInstall("ETS", version="6.4.0", tested=True)


def _detected(**changes: Any) -> EtsDetection:
    found: dict[str, Any] = {
        "is_windows": True,
        "ets6": _INSTALL,
        "ets5": _INSTALL,
        "ets6_backend": True,
        "ets5_backend": True,
        "probed": (),
    }
    return EtsDetection(**(found | changes))


# --- the rules ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("target", "way", "key", "opens", "reasons"),
    [
        (ETS6, ExportWay.ETS, False, Opens.YES, ()),
        (ETS6, ExportWay.DONGLE, False, Opens.YES, ()),
        (ETS6, ExportWay.MYKNX, False, Opens.NO, (Reason.NO_SIGNING_KEY,)),
        (ETS6, ExportWay.MYKNX, True, Opens.YES, ()),
        (ETS6, ExportWay.NONE, False, Opens.NO, (Reason.NO_SIGNING_KEY,)),
        (ETS6, ExportWay.NONE, True, Opens.UNKNOWN, (Reason.NO_CERTIFICATE,)),
        (ETS5, ExportWay.ETS, False, Opens.YES, ()),
        (ETS5, ExportWay.NONE, False, Opens.NO, (Reason.NO_SIGNING_KEY,)),
        (ETS5, ExportWay.NONE, True, Opens.UNKNOWN, (Reason.PROJECT_SIZE,)),
        (ETS5, ExportWay.MYKNX, False, Opens.NO, (Reason.NO_SIGNING_KEY,)),
        (ETS5, ExportWay.MYKNX, True, Opens.UNKNOWN, (Reason.PROJECT_SIZE,)),
        (EDITOR, ExportWay.NONE, False, Opens.NOT_FOR_ETS, ()),
        (EDITOR, ExportWay.NONE, True, Opens.NOT_FOR_ETS, ()),
    ],
)
def test_the_summary_says_what_was_said_before(
    target: ExportTarget,
    way: ExportWay,
    key: bool,
    opens: Opens,
    reasons: tuple[Reason, ...],
) -> None:
    before = way_outcome(target, way, signing_key=key)
    assert (before.opens, before.reasons) == (opens, reasons)
    if way.needs_key:
        written = ExportResult(
            schema="23", placeholder_key=not key, certificate=way is ExportWay.MYKNX
        )
        assert result_outcome(target, written).text == before.text


@pytest.mark.parametrize(
    ("found", "opens", "reason"),
    [
        ({"missing_references": ["x"]}, Opens.NO, Reason.MISSING_PRODUCT_DATA),
        (
            {"schema_incompatible_products": ["M-1"]},
            Opens.NO,
            Reason.NEWER_PRODUCT_DATA,
        ),
        ({"missing_products": [MagicMock()]}, Opens.UNKNOWN, Reason.MISSING_PRODUCT),
        (
            {"missing_products": [MagicMock()], "missing_references": ["x"]},
            Opens.NO,
            Reason.MISSING_PRODUCT_DATA,
        ),
        ({"unverifiable_folders": ["P-1"]}, Opens.UNKNOWN, Reason.FILE_NAMES),
        ({"long_texts": [MagicMock()]}, Opens.UNKNOWN, Reason.LONG_NAMES),
    ],
)
def test_what_only_the_export_finds(
    found: dict[str, Any], opens: Opens, reason: Reason
) -> None:
    result = ExportResult(schema="23", certificate=True, **found)
    outcome = result_outcome(ETS6, result)
    assert (outcome.opens, outcome.reasons) == (opens, (reason,))
    assert reason.text in outcome.text


@pytest.mark.parametrize("has_ets", [True, False])
@pytest.mark.parametrize("has_key", [True, False])
@pytest.mark.parametrize("target", _VERSIONS)
def test_the_window_starts_with_the_best_way_there_is(
    target: ExportTarget, has_key: bool, has_ets: bool
) -> None:
    """No way ETS rejects while another one is open."""
    order = [Opens.YES, Opens.UNKNOWN, Opens.NO]
    usable = [way for way in WAYS[target] if has_ets or way is not ExportWay.ETS]
    way = chosen_way(target, "", has_ets=has_ets, has_key=has_key)
    assert way in usable
    outcome = way_outcome(target, way, signing_key=has_key)
    best = min(
        order.index(way_outcome(target, other, signing_key=has_key).opens)
        for other in usable
    )
    if outcome.opens is Opens.UNKNOWN:
        # ETS 5 with a key: the slow way through ETS, with a dongle, is there to choose.
        assert (target, has_key) == (ETS5, True)
    else:
        assert order.index(outcome.opens) == best


@pytest.mark.parametrize("target", _VERSIONS)
def test_the_way_used_last_is_kept_while_it_can_be_used(target: ExportTarget) -> None:
    for way in WAYS[target]:
        assert chosen_way(target, way, has_ets=True, has_key=False) is way
    assert chosen_way(target, "ets", has_ets=False, has_key=True) is not ExportWay.ETS


# --- the window --------------------------------------------------------------------------------


class _Seen:
    """What one frame of the window showed."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.texts: list[str] = []
        self.buttons: list[tuple[str, bool]] = []
        # The options by their id, and whether each can be chosen.
        self.options: dict[str, bool] = {}
        self.chosen: set[str] = set()
        self.click: str | None = None
        real_text = imgui.text_wrapped
        buttons = main.dialog_buttons

        def text_wrapped(text: str) -> None:
            self.texts.append(text)
            real_text(text)

        def radio(label: str, active: bool) -> bool:
            key = label.partition("##")[2]
            flags = imgui.get_current_context().current_item_flags
            self.options[key] = not flags & imgui.ItemFlags_.disabled
            if active:
                self.chosen.add(key)
            clicked = key == self.click and self.options[key]
            if clicked:
                self.click = None
            return clicked

        def dialog_buttons(*labels: str, **options: Any) -> int | None:
            enabled = options.get("enabled") or [True] * len(labels)
            self.buttons = list(zip(labels, enabled, strict=True))
            return buttons(*labels, **options)

        monkeypatch.setattr(imgui, "text_wrapped", text_wrapped)
        monkeypatch.setattr(export_signing, "wrapped_radio_button", radio)
        patch_app_global(monkeypatch, "dialog_buttons", dialog_buttons)

    def look(self, app: _ExportApp, click: str | None = None) -> None:
        self.click = click
        app.frames(2)
        assert self.click is None, f"{click} cannot be chosen"
        self.texts.clear()
        self.options.clear()
        self.chosen.clear()
        app.frames(1)


@pytest.fixture
def seen(app: _ExportApp, monkeypatch: pytest.MonkeyPatch) -> _Seen:
    app._export_method = app._export_method_ets5 = ""
    monkeypatch.setattr(app, "_render_ets_local_tab", MagicMock(), raising=False)
    monkeypatch.setattr(app, "_render_dongle_tab", MagicMock(), raising=False)
    # The parts of "Other Ways" too.
    monkeypatch.setattr(export_signing, "collapsing_header", lambda _label: True)
    return _Seen(monkeypatch)


def _key(monkeypatch: pytest.MonkeyPatch, there: bool) -> None:
    patch_app_global(monkeypatch, "signing_key_is_placeholder", lambda: not there)


@pytest.mark.parametrize("has_key", [True, False])
@pytest.mark.parametrize("target_of", [ETS6, ETS5, EDITOR])
def test_only_what_the_version_needs_is_shown(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    seen: _Seen,
    monkeypatch: pytest.MonkeyPatch,
    target_of: ExportTarget,
    has_key: bool,
) -> None:
    _key(monkeypatch, has_key)
    _choose(app, dialog, target)
    seen.look(app, f"for_{target_of}")
    ways = {key for key in seen.options if key.startswith("way_")}
    assert ways == {f"way_{way}" for way in WAYS.get(target_of, ())}
    needs = {
        ETS6: S.EXPORT_NEEDS_ETS6,
        ETS5: S.EXPORT_NEEDS_ETS5,
        EDITOR: S.EXPORT_NEEDS_EDITOR,
    }
    assert [text for text in needs.values() if text in seen.texts] == [needs[target_of]]
    way = chosen_way(target_of, "", has_ets=False, has_key=has_key)
    if target_of is EDITOR:
        way = ExportWay.NONE
        assert seen.chosen == {"for_editor"}
    else:
        assert seen.chosen == {f"for_{target_of}", f"way_{way}"}
    assert way_outcome(target_of, way, signing_key=has_key).text in seen.texts
    asks_for_key = target_of is not EDITOR and way.needs_key and not has_key
    assert (S.SIGNING_KEY_EXPLAINED in seen.texts) is asks_for_key


@pytest.mark.parametrize("way", WAYS[ETS6])
def test_a_missing_key_is_told_before_the_login(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    seen: _Seen,
    monkeypatch: pytest.MonkeyPatch,
    way: ExportWay,
) -> None:
    _key(monkeypatch, False)
    app._ets_detection = _detected()
    _choose(app, dialog, target)
    seen.look(app, f"way_{way}")
    assert (S.SIGNING_KEY_EXPLAINED in seen.texts) is way.needs_key
    assert way_outcome(ETS6, way, signing_key=False).text in seen.texts
    if way is ExportWay.MYKNX:
        # Not blocked, but there is no license to sign with before the login.
        assert seen.options["way_myknx"]
        assert seen.buttons[0] == (S.BTN_EXPORT, False)


@pytest.mark.parametrize("target_of", _VERSIONS)
@pytest.mark.parametrize(
    ("detection", "browser", "reason"),
    [
        (_detected(), False, None),
        (_detected(), True, lambda _ets: S.MYKNX_ETS_NOT_IN_BROWSER),
        (_detected(is_windows=False), False, lambda _ets: S.MYKNX_ETS_NOT_WINDOWS),
        (
            _detected(ets6=None, ets5=None),
            False,
            lambda ets: S.MYKNX_ETS_NONE_FOUND.format(ets=ets),
        ),
        (
            _detected(ets6_backend=False, ets5_backend=False),
            False,
            lambda _ets: S.MYKNX_ETS_NO_BACKEND,
        ),
    ],
    ids=["there", "browser", "no windows", "no ets", "no helper"],
)
def test_a_way_that_cannot_be_used_here_is_gray_with_the_reason(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    seen: _Seen,
    monkeypatch: pytest.MonkeyPatch,
    target_of: ExportTarget,
    detection: EtsDetection,
    browser: bool,
    reason: Callable[[str], str] | None,
) -> None:
    app._ets_detection = detection
    app._export_method = app._export_method_ets5 = "ets"
    _choose(app, dialog, target)
    if browser:
        monkeypatch.setattr(web, "active_hub", MagicMock())
    seen.look(app, f"for_{target_of}")
    assert seen.options["way_ets"] is (reason is None)
    assert ("way_ets" in seen.chosen) is (reason is None)
    if reason is not None:
        assert reason(target_of.ets_name) in seen.texts
    # Remembered for a computer where it works.
    assert app._export_method == app._export_method_ets5 == "ets"
    monkeypatch.setattr(web, "active_hub", None)


def test_one_installed_version_does_not_stand_in_for_the_other(
    app: _ExportApp, dialog: _FileDialog, target: Path, seen: _Seen
) -> None:
    app._ets_detection = _detected(ets5=None)
    _choose(app, dialog, target)
    seen.look(app, "for_ets6")
    assert seen.options["way_ets"]
    seen.look(app, "for_ets5")
    assert not seen.options["way_ets"]
    assert S.MYKNX_ETS_NONE_FOUND.format(ets="ETS 5") in seen.texts


def test_an_export_for_the_editor_asks_nothing_about_ets(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    seen: _Seen,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _key(monkeypatch, False)
    export = export_snapshot.export_knxproj

    def export_without_key(*args: Any, **options: Any) -> ExportResult:
        result = export(*args, **options)
        result.placeholder_key = True
        return result

    monkeypatch.setattr(export_snapshot, "export_knxproj", export_without_key)
    app._export_schema = "20"
    _choose(app, dialog, target)
    seen.look(app, "for_editor")
    assert app._export_schema == "23"
    assert app.press(S.BTN_EXPORT)
    # Neither a warning about the key before nor one after it.
    assert app.exported == ["A"]
    assert app._signing_warning_pending is None
    seen.texts.clear()
    app.frames()
    assert S.EXPORT_NOT_FOR_ETS in seen.texts
    assert not any(S.SIGNING_KEY_PLACE in text for text in seen.texts)


def test_the_choices_are_remembered(
    app: _ExportApp, dialog: _FileDialog, target: Path, seen: _Seen
) -> None:
    _choose(app, dialog, target)
    seen.look(app, "way_none")
    seen.look(app, "for_ets5")
    seen.look(app, "way_myknx")
    saved = settings.load_settings("app")
    assert saved["export_schema"] == "20"
    # One for each version: that of ETS 5 is not the one for ETS 6.
    assert (saved["export_method"], saved["export_method_ets5"]) == ("none", "myknx")
    seen.look(app, "for_editor")
    assert stored_for_editor()
    saved = settings.load_settings("app")
    assert (saved["export_method"], saved["export_method_ets5"]) == ("none", "myknx")
    seen.look(app, "for_ets6")
    assert not stored_for_editor()
    assert seen.chosen == {"for_ets6", "way_none"}


# --- the files ---------------------------------------------------------------------------------


def _members(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


@pytest.mark.parametrize("has_key", [True, False])
@pytest.mark.parametrize(
    ("target_of", "way", "schema"),
    [
        (ETS6, "none", "23"),
        (ETS6, "myknx", "23"),
        (ETS6, "ets", "23"),
        (ETS5, "none", "20"),
        (ETS5, "myknx", "20"),
        (ETS5, "ets", "20"),
        (EDITOR, "", "23"),
    ],
)
def test_the_files_are_those_the_former_window_wrote(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    tmp_path: Path,
    seen: _Seen,
    monkeypatch: pytest.MonkeyPatch,
    target_of: ExportTarget,
    way: str,
    schema: str,
    has_key: bool,
) -> None:
    """Each kind against a direct export with the format and the signer it always had."""
    _key(monkeypatch, has_key)
    app._signing_warning_acknowledged = True
    app._ets_detection = _detected()
    app._myknx_oauth_session = None

    def certificate(_pid: str, _signature: bytes, name: str) -> bytes:
        return f"certificate {name}".encode()

    signer = certificate if way == "myknx" else None
    expected: list[dict[str, bytes]] = []

    def export(source: Path, dest: Path, **options: Any) -> ExportResult:
        options["fetch_master"] = False
        plain = tmp_path / "plain.knxproj"
        export_knxproj(
            source,
            plain,
            schema=schema,
            certificate_signer=signer,
            catalog_sources=options["catalog_sources"],
        )
        expected.append(_members(plain))
        return export_knxproj(source, dest, **options)

    def sign_locally(staged: Path, dest: str, **_options: Any) -> SimpleNamespace:
        Path(dest).write_bytes(Path(staged).read_bytes())
        return SimpleNamespace(
            certificate_written=True,
            validation_ok=True,
            license_name="Owner",
            licensed_devices=1,
            notes=(),
        )

    version = MagicMock(side_effect=sign_locally)
    other = MagicMock()
    monkeypatch.setattr(export_snapshot, "export_knxproj", export)
    patch_app_global(
        monkeypatch, "ets_local_sign", version if target_of is ETS6 else other
    )
    patch_app_global(
        monkeypatch, "ets5_local_sign", version if target_of is ETS5 else other
    )
    patch_app_global(
        monkeypatch, "myknx_certificate_signer", lambda *_args: certificate
    )
    monkeypatch.setattr(
        app, "_render_myknx_login_tab", lambda _logging_in: "product", raising=False
    )
    _choose(app, dialog, target)
    seen.look(app, f"for_{target_of}")
    if way:
        seen.look(app, f"way_{way}")
    assert app.press(S.BTN_EXPORT)
    assert [_members(target)] == expected
    assert version.called is (way == "ets")
    other.assert_not_called()
    if way == "ets":
        # The window after it starts with the same line.
        assert app._ets_result is not None
        said = way_outcome(target_of, ExportWay.ETS, signing_key=has_key).text
        assert app._ets_result.startswith(f"{said}\n")


@pytest.mark.parametrize("replace", [False, True])
def test_the_installed_ets_6_can_take_the_project_instead_of_a_file(
    app: _ExportApp,
    dialog: _FileDialog,
    target: Path,
    seen: _Seen,
    monkeypatch: pytest.MonkeyPatch,
    replace: bool,
) -> None:
    _key(monkeypatch, True)
    app._signing_warning_acknowledged = True
    app._ets_detection = _detected()
    app._ets_add_to_store = True
    # Ticked at the export before.
    app._ets_replace_in_store = True
    cancel_offered: list[bool] = []

    def add_to_ets(*args: object, **kwargs: object) -> EtsAddResult:
        # ETS cannot be stopped once it runs, so Cancel is no longer offered.
        cancel_offered.append(app._progress_cancel is not None)
        return EtsAddResult(
            project_id="P-02DF",
            project_path=r"C:\ProgramData\KNX\ETS6\ProjectStore\P-02DF",
            license_name="Owner",
            license_number="42",
            licensed_devices=255,
            notes=("a work folder is left in X; delete it",),
        )

    add = MagicMock(side_effect=add_to_ets)
    sign = MagicMock()
    patch_app_global(monkeypatch, "ets_local_add", add)
    patch_app_global(monkeypatch, "ets_local_sign", sign)
    _choose(app, dialog, target)
    # Losing what was changed in ETS is asked for again on every export.
    assert not app._ets_replace_in_store
    app._ets_replace_in_store = replace
    seen.look(app, "for_ets6")
    seen.look(app, "way_ets")
    assert app.press(S.MYKNX_DONGLE_EXPORT_STORE)
    add.assert_called_once()
    assert add.call_args.kwargs["replace"] is replace
    sign.assert_not_called()
    assert not target.exists()
    assert cancel_offered == [False]
    # Only what ETS has now, nothing about a file ETS opens.
    assert app._ets_result == (
        S.MYKNX_ETS_DONE_ADDED.format(project="P-02DF", name="Owner")
        + "\n\na work folder is left in X; delete it"
    )


@pytest.mark.parametrize(("target_of", "offered"), [(ETS6, True), (ETS5, False)])
def test_only_ets_6_offers_to_take_the_project(
    app: _ExportApp,
    monkeypatch: pytest.MonkeyPatch,
    target_of: ExportTarget,
    offered: bool,
) -> None:
    app._ets_detection = _detected()
    labels: list[str] = []

    def checkbox(label: str, value: bool) -> tuple[bool, bool]:
        labels.append(label)
        return False, value

    monkeypatch.setattr(export_signing, "checkbox", checkbox)
    imgui.new_frame()
    imgui.begin("Window")
    app._render_ets_local_tab(target_of)
    imgui.end()
    imgui.end_frame()
    assert (S.MYKNX_ETS_ADD_TO_STORE in labels) is offered


@pytest.mark.parametrize(
    ("add", "replace", "offered", "warned"),
    [
        (False, True, False, False),
        (True, False, True, False),
        (True, True, True, True),
    ],
)
def test_replacing_in_ets_6_is_offered_with_adding_and_warns(
    app: _ExportApp,
    monkeypatch: pytest.MonkeyPatch,
    add: bool,
    replace: bool,
    offered: bool,
    warned: bool,
) -> None:
    app._ets_detection = _detected()
    app._ets_add_to_store = add
    app._ets_replace_in_store = replace
    labels: list[str] = []
    hints: list[str] = []

    def checkbox(label: str, value: bool) -> tuple[bool, bool]:
        labels.append(label)
        return False, value

    monkeypatch.setattr(export_signing, "checkbox", checkbox)
    monkeypatch.setattr(export_signing, "dimmed_text", hints.append)
    imgui.new_frame()
    imgui.begin("Window")
    app._render_ets_local_tab(ETS6)
    imgui.end()
    imgui.end_frame()
    assert (S.MYKNX_ETS_REPLACE_IN_STORE in labels) is offered
    assert (S.MYKNX_ETS_REPLACE_HINT in hints) is warned
