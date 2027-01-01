"""The Gira X1 logic loaded, edited and saved through the service."""

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.gira_x1 import service as service_module
from xknxeditor.gira_x1.content import shown_value
from xknxeditor.gira_x1.gira_logic import livepage, server, x1
from xknxeditor.gira_x1.service import (
    LEFT_OUT,
    AddressUse,
    GiraLogicError,
    GiraX1Service,
    is_gira_x1,
    raw_address,
    tools,
)
from xknxeditor.gira_x1.tests.gpa_support import (
    GATE,
    KITCHEN,
    LIGHT_ADDRESS,
    SWITCH_ADDRESS,
    gpa,
    write_gpa,
    write_gpa_with_secrets,
)

_RENAME = [{"op": "rename_page", "page": "Drafts", "name": "Ideas"}]


def _loaded(tmp_path: Path) -> GiraX1Service:
    service = GiraX1Service()
    service.load(str(write_gpa(tmp_path)))
    return service


def test_every_tool_but_the_upload_is_offered() -> None:
    assert set(server.HANDLERS) == {*tools(), *LEFT_OUT}
    assert "x1_upload" not in tools()


def test_nothing_is_loaded_at_first() -> None:
    service = GiraX1Service()
    assert service.project is None
    assert service.uses() == service.senders() == frozenset()
    with pytest.raises(GiraLogicError, match="No project loaded"):
        service.call("list_logic_pages", {})


def test_the_loaded_logic(tmp_path: Path) -> None:
    woken: list[None] = []
    service = GiraX1Service(wake=lambda: woken.append(None))
    text = service.load(str(write_gpa(tmp_path)))
    assert "2 logic pages, 4 nodes, 2 connections, 2 node libraries" in text
    assert woken
    project = service.project
    assert project is not None
    assert project.project_name == "Home"
    assert [(p.name, p.state, p.nodes, p.connections) for p in project.pages] == [
        ("Drafts", "UNASSIGNED", 1, 0),
        ("Kitchen", "active", 3, 2),
    ]
    assert project.pages[1].id == KITCHEN
    assert project.libraries == 2
    assert project.unsaved_edits == 0
    # Errors first; the parked page is only mentioned.
    assert [f.severity for f in project.findings] == sorted(
        (f.severity for f in project.findings),
        key=("error", "warning", "info").index,
    )
    assert any(f.code == "I009" and f.page == "Drafts" for f in project.findings)
    switch, light = project.addresses.values()
    assert (switch.raw, switch.datapoints, switch.datapoint_types) == (
        SWITCH_ADDRESS,
        ("Kitchen Switch",),
        ("1.001",),
    )
    assert switch.triggers == (AddressUse("Kitchen", "Switch"),) and not switch.sends
    assert light.sends == (AddressUse("Kitchen", "Light"),) and not light.triggers
    assert service.uses() == {SWITCH_ADDRESS, LIGHT_ADDRESS}
    assert service.senders() == {LIGHT_ADDRESS}


def test_the_same_sets_until_something_changes(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    uses = service.uses()
    service.call("list_logic_pages", {})
    assert service.uses() is uses


def test_an_edit_is_kept_until_saved(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    service.call("edit_logic", {"operations": _RENAME})
    assert service.project is not None
    assert service.project.unsaved_edits == 1
    assert [p.name for p in service.project.pages] == ["Ideas", "Kitchen"]
    with pytest.raises(GiraLogicError, match="unsaved edits"):
        service.load(str(tmp_path / "home.gpa"))
    target = tmp_path / "edited.gpa"
    assert "Saved 1 edit(s)" in service.save(str(target))
    assert service.project.unsaved_edits == 0
    # The edited file has the edit; the source file is unchanged.
    service.load(str(target))
    assert [p.name for p in service.project.pages] == ["Ideas", "Kitchen"]
    service.load(str(tmp_path / "home.gpa"))
    assert [p.name for p in service.project.pages] == ["Drafts", "Kitchen"]


def test_unsaved_edits_can_be_discarded(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    service.call("edit_logic", {"operations": _RENAME})
    service.load(str(tmp_path / "home.gpa"), discard_changes=True)
    assert service.project is not None
    assert service.project.unsaved_edits == 0


def test_a_file_is_never_overwritten(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    service.call("edit_logic", {"operations": _RENAME})
    with pytest.raises(GiraLogicError, match="already exists"):
        service.save(str(tmp_path / "home.gpa"))
    assert service.project is not None
    assert service.project.unsaved_edits == 1


def test_a_failed_edit_changes_nothing(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    before = service.project
    with pytest.raises(GiraLogicError, match="EditError"):
        service.call("edit_logic", {"operations": [{"op": "delete_page", "page": "x"}]})
    assert service.project == before


def test_services_keep_their_own_logic(tmp_path: Path) -> None:
    loaded = _loaded(tmp_path)
    other = GiraX1Service()
    with pytest.raises(GiraLogicError, match="No project loaded"):
        other.call("list_logic_pages", {})
    assert "Kitchen" in loaded.call("list_logic_pages", {})


def test_only_offered_tools_run() -> None:
    service = GiraX1Service()
    for name in ("x1_upload", "x1_upload_confirm", "nothing"):
        with pytest.raises(KeyError):
            service.call(name, {})


def test_raw_address() -> None:
    assert raw_address("1/2/3") == (1 << 11) | (2 << 8) | 3
    assert raw_address("31/7/255") == 0xFFFF


def test_the_gira_x1_is_known_by_its_application() -> None:
    assert is_gira_x1("M-0008_A-F010-10-83A8")
    assert not is_gira_x1("M-0008_A-F020-30-B4ED")


def test_the_logic_closes_with_the_knx_project(tmp_path: Path) -> None:
    woken: list[None] = []
    service = GiraX1Service(wake=lambda: woken.append(None))
    service.load(str(write_gpa(tmp_path)))
    service.close()
    assert service.project is None
    assert service.uses() == service.senders() == frozenset()
    assert service.lost_edits == []
    assert woken
    with pytest.raises(GiraLogicError, match="load_project first"):
        service.call("list_logic_pages", {})


def test_unsaved_edits_lost_as_the_project_closes_are_counted(tmp_path: Path) -> None:
    service = _loaded(tmp_path)
    service.call("edit_logic", {"operations": _RENAME})
    service.close()
    assert service.lost_edits == [1]
    service.close()
    assert service.lost_edits == [1]


def test_logic_that_cannot_be_read_is_not_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _loaded(tmp_path)

    def broken(_prj: object, _editor: object, _protected: bool) -> None:
        raise ValueError("odd page")

    monkeypatch.setattr(service_module, "_snapshot", broken)
    with pytest.raises(GiraLogicError, match="cannot be read: ValueError: odd page"):
        service.call("edit_logic", {"operations": _RENAME})
    assert service.project is None
    assert service.uses() == frozenset()


class _SlowX1:
    """Answers once released; tells when it was asked."""

    def __init__(self, answer: object) -> None:
        self._answer = answer
        self.asked = threading.Event()
        self.release = threading.Event()

    def __call__(self) -> Any:
        self.asked.set()
        assert self.release.wait(20)
        if isinstance(self._answer, Exception):
            raise self._answer
        return self._answer


@contextmanager
def _while_asked(slow: _SlowX1, work: Callable[[], str]) -> Iterator[list[str]]:
    """Runs ``work`` on a thread of its own; the block runs while the X1 is asked. Its result,
    or what it was refused with, is in the list after the block."""
    results: list[str] = []

    def run() -> None:
        try:
            results.append(work())
        except GiraLogicError as exc:
            results.append(f"refused: {exc}")

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        assert slow.asked.wait(20)
        yield results
    finally:
        slow.release.set()
        thread.join(20)
    assert not thread.is_alive()


def _close(service: GiraX1Service) -> None:
    """Close on another thread, so a close that waits fails instead of hanging."""
    thread = threading.Thread(target=service.close, daemon=True)
    thread.start()
    thread.join(5)
    assert not thread.is_alive(), "closing waits for the X1"


@pytest.fixture
def export(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _SlowX1:
    slow = _SlowX1(gpa())
    monkeypatch.setattr(x1, "fetch_export", slow)
    for name in ("X1_USER", "X1_PASS", "X1_CERT_SHA256", "GIRA_CACHE_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("X1_HOST", "x1.invalid")
    return slow


@pytest.fixture
def page(monkeypatch: pytest.MonkeyPatch) -> _SlowX1:
    slow = _SlowX1([])
    monkeypatch.setattr(server, "_x1_content", slow)
    return slow


def test_the_export_of_the_x1_is_loaded(
    export: _SlowX1, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIRA_CACHE_DIR", str(tmp_path / "cache"))
    export.release.set()
    service = GiraX1Service()
    text = service.load(" X1 ")
    assert "no certificate fingerprint configured" in text
    assert service.project is not None
    assert service.project.project_name == "Home"
    assert service.project.source.startswith("X1 x1.invalid")
    assert (tmp_path / "cache" / "x1_export.zip").read_bytes() == gpa()
    # The copy downloads by itself again, and keeps nothing of the logic.
    assert vars(server)["x1"] is x1
    assert vars(server)["_state"] == {"prj": None, "editor": None}


def test_closing_does_not_wait_for_the_export_of_the_x1(export: _SlowX1) -> None:
    service = GiraX1Service()
    with _while_asked(export, lambda: service.load("x1")) as results:
        _close(service)
    assert results == ["refused: the KNX project closed while the logic was loading"]
    assert service.project is None


def test_closing_does_not_wait_for_the_comparison(
    page: _SlowX1, tmp_path: Path
) -> None:
    service = _loaded(tmp_path)
    with _while_asked(page, lambda: service.call("x1_logic_verify", {})) as results:
        _close(service)
    assert results == [
        "refused: the KNX project closed while the logic was compared with the X1"
    ]


def test_the_loaded_logic_is_compared_with_the_x1(
    page: _SlowX1, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    page.release.set()
    service = GiraX1Service()
    with pytest.raises(GiraLogicError, match="RuntimeError: No project loaded"):
        service.call("x1_logic_verify", {})
    assert not page.asked.is_set()
    service.load(str(write_gpa(tmp_path)))
    text = service.call("x1_logic_verify", {})
    assert "== Kitchen" in text and "not loaded on the X1" in text
    with pytest.raises(GiraLogicError, match="ValueError: Page 'Attic' is neither"):
        service.call("x1_logic_verify", {"page": "Attic"})
    monkeypatch.setattr(server, "MAX_CHARS", 10)
    assert "[truncated, " in service.call("x1_logic_verify", {})


def test_what_the_x1_refuses_is_told_and_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _loaded(tmp_path)
    before = service.project
    failing = _SlowX1(RuntimeError("X1 not reachable: timed out"))
    failing.release.set()
    monkeypatch.setattr(x1, "fetch_export", failing)
    monkeypatch.setattr(server, "_x1_content", failing)
    for work in (
        lambda: service.load("x1"),
        lambda: service.call("x1_logic_verify", {}),
    ):
        with pytest.raises(
            GiraLogicError, match=r"^RuntimeError: X1 not reachable: timed out$"
        ):
            work()
    assert service.project is before


def test_unsaved_edits_are_not_replaced_by_the_export_of_the_x1(
    export: _SlowX1, tmp_path: Path
) -> None:
    service = _loaded(tmp_path)
    # Edited while the X1 sends its project.
    with _while_asked(export, lambda: service.load("x1")) as results:
        service.call("edit_logic", {"operations": _RENAME})
    assert "There are unsaved edits" in results[0]
    assert service.project is not None and service.project.unsaved_edits == 1
    # Edits there before are discarded when asked.
    service.load("x1", discard_changes=True)
    assert service.project.unsaved_edits == 0
    assert service.project.source.startswith("X1 ")


def test_what_changed_while_the_x1_sent_its_project_is_kept(
    export: _SlowX1, tmp_path: Path
) -> None:
    service = _loaded(tmp_path)

    def load() -> str:
        return service.call("load_project", {"source": "x1", "discard_changes": True})

    refused = "refused: the logic changed while the X1 sent its project; load it again"
    with _while_asked(export, load) as results:
        service.call("edit_logic", {"operations": _RENAME})
    assert results == [refused]
    assert service.project is not None and service.project.unsaved_edits == 1
    # Another file opened meanwhile.
    export.release.clear()
    export.asked.clear()
    with _while_asked(export, load) as results:
        service.load(str(tmp_path / "home.gpa"), discard_changes=True)
    assert results == [refused]
    assert service.project.source == str(tmp_path / "home.gpa")


class _Log:
    def __init__(self) -> None:
        self.entries: list[str] = []

    def info(self, event: str, **values: object) -> None:
        self.entries.append(f"{event} {values}")

    warning = info


@pytest.mark.parametrize(
    "later",
    [
        [],
        [{"op": "delete_node", "page": "Kitchen", "node": "new"}],
        [
            {
                "op": "set_node",
                "page": "Kitchen",
                "node": "new",
                "values": {"Password": "other"},
            }
        ],
    ],
)
@pytest.mark.parametrize("values", [{}, {"Password": "sample given"}])
def test_an_added_node_shows_no_secret_of_the_node_it_copies(
    tmp_path: Path, later: list[dict[str, object]], values: dict[str, str]
) -> None:
    service = GiraX1Service()
    log = _Log()
    service.set_logger(log)  # pyright: ignore[reportArgumentType]
    service.load(str(write_gpa_with_secrets(tmp_path)))
    add = {"op": "add_node", "page": "Kitchen", "type": "NotGate", "ref": "new"}
    place = {"name": "New", "x": 1, "y": 1, "values": values}
    text = service.call("edit_logic", {"operations": [{**add, **place}, *later]})
    first = text.splitlines()[0]
    assert "Password=***, Url=http://***@cam/?token=***, LicenseKey=***" in first
    assert "ICSUri=https://cal/ical/me/private-***/basic.ics, Threshold=42" in first
    assert "sample" not in text
    assert "Password=***" in log.entries[-1]
    assert "sample" not in "".join(log.entries)
    # Only what is shown is masked, the project keeps the values.
    records = service.archive()
    nodes = [records.read(f"{path}.xml") for path in records.records("logicnodes")]
    assert any(b"sample one, two" in node for node in nodes)


def test_a_described_page_and_an_error_show_no_secret(tmp_path: Path) -> None:
    service = GiraX1Service()
    service.load(str(write_gpa_with_secrets(tmp_path)))
    text = service.call("describe_logic_page", {"page": "Kitchen"})
    assert "LicenseKey=***, ICSUri=https://cal/ical/me/private-***/basic.ics" in text
    assert "sample" not in text
    # A type the copy takes for a list of words: the error names those the project uses.
    change = {"op": "set_node", "page": "Kitchen", "node": GATE}
    with pytest.raises(GiraLogicError, match="LICENSE takes one of") as refused:
        service.call(
            "edit_logic",
            {"operations": [{**change, "values": {"LicenseKey": "other"}}]},
        )
    assert "sample" not in str(refused.value)
    for malformed in ({}, {"operations": None}, {"operations": ["x"]}):
        with pytest.raises(GiraLogicError):
            service.call("edit_logic", malformed)


@pytest.mark.parametrize("on_x1", ["", "sample-6"])
def test_the_x1_and_its_comparison_show_no_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, on_x1: str
) -> None:
    def cell(value: str) -> dict[str, str]:
        return {"value": value}

    rows = [("Password", on_x1), ("LicenseKey", on_x1), ("Threshold", "41")]
    content = [
        {
            "type": "panel",
            "title": "Kitchen",
            "children": [
                {"type": "title", "title": "Invert"},
                {
                    "type": "table",
                    "header": [cell("logic.input-name"), cell(""), cell("")],
                    "body": [
                        [cell(name), cell(value), cell("")] for name, value in rows
                    ],
                },
            ],
        }
    ]
    service = GiraX1Service()
    service.load(str(write_gpa_with_secrets(tmp_path)))
    monkeypatch.setattr(server, "_x1_content", lambda: content)
    compared = service.call("x1_logic_verify", {})
    assert "value differs: Invert.Threshold project='42' X1='41'" in compared
    assert "sample" not in compared
    # An empty one on the X1 is still told.
    assert ("value differs: Invert.LicenseKey (not shown)" in compared) is (not on_x1)
    for raw in (False, True):
        page = service.call("x1_logic_page", {"page": "Kitchen", "raw": raw})
        assert "LicenseKey" in page and "41" in page
        assert "sample" not in page


@pytest.mark.parametrize(
    "name",
    ["LicenseKey", "licence_key", "ApiKey", "AccessKey", "PrivateKey", "Kennwort"],
)
def test_names_the_copy_hides(name: str) -> None:
    tools()
    assert livepage.mask_value(name, "x") == "***"  # pyright: ignore[reportUnknownMemberType]
    assert livepage.mask_value("KeyCount", "3") == "3"  # pyright: ignore[reportUnknownMemberType]


def test_only_the_key_of_a_private_calendar_is_hidden() -> None:
    public = "https://cal/ical/me/public/basic.ics"
    private = "https://cal/ical/me/private-***/basic.ics"
    assert shown_value("ICSUri", public) == public
    assert shown_value("ICSUri", private.replace("***", "1a2b")) == private
    assert shown_value("ICSUri", private) == private
