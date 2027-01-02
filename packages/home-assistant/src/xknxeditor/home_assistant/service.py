"""The open project as the KNX project of Home Assistant's KNX integration.

Inside Home Assistant the integration talks to the editor over the host link
(:mod:`xknxeditor.home_assistant.host_link`). It reports the state of the KNX integration and the project
that integration holds; the editor sends the open project to it in xknxproject's format, so the
KNX integration's group monitor, project view, address pickers and entity suggestions know it as
they know an uploaded project.

A project is *linked* when the KNX integration holds it (same GUID, sent by this editor). A linked
project is sent again a little after each change when automatic updates are on (the default).
Linking is the user's choice: an unlinked project is only sent when the user asks.

So is replacing a newer version by an older copy of the same project. The age of a project is its
"Last Modified": every edit, undo and redo sets it anew in the project's file, and nothing sets it
back. The project is sent with it, and the KNX integration reports it with the project it holds.
"""

from __future__ import annotations

import base64
import contextlib
import secrets
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from xknx.telegram.apci import GroupValueRead, GroupValueWrite

from xknxeditor.app.integrations import Integration
from xknxeditor.app.local_time import parse_stamp
from xknxeditor.app.plugins.project.project_model import BuiltProjectModel
from xknxeditor.app.plugins.project.service import SuggestedGroupAddresses
from xknxeditor.app.settings import load_settings, save_settings
from xknxeditor.home_assistant.areas import (
    AreaRow,
    by_id,
    compare,
    plan_spaces,
    renames_old_link,
    request,
)
from xknxeditor.home_assistant.entities import (
    EntityCandidate,
    FunctionWithoutEntity,
    addresses_differ,
    addresses_written,
    could_have_entity,
    entity_candidates,
    entity_request,
    existing_entities,
    functions_without_entity,
    main_address,
    suggestion_candidates,
)
from xknxeditor.home_assistant.imports import (
    HomeAssistantAddress,
    HomeAssistantSpace,
    addresses_to_add,
    addresses_to_assign,
    spaces_to_add,
)
from xknxeditor.home_assistant.messages import S
from xknxeditor.proj.core.space_rules import BUILDING, FLOOR, ROOM
from xknxeditor.proj.core.xknxproject_formats import (
    INSTALLED_VERSION,
    SUPPORTED_VERSIONS,
    adapt,
    major_minor,
)

if TYPE_CHECKING:
    from xknxeditor.app.plugins.base import Logger
    from xknxeditor.app.plugins.project.service import (
        BusInterfaceInfo,
        GroupAddressInfo,
        ProjectService,
    )
    from xknxeditor.home_assistant.host_link import HostLink
    from xknxeditor.proj.core.service import SpaceInfo

# The tool that sent a project, in the project's info (``created_by``).
CREATED_BY = "XKNX Editor"
# A change is sent when the project has not changed for this long.
DEBOUNCE_SECONDS = 2.0
# The telegrams Home Assistant recorded that a history asks for.
HISTORY_HOURS = 24
_SETTINGS = "home_assistant"


@dataclass(frozen=True)
class GroupAddressUsage:
    """What Home Assistant does with a group address."""

    # {kind ("entity", "expose", "time"), name, entity_id, platform, state, ui, disabled} each.
    users: tuple[dict[str, Any], ...] = ()
    # Home Assistant sends to it (an entity's command, an expose, the time server).
    sends: bool = False
    # The datapoint type Home Assistant's KNX devices use it with ("9.001"; None: unknown).
    dpt: str | None = None


class LinkState(StrEnum):
    # Not inside Home Assistant, or the integration is not connected.
    UNAVAILABLE = "unavailable"
    # Home Assistant's KNX integration is not set up or not loaded.
    KNX_MISSING = "knx_missing"
    # Home Assistant uses an xknxproject whose project data the editor cannot write.
    UNSUPPORTED = "unsupported"
    NO_PROJECT = "no_project"
    # The KNX integration holds no project, or another one.
    NOT_LINKED = "not_linked"
    # The KNX integration holds the open project as it was changed later (or it cannot be told):
    # the user decides whether this copy replaces it.
    OLDER_COPY = "older_copy"
    UP_TO_DATE = "up_to_date"
    # Changes not sent yet (waiting, or automatic updates are off).
    PENDING = "pending"
    BUILDING = "building"
    SENDING = "sending"
    FAILED = "failed"


def _usage(value: object) -> dict[int, GroupAddressUsage]:
    """The usage the integration reports: {raw address (as text): {users, sends, dpt}}."""
    if not isinstance(value, dict):
        return {}
    result: dict[int, GroupAddressUsage] = {}
    for key, entry in cast("dict[object, object]", value).items():
        if not isinstance(entry, dict):
            continue
        try:
            raw = int(str(key))
        except ValueError:
            continue
        if not 0 < raw <= 0xFFFF:
            continue
        data = cast("dict[str, Any]", entry)
        users: object = data.get("users")
        listed = cast("list[object]", users) if isinstance(users, list) else []
        result[raw] = GroupAddressUsage(
            users=tuple(
                cast("dict[str, Any]", u) for u in listed if isinstance(u, dict)
            ),
            sends=bool(data.get("sends")),
            dpt=str(dpt) if isinstance(dpt := data.get("dpt"), str) and dpt else None,
        )
    return result


def _time_server(value: object) -> dict[str, str | None] | None:
    """The time server's group addresses as the integration reports them."""
    if not isinstance(value, dict):
        return None
    served = cast("dict[str, object]", value)
    return {
        kind: address if isinstance(address := served.get(kind), str) else None
        for kind in ("time", "date", "datetime")
    }


def _texts(value: object) -> dict[str, str]:
    """{key: text} of a message; None (no error) becomes ""."""
    if not isinstance(value, dict):
        return {}
    return {
        str(k): "" if v is None else str(v)
        for k, v in cast("dict[object, object]", value).items()
    }


def _is_change_time(stamp: str) -> bool:
    """Whether the time a project was sent with is that of its last change. Earlier versions of
    the editor sent the time of sending ("+00:00" at the end; the project's times end with "Z")."""
    return stamp.endswith("Z")


def _is_older(opened: str, held: str) -> bool:
    """Whether a project last changed at ``opened`` ("": never) is older than the one held with
    the time ``held``, or may be, as the time does not tell."""
    if held in ("", opened):
        return False
    own, theirs = parse_stamp(opened), parse_stamp(held)
    if own is None or theirs is None:
        return True
    # A project changed after it was sent is no older copy; before, it can be the same one.
    return own < theirs if _is_change_time(held) else own <= theirs


def _count(value: object) -> int:
    """How many entities an answer names (a list, or an object by key)."""
    if isinstance(value, list | dict):
        return len(cast("list[object] | dict[object, object]", value))
    return 0


@dataclass(frozen=True)
class EntityRow:
    """A building function's entity and what Home Assistant has of it."""

    candidate: EntityCandidate
    # The area its room became (None: not linked, or directly on a floor).
    area_id: str | None
    # The entities of Home Assistant on the address it switches with.
    existing: tuple[str, ...]
    # Home Assistant's verdict: None not asked yet, "" it takes it, else why not.
    check: str | None
    # The entity created for it.
    created: str | None
    # The created entity has other group addresses than the function now.
    changed: bool = False
    # Every device on its group addresses has its links downloaded (an entity follows its
    # function only then: before, the devices still use the old addresses).
    downloaded: bool = True
    # What is not certain, so that nothing is done for it unless the user chooses it: whether the
    # created entity is that of this function ("link": the function's number, which the link is
    # kept by, can have been another function's when the project was read in), or whether the
    # area is that of its room ("area").
    unclear: Literal["link", "area"] | None = None

    @property
    def is_unclear(self) -> bool:
        """Whether anything is not certain: ``unclear``, or what its addresses are used for."""
        return self.unclear is not None or self.candidate.unclear_roles


@dataclass(frozen=True)
class OrphanEntity:
    """An entity created for a building function that the open project does not have by the number
    it had then."""

    key: str
    entity_id: str
    # The functions of the project (their paths) whose main address it writes to: it can still
    # be needed.
    functions: tuple[str, ...] = ()


type ModelWork = Callable[[threading.Event], BuiltProjectModel]
type BuildKey = tuple[tuple[int, int], tuple[int, str], int, str]


@dataclass(frozen=True)
class _ModelBuild:
    key: BuildKey
    cancel: threading.Event
    future: Future[BuiltProjectModel]
    started: float


def _capture(project: ProjectService) -> ModelWork | None:
    snapshot = project.capture_model_snapshot()
    return snapshot.build if snapshot is not None else None


def _start_worker(run: Callable[[], None]) -> None:
    threading.Thread(target=run, name="home-assistant-model", daemon=True).start()


class HomeAssistantService(Integration):
    """Keeps the KNX integration's project in step with the open, linked project (GUI thread)."""

    name = "home_assistant"
    label = "Home Assistant"

    def __init__(
        self,
        project: ProjectService,
        link: Callable[[], HostLink | None],
        *,
        capture: Callable[[ProjectService], ModelWork | None] = _capture,
        start_worker: Callable[[Callable[[], None]], None] = _start_worker,
        wake: Callable[[], None] = lambda: None,
        clock: Callable[[], float] = time.monotonic,
        persist: bool = True,
    ) -> None:
        self._project = project
        self._link = link
        self._capture = capture
        self._start_worker = start_worker
        self._wake = wake
        self._building: _ModelBuild | None = None
        self._wanted: int | None = None
        self._clock = clock
        self._persist = persist
        self._log: Logger | None = None
        settings = load_settings(_SETTINGS) if persist else {}
        self._auto_update = bool(settings.get("auto_update", True))
        # What the integration last reported.
        self._link_generation: int = -1
        self.home_assistant_version = ""
        # The xknxproject Home Assistant has installed (None: not known, e.g. an integration
        # that does not report it): the format the project is sent in.
        self.xknxproject_version: str | None = None
        self.knx_loaded = False
        # The KNX integration's project info (name, guid, tool_version, created_by,
        # last_modified), None when it holds none.
        self.knx_project: dict[str, Any] | None = None
        self._knx_known = False
        # (project generation, revision) last sent with success, and the one being sent.
        self._sent: tuple[int, int] | None = None
        self._sending: tuple[int, tuple[int, int]] | None = None
        # The time the project being sent has, and whether the integration reported it since.
        self._sending_as = ""
        self._sending_reported = False
        # The times the integration can report the project last sent with: with another one, it
        # holds a version of another editor.
        self._sent_as: frozenset[str] = frozenset()
        self._next_id = 0
        # When the project last changed (a change waits DEBOUNCE_SECONDS), and as which state.
        self._seen: tuple[int, int] | None = None
        self._changed_at = 0.0
        self.error: str | None = None
        # The questions the user answered with Not Now (this session), see question.
        self._declined: set[tuple[str, ...]] = set()
        # The open project (its generation) and when it was last changed before it was opened.
        self._opened: tuple[int, str] | None = None
        # Whether the open project (its generation) is an older copy of the one held with a time.
        # Kept: an edit makes an older copy no newer version, and the user's yes stays one.
        self._older: dict[tuple[int, str], bool] = {}
        # The KNX integration's connection to the bus: {type, host, port}, None when unknown.
        self.connection: dict[str, Any] | None = None
        # What Home Assistant does with each group address (raw): who uses it ("users": entities,
        # exposes, the time server) and whether Home Assistant sends to it ("sends").
        self.usage: dict[int, GroupAddressUsage] = {}
        # The usage it was worked out from, and the result of uses().
        self._uses: tuple[object, frozenset[int]] = (None, frozenset())
        # Takes a telegram of Home Assistant's connection, and whether it goes to the Group
        # Monitor's log (False: only its latest value). Set by the app.
        self.on_telegram: Callable[[dict[str, Any], bool], None] | None = None
        # Takes the telegrams of a history asked for with request_history, oldest first.
        self.on_history: Callable[[list[dict[str, Any]]], None] | None = None
        self._history_request: int | None = None
        self.history_error: str | None = None
        # Home Assistant's floors and areas and the spaces linked to them ({floors, areas,
        # links}), None until the integration reports them.
        self.home_assistant_areas: dict[str, Any] | None = None
        self._areas_request: int | None = None
        self._areas_sent_twice = 0
        # The outcome of the last apply_areas: an error, or None.
        self.areas_error: str | None = None
        # Told how many floors and areas an apply_areas created, linked or renamed.
        self.on_areas_applied: Callable[[int], None] | None = None
        # Home Assistant's verdict on each entity candidate by key ("": it takes it, else why
        # not), the candidates last sent to be checked, and the open request.
        self.entity_checks: dict[str, str] = {}
        self._checked: list[dict[str, Any]] | None = None
        self._check_request: int | None = None
        # Why the last check gave no verdicts (None: it did, or none was asked for).
        self.entity_check_error: str | None = None
        # The entities created for candidates, by their key (the integration remembers them).
        self.entity_links: dict[str, str] = {}
        self._create_request: int | None = None
        # The outcome of the last create_entities: why some were not created ({key: error}).
        self.entity_errors: dict[str, str] = {}
        # Told how many entities a create_entities created.
        self.on_entities_created: Callable[[int], None] | None = None
        # The ``knx`` part of the stored configuration of each created entity, by entity id.
        self.entity_configs: dict[str, dict[str, Any] | None] = {}
        # Whether the KNX integration suggests entities for the building functions of its
        # project; its suggestions by function id (project data) and its hints about them, for
        # the project it held then ((GUID, last change), see _held); the open request, and what
        # it failed with.
        self.function_suggestions_supported = False
        self.function_suggestions: dict[str, dict[str, Any]] | None = None
        self.function_suggestion_hints: dict[str, Any] = {}
        self._suggested_for: tuple[str, str] | None = None
        self._suggestion_request: tuple[int, tuple[str, str]] | None = None
        self.suggestions_error: str | None = None
        # Where the KNX integration's time server sends to ({time, date, datetime}: a printed
        # address or None), and why the editor's keys cannot be its (None: they can).
        self.time_server: dict[str, str | None] | None = None
        self.keyring_refused: str | None = None
        # The last suggestion for each tunnel (by ref id), with what it was made from.
        self._suggested: dict[
            str,
            tuple[
                BusInterfaceInfo,
                dict[int, GroupAddressUsage],
                list[GroupAddressInfo],
                SuggestedGroupAddresses,
            ],
        ] = {}
        # Requests answered by a result, by id: what takes the answer.
        self._requests: dict[int, Callable[[dict[str, Any]], None]] = {}
        # The outcome of the last of them: why it failed (None: it did not).
        self.request_error: str | None = None
        # Told what a request did (a text for the user) once it is answered.
        self.on_done: Callable[[str], None] | None = None

    def set_logger(self, log: Logger) -> None:
        self._log = log

    # --- settings ---

    @property
    def auto_update(self) -> bool:
        """Whether a linked project is sent again after each change."""
        return self._auto_update

    def set_auto_update(self, enabled: bool) -> None:
        self._auto_update = enabled
        if self._persist:
            save_settings(_SETTINGS, {"auto_update": enabled})

    # --- state ---

    @property
    def connected(self) -> bool:
        link = self._link()
        return link is not None and link.connected and self._knx_known

    @property
    def link_generation(self) -> int:
        """Another number once the integration's connection was lost or replaced: a request
        sent before is never answered then."""
        return self._link_generation

    def project_guid(self) -> str | None:
        """The identity of the open project in the KNX integration (its GUID, else its id)."""
        meta = self._project.get_project_metadata()
        if meta is None:
            return None
        return meta.guid or meta.id

    def project_name(self) -> str:
        meta = self._project.get_project_metadata()
        return meta.name if meta is not None else ""

    @property
    def linked(self) -> bool:
        """Whether the KNX integration holds the open project, sent by this editor."""
        guid = self.project_guid()
        held = self.knx_project
        return (
            guid is not None
            and held is not None
            and held.get("guid") == guid
            and held.get("created_by") == CREATED_BY
        )

    @property
    def opened_last_modified(self) -> str | None:
        """When the open project was last changed before it was opened ("": never); None while
        no project is open, or it is busy and not read yet."""
        generation = self._project.generation
        if self._opened is None or self._opened[0] != generation:
            if not self._project.is_open:
                return None
            meta = self._project.get_project_metadata()
            if meta is None:
                return None
            self._opened = (generation, meta.last_modified)
        return self._opened[1]

    @property
    def held_last_modified(self) -> str:
        """The time the KNX integration's project came with ("": none)."""
        value = (self.knx_project or {}).get("last_modified")
        return "" if value is None else str(value)

    @property
    def older_copy(self) -> bool:
        """Whether the KNX integration holds a newer version of the open project, or may hold
        one (see older_for_certain), and the user has not chosen to replace it."""
        if not self.linked:
            return False
        opened, held = self.opened_last_modified, self.held_last_modified
        if opened is None:
            return True  # not sent before it is known
        key = (self._project.generation, held)
        if key not in self._older:
            self._older[key] = _is_older(opened, held)
        return self._older[key]

    @property
    def older_for_certain(self) -> bool:
        """Whether both times tell the last change; False for a project an earlier version of
        the editor sent."""
        return (
            _is_change_time(self.held_last_modified)
            and parse_stamp(self.held_last_modified) is not None
        )

    def _key(self) -> tuple[int, int]:
        return (self._project.generation, self._project.revision)

    @property
    def xknxproject_format(self) -> str | None:
        """The format (an xknxproject major.minor) the project is sent in: that of Home
        Assistant's xknxproject, the editor's own when it is not known; None when the editor
        cannot write data for Home Assistant's version."""
        target = major_minor(self.xknxproject_version or INSTALLED_VERSION)
        return target if target in SUPPORTED_VERSIONS else None

    def project_format(self) -> tuple[str, str] | None:
        target = self.xknxproject_format
        if target is None:
            return None
        return target, self.xknxproject_version or INSTALLED_VERSION

    @property
    def xknxproject_supported(self) -> bool:
        """Whether the editor can write project data for Home Assistant's xknxproject."""
        return self.xknxproject_format is not None

    def unsupported_text(self) -> str | None:
        """Why the project cannot be sent to Home Assistant (its xknxproject is one the editor
        cannot write data for), None when it can."""
        if self.xknxproject_supported:
            return None
        return S.DETAIL_UNSUPPORTED.format(version=self.xknxproject_version or "?")

    def adapted(self, model: Mapping[str, Any]) -> dict[str, Any] | None:
        """Choose the format and version stamp for the linked integration."""
        destination = self.project_format()
        if destination is None:
            return None
        return adapt(model, *destination)

    @property
    def state(self) -> LinkState:
        if not self.connected:
            return LinkState.UNAVAILABLE
        if not self.knx_loaded:
            return LinkState.KNX_MISSING
        if not self.xknxproject_supported:
            return LinkState.UNSUPPORTED
        if not self._project.is_open:
            return LinkState.NO_PROJECT
        if self._sending is not None:
            return LinkState.SENDING
        if self._wanted == self._project.generation:
            return LinkState.BUILDING
        if self.error is not None:
            return LinkState.FAILED
        if not self.linked:
            return LinkState.NOT_LINKED
        if self._sent != self._key() or self.held_last_modified not in self._sent_as:
            return LinkState.OLDER_COPY if self.older_copy else LinkState.PENDING
        return LinkState.UP_TO_DATE

    @property
    def question(self) -> tuple[str, ...] | None:
        """What the user has to decide about the open project, answered or not: whether to use it
        in Home Assistant, as the KNX integration does not hold it, or whether it replaces a
        newer version. None: nothing (also for an untitled project not linked yet: it is only
        used when the user chooses it). Another project or version is another question."""
        guid = self.project_guid()
        state = self.state
        if guid is None:
            return None
        if state is LinkState.NOT_LINKED:
            return None if self._project.is_untitled else (guid,)
        opened = self.opened_last_modified
        if state is LinkState.OLDER_COPY and opened is not None:
            return (guid, self.held_last_modified, opened)
        return None

    def wants_question(self) -> bool:
        """Whether to ask the user the question there is: it was not declined in this session."""
        question = self.question
        return question is not None and question not in self._declined

    def decline(self) -> None:
        """Not now: do not ask the question again in this session."""
        if (question := self.question) is not None:
            self._declined.add(question)

    # --- actions ---

    def _can_send(self) -> bool:
        return (
            self.connected
            and self.knx_loaded
            and self.xknxproject_supported
            and self._project.is_open
            and not self._project.loading
        )

    def send_now(self) -> bool:
        """Queue the open project for building and sending to the linked integration. This is the
        user's decision: an older copy replaces the version the integration holds now."""
        if (
            not self._can_send()
            or self._sending is not None
            or self._wanted is not None
        ):
            return False
        self._wanted = self._project.generation
        self._older[self._wanted, self.held_last_modified] = False
        return self._send()

    def cancel_build(self) -> None:
        """Request cancellation from the owner of the closing project, on either thread."""
        if (job := self._building) is not None:
            job.cancel.set()

    def _build_key(self, link: HostLink) -> BuildKey:
        return (
            self._key(),
            self._project.model_catalog_stamp,
            link.generation,
            self.xknxproject_version or INSTALLED_VERSION,
        )

    def _send(self) -> bool:
        """Capture a build request on the UI thread and hand it to a single worker."""
        if self._building is not None:
            return True
        link = self._link()
        if link is None or not self._can_send():
            return False
        try:
            lock = self._project.io_lock
            if not lock.acquire(blocking=False):
                return True
            try:
                key = self._build_key(link)
                work = self._capture(self._project)
            finally:
                lock.release()
            if work is None:
                self._wanted = None
                return False
            target = self.xknxproject_format
            assert target is not None
            job = _ModelBuild(key, threading.Event(), Future(), self._clock())
            self._building = job
            self.error = None

            def run() -> None:
                try:
                    built = work(job.cancel)
                    model = adapt(built.data, target, job.key[3])
                    job.future.set_result(BuiltProjectModel(model, built.export_cache))
                except BaseException as exc:
                    job.future.set_exception(exc)
                finally:
                    self._wake()

            self._start_worker(run)
        except Exception as exc:
            self._building = None
            self._wanted = None
            self._build_failed(exc)
            return False
        return self._finish_build(link) if job.future.done() else True

    def _build_failed(self, exc: BaseException) -> None:
        self.error = str(exc) or type(exc).__name__
        if self._log is not None:
            self._log.error("project for Home Assistant not built", error=self.error)

    def _finish_build(self, link: HostLink) -> bool:
        """Only publish a result for the captured project, catalog and destination format."""
        lock = self._project.io_lock
        if not lock.acquire(blocking=False):
            return False
        try:
            return self._publish_build(link)
        finally:
            lock.release()

    def _publish_build(self, link: HostLink) -> bool:
        job = self._building
        assert job is not None
        self._building = None
        if (
            job.cancel.is_set()
            or self._wanted != self._project.generation
            or not self._can_send()
            or job.key != self._build_key(link)
        ):
            return False
        self._wanted = None
        if self.older_copy:
            # The integration got a newer version meanwhile: the user decides.
            return False
        try:
            built = job.future.result()
        except BaseException as exc:
            self._build_failed(exc)
            return False
        self._project.store_model_export_cache(built.export_cache)
        model = built.data
        key = job.key[0]
        started = job.started
        self._next_id += 1
        if not link.send(
            {"type": "set_project", "id": self._next_id, "project": model}
        ):
            return False
        self._sending = (self._next_id, key)
        # What the integration holds then is this version, whatever the clock said.
        self._sending_as = str(model["info"].get("last_modified") or "")
        self._sending_reported = False
        self._older[key[0], self._sending_as] = False
        self.error = None
        if self._log is not None:
            self._log.info(
                "project sent to Home Assistant",
                group_addresses=len(model.get("group_addresses", {})),
                devices=len(model.get("devices", {})),
                seconds=round(self._clock() - started, 3),
            )
        return True

    def area_rows(self) -> list[AreaRow]:
        """The open project's floors and areas, and what each is in Home Assistant now."""
        guid = self.project_guid()
        if guid is None:
            return []
        planned = plan_spaces(self._project.get_space_tree(), guid)
        return compare(planned, self.home_assistant_areas)

    @property
    def areas_applying(self) -> bool:
        return self._areas_request is not None

    def apply_areas(
        self, rows: list[AreaRow], targets: dict[str, str] | None = None
    ) -> bool:
        """Create, link or rename the floors and areas of ``rows`` in Home Assistant (those of
        ``targets``, by key, are linked to the floor or area given there as it is); False
        without a connection, without rows or while an earlier request is open. A project with
        floors or rooms that have no lasting number yet (one of an earlier version of the editor)
        gets them first."""
        link = self._link()
        if (
            link is None
            or not self.connected
            or not rows
            or self._areas_request is not None
        ):
            return False
        if any(row.planned.key == row.planned.old_key for row in rows):
            self._project.give_missing_puids()
            spaces = {row.planned.space_id for row in rows}
            rows = [row for row in self.area_rows() if row.planned.space_id in spaces]
        self._next_id += 1
        message = {"type": "apply_areas", "id": self._next_id, **request(rows, targets)}
        if not link.send(message):
            return False
        self._areas_request = self._next_id
        # Home Assistant counts these twice: linked, then renamed.
        self._areas_sent_twice = sum(map(renames_old_link, rows))
        self.areas_error = None
        return True

    # --- from Home Assistant: floors and areas, group addresses ---

    def spaces_to_add(self) -> list[HomeAssistantSpace]:
        """Home Assistant's floors and areas the open project has no space for."""
        guid = self.project_guid()
        if guid is None or self.home_assistant_areas is None:
            return []
        planned = plan_spaces(self._project.get_space_tree(), guid)
        return spaces_to_add(planned, self.home_assistant_areas)

    def buildings(self) -> list[SpaceInfo]:
        """The project's buildings (where floors and rooms from Home Assistant go)."""
        return [s for s in self._project.get_space_tree() if s.space_type == BUILDING]

    def add_spaces(
        self, spaces: Sequence[HomeAssistantSpace], building_id: int | None = None
    ) -> int:
        """Add Home Assistant's floors (``spaces``) as floors of the building ``building_id``
        (None: the first one; a new one named like Home Assistant's home when there is none)
        and its areas as rooms on their floors (on no floor, or one only linked to a floor of
        another name here and unclear: in the building), one undo step;
        then link them to the floors and areas they were made from. Returns how many spaces
        were added: none without a connection or while apply_areas waits for its answer, as they
        could not be linked then."""
        guid = self.project_guid()
        if (
            guid is None
            or not spaces
            or not self.connected
            or self._areas_request is not None
        ):
            return 0
        tree = self._project.get_space_tree()
        rows = self.area_rows()
        planned = [row.planned for row in rows]
        state = self.home_assistant_areas or {}
        # The project's floors by Home Assistant's floor: linked, or of the same name. An
        # unclear link can be that of another space.
        floor_spaces: dict[str, int] = {}
        for row in rows:
            if (
                row.planned.kind == "floor"
                and row.linked_id is not None
                and row.unclear is None
            ):
                floor_spaces.setdefault(row.linked_id, row.planned.space_id)
        by_name = {p.name.casefold(): p.space_id for p in planned if p.kind == "floor"}
        for ha_id, floor in by_id(state.get("floors"), "floor_id").items():
            if (sid := by_name.get(str(floor.get("name", "")).casefold())) is not None:
                floor_spaces.setdefault(ha_id, sid)
        # The floor or area of Home Assistant by the space made from it.
        made: dict[int, str] = {}
        with self._project.one_undo_step(S.UNDO_ADD_SPACES):
            if building_id is None:
                buildings = [s.id for s in tree if s.space_type == BUILDING]
                building_id = buildings[0] if buildings else None
            if building_id is None:
                home = state.get("location_name")
                building_id = self._project.create_space(
                    None, BUILDING, str(home) if home else S.DEFAULT_BUILDING
                )
            if building_id is None:
                return 0
            for space in spaces:
                if space.kind != "floor":
                    continue
                sid = self._project.create_space(building_id, FLOOR, space.name)
                if sid is None:
                    continue
                if space.level is not None:
                    self._project.set_space_number(sid, str(space.level))
                floor_spaces[space.ha_id] = sid
                made[sid] = space.ha_id
            for space in spaces:
                if space.kind != "area":
                    continue
                parent = floor_spaces.get(space.floor_id or "", building_id)
                sid = self._project.create_space(parent, ROOM, space.name)
                if sid is not None:
                    made[sid] = space.ha_id
        rows = [row for row in self.area_rows() if row.planned.space_id in made]
        self.apply_areas(
            rows, {row.planned.key: made[row.planned.space_id] for row in rows}
        )
        return len(made)

    def addresses_to_add(self) -> list[HomeAssistantAddress]:
        """The group addresses Home Assistant uses that the open project does not have."""
        if not self._project.is_open:
            return []
        known = {ga.raw for ga in self._project.group_addresses}
        return addresses_to_add(self.usage, known)

    def add_group_addresses(self, addresses: Sequence[HomeAssistantAddress]) -> int:
        """Add ``addresses`` to the project with their names and datapoint types, one undo step;
        returns how many were added."""
        if not self._project.is_open or not addresses:
            return 0
        added = 0
        with self._project.one_undo_step(S.UNDO_ADD_GROUP_ADDRESSES):
            for address in addresses:
                ga_id = self._project.create_group_address_value(
                    address.raw, address.name
                )
                if ga_id is None:
                    continue
                added += 1
                # A type the project cannot take: the address is added without one.
                if address.dpt:
                    with contextlib.suppress(ValueError):
                        self._project.set_group_address_dpt(ga_id, address.dpt)
        return added

    def addresses_for_tunnel(
        self, interface: BusInterfaceInfo
    ) -> SuggestedGroupAddresses | None:
        """The group addresses Home Assistant uses that are not assigned to the tunnel
        ``interface`` of the open project yet; None for another bus interface, and while Home
        Assistant has not told of any it uses. The Device panel asks this every frame."""
        if interface.access != "Tunneling" or not self.connected or not self.usage:
            return None
        project = self._project.group_addresses
        kept = self._suggested.get(interface.ref_id)
        if (
            kept is None
            or kept[0] is not interface
            or kept[1] is not self.usage
            or kept[2] is not project
        ):
            suggested = SuggestedGroupAddresses(
                addresses_to_assign(self.usage, project, interface.group_addresses),
                len(self.usage.keys() - {ga.raw for ga in project}),
            )
            kept = (interface, self.usage, project, suggested)
            self._suggested[interface.ref_id] = kept
        return kept[3]

    def _lookup(self, group_address_id: int) -> tuple[str | None, int] | None:
        ga = self._project.get_group_address(group_address_id)
        return (ga.datapoint_type, ga.raw) if ga is not None else None

    # --- the KNX integration's suggestions for building functions ---

    def _held(self) -> tuple[str, str] | None:
        """The state of the open project the KNX integration holds (its GUID and when it was
        last changed), None when it holds another or none."""
        if not self.linked or self.knx_project is None:
            return None
        return (
            str(self.knx_project.get("guid")),
            str(self.knx_project.get("last_modified") or ""),
        )

    @property
    def uses_function_suggestions(self) -> bool:
        """Whether the candidates for building functions are the KNX integration's suggestions
        (it has them, and they are of the open project it holds); else the editor's own."""
        held = self._held()
        return (
            self.function_suggestions_supported
            and self.function_suggestions is not None
            and held is not None
            and held == self._suggested_for
        )

    def _ask_for_suggestions(self) -> None:
        """Ask the KNX integration for its suggestions once for each state of the open project
        it holds."""
        link = self._link()
        held = self._held()
        if (
            link is None
            or held is None
            or not self.connected
            or not self.knx_loaded
            or not self.function_suggestions_supported
            or self._suggestion_request is not None
            or held == self._suggested_for
        ):
            return
        self._next_id += 1
        if link.send({"type": "function_suggestions", "id": self._next_id}):
            self._suggestion_request = (self._next_id, held)

    def _take_suggestions(self, message: dict[str, Any], held: tuple[str, str]) -> None:
        self._suggestion_request = None
        self._suggested_for = held
        suggestions = message.get("suggestions")
        if (error := message.get("error")) is not None or not isinstance(
            suggestions, list
        ):
            # The editor's own candidates then, until the project changes.
            self.function_suggestions = None
            self.suggestions_error = str(error or "no suggestions")
            if self._log is not None:
                self._log.warning(
                    "Home Assistant's function suggestions not read",
                    error=self.suggestions_error,
                )
            return
        self.suggestions_error = None
        found: dict[str, dict[str, Any]] = {}
        for suggestion in cast("list[object]", suggestions):
            if not isinstance(suggestion, dict):
                continue
            entry = cast("dict[str, Any]", suggestion)
            # "fn_<function id>"
            function_id = str(entry.get("id", "")).removeprefix("fn_")
            found.setdefault(function_id, entry)
        self.function_suggestions = found
        hints = message.get("hints")
        self.function_suggestion_hints = (
            cast("dict[str, Any]", hints) if isinstance(hints, dict) else {}
        )

    def entity_rows(self) -> list[EntityRow]:
        """The entities the open project's building functions become, with their area, the
        entities of Home Assistant on their address, and Home Assistant's verdict: as the KNX
        integration suggests them while it holds the open project and has suggestions for
        building functions, else by the editor's own mapping (also for a function the KNX
        integration suggests nothing for, so an entity created for it stays linked)."""
        guid = self.project_guid()
        if guid is None:
            return []
        tree = self._project.get_space_tree()
        told = self._project.told_function_roles()
        own_candidates = entity_candidates(tree, guid, self._lookup, told)
        if self.uses_function_suggestions and self.function_suggestions is not None:
            addresses = {
                ga.address: (ga.raw, ga.id) for ga in self._project.group_addresses
            }
            own = {c.function_id: c for c in own_candidates}
            candidates = suggestion_candidates(
                tree, guid, self.function_suggestions, addresses, own
            )
        else:
            candidates = own_candidates
        # The spaces with an area there is: one on a floor itself has none (its link is that of
        # the floor).
        area_rows = {
            row.planned.space_id: row
            for row in compare(plan_spaces(tree, guid), self.home_assistant_areas)
            if row.planned.kind == "area" and row.linked_id is not None
        }
        users = {raw: usage.users for raw, usage in self.usage.items()}
        mains = Counter(main_address(c) for c in candidates)
        return [
            self._entity_row(
                c,
                area.linked_id if area is not None else None,
                users,
                area_unclear=area is not None and area.unclear == "link",
                main_shared=mains[main_address(c)] > 1,
            )
            for c in candidates
            for area in (area_rows.get(c.space_id),)
        ]

    def functions_without_entity(
        self, rows: list[EntityRow]
    ) -> list[FunctionWithoutEntity]:
        """The building functions of the open project that are none of ``rows`` (all of
        :meth:`entity_rows`)."""
        guid = self.project_guid()
        if guid is None:
            return []
        return functions_without_entity(
            self._project.get_space_tree(),
            guid,
            self._lookup,
            [row.candidate for row in rows],
            self._project.told_function_roles(),
        )

    def _entity_row(
        self,
        candidate: EntityCandidate,
        area_id: str | None,
        users: dict[int, tuple[dict[str, Any], ...]],
        *,
        area_unclear: bool,
        main_shared: bool,
    ) -> EntityRow:
        """``area_unclear``: the area may be that of another room. ``main_shared``: another
        function has the same main address."""
        created = self.entity_links.get(candidate.key)
        config = self.entity_configs.get(created) if created is not None else None
        changed = addresses_differ(candidate.knx, config)
        unclear: Literal["link", "area"] | None = None
        if created is None:
            unclear = "area" if area_unclear else None
        elif changed and (
            main_shared
            or main_address(candidate) not in addresses_written(config or {})
        ):
            # With the function's main address, which no other function has, it is its entity.
            unclear = "link"
        return EntityRow(
            candidate=candidate,
            area_id=area_id,
            # Its own entity uses the address too: not another one.
            existing=tuple(
                e for e in existing_entities(candidate, users) if e != created
            ),
            check=self.entity_checks.get(candidate.key),
            created=created,
            changed=changed,
            downloaded=not changed or self.downloaded(candidate.group_address_ids),
            unclear=unclear,
        )

    def check_entities(self, rows: list[EntityRow]) -> None:
        """Ask Home Assistant whether it takes the candidates of ``rows``, unless they were
        asked for as they are (also when that failed: see check_entities_again)."""
        link = self._link()
        requests = [entity_request(r.candidate, r.area_id) for r in rows]
        if (
            link is None
            or not self.connected
            or requests == self._checked
            or self._check_request is not None
        ):
            return
        self._next_id += 1
        if link.send(
            {"type": "check_entities", "id": self._next_id, "entities": requests}
        ):
            self._check_request = self._next_id
            self._checked = requests
            self.entity_check_error = None

    def check_entities_again(self) -> None:
        """Let the next check_entities ask again after a check that failed."""
        if self.entity_check_error is not None:
            self.entity_check_error = None
            self._checked = None

    @property
    def entities_checking(self) -> bool:
        return self._check_request is not None

    def entities_checked(self, rows: list[EntityRow]) -> bool:
        """Whether Home Assistant's verdicts are those on the candidates of ``rows`` as they
        are (not on earlier ones)."""
        return (
            self._check_request is None
            and self._checked == [entity_request(r.candidate, r.area_id) for r in rows]
            and all(r.check is not None for r in rows)
        )

    @property
    def function_suggestions_pending(self) -> bool:
        """Whether the KNX integration's suggestions for building functions are asked for."""
        return self._suggestion_request is not None

    @property
    def entities_creating(self) -> bool:
        return self._create_request is not None

    def create_entities(self, rows: list[EntityRow]) -> bool:
        """Create the entities of ``rows`` in Home Assistant; False without a connection,
        without rows or while an earlier request is open."""
        link = self._link()
        if (
            link is None
            or not self.connected
            or not rows
            or self._create_request is not None
        ):
            return False
        self._next_id += 1
        entities = [entity_request(r.candidate, r.area_id) for r in rows]
        if not link.send(
            {"type": "create_entities", "id": self._next_id, "entities": entities}
        ):
            return False
        self._create_request = self._next_id
        self.entity_errors = {}
        return True

    # --- Home Assistant's connection ---

    @property
    def can_send_group(self) -> bool:
        """Whether a group telegram can go through the KNX integration's connection."""
        return self.connected and self.knx_loaded

    def send_group(self, address: str, apci: GroupValueWrite | GroupValueRead) -> bool:
        """Send a group read or write over the KNX integration's connection (its services
        knx.send and knx.read); False when it cannot."""
        link = self._link()
        if link is None or not self.can_send_group:
            return False
        message: dict[str, Any] = {"type": "group_send", "address": address}
        if isinstance(apci, GroupValueRead):
            message["read"] = True
        else:
            value = apci.value.value
            message["payload"] = value if isinstance(value, int) else list(value)
        return link.send(message)

    def connection_target(self) -> tuple[str, str] | None:
        """How to reach the bus as the KNX integration does, (transport, address: the gateway
        or the multicast group), for the editor's own connection; None for one the editor
        cannot take over (a secure one, or one found automatically)."""
        connection = self.connection or {}
        transport = connection.get("transport")
        host = connection.get("host")
        if transport not in ("tunneling", "tunneling_tcp", "routing") or not host:
            return None
        return str(transport), str(host)

    # --- follow-ups: entities, time server, keys ---

    @property
    def requesting(self) -> bool:
        """Whether a request of the follow-ups is waiting for its answer."""
        return bool(self._requests)

    def _ask(
        self, message: dict[str, Any], done: Callable[[dict[str, Any]], str]
    ) -> bool:
        """Send a request; ``done`` turns its answer into the text the user is told."""
        link = self._link()
        if link is None or not self.connected:
            return False
        self._next_id += 1
        if not link.send({**message, "id": self._next_id}):
            return False
        self.request_error = None

        def take(answer: dict[str, Any]) -> None:
            if (error := answer.get("error")) is not None:
                self.request_error = str(error)
                return
            errors = _texts(answer.get("errors"))
            if errors:
                self.request_error = "; ".join(errors.values())
            if self.on_done is not None:
                self.on_done(done(answer))

        self._requests[self._next_id] = take
        return True

    def downloaded(self, group_address_ids: tuple[int, ...]) -> bool:
        """Whether every device linked to these group addresses has its links downloaded."""
        wanted = set(group_address_ids)
        devices = {
            link.device_id
            for link in self._project.device_links()
            if link.group_address_id in wanted
        }
        for device_id in devices:
            info = self._project.get_device_info(device_id)
            if info is None or not info.communication_part_loaded:
                return False
        return True

    def orphans(self) -> list[OrphanEntity]:
        """The entities created for building functions the open project no longer has (or that
        no longer make one; one that only became unclear, or has the addresses for it, still
        counts). A project that was read in again has its functions with other numbers, so some
        can still be needed."""
        guid = self.project_guid()
        if guid is None:
            return []
        candidates = [row.candidate for row in self.entity_rows()]
        current = {candidate.key for candidate in candidates} | could_have_entity(
            self._project.get_space_tree(), guid, self._lookup
        )
        prefix = f"{guid}:function:"
        found: list[OrphanEntity] = []
        for key, entity_id in sorted(self.entity_links.items()):
            if not key.startswith(prefix) or key in current:
                continue
            written = addresses_written(self.entity_configs.get(entity_id) or {})
            paths = tuple(c.path for c in candidates if main_address(c) in written)
            found.append(OrphanEntity(key, entity_id, paths))
        return found

    def update_entities(self, rows: list[EntityRow]) -> bool:
        """Give the created entities of ``rows`` their functions' group addresses."""
        entities = [{"key": r.candidate.key, "knx": r.candidate.knx} for r in rows]
        return bool(entities) and self._ask(
            {"type": "update_entities", "entities": entities},
            lambda answer: S.DONE_UPDATED.format(count=_count(answer.get("updated"))),
        )

    def remove_entities(self, keys: list[str]) -> bool:
        """Remove the entities of these keys (their functions are gone) from Home Assistant."""
        return bool(keys) and self._ask(
            {"type": "delete_entities", "keys": keys},
            lambda answer: S.DONE_REMOVED.format(count=_count(answer.get("removed"))),
        )

    def set_time_server(self, addresses: dict[str, str | None]) -> bool:
        """Let the KNX integration's time server send to these group addresses."""
        return self._ask(
            {"type": "set_time_server", "addresses": addresses},
            lambda _answer: S.DONE_TIME_SERVER,
        )

    def send_keys(self) -> bool:
        """Make the project's keys (its Data Secure group keys) the KNX integration's keyring,
        under a new random password."""
        if self.keyring_refused is not None or not self._project.is_open:
            return False
        password = secrets.token_urlsafe(24)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "project.knxkeys"
            try:
                self._project.export_keyring(path, password)
            except Exception as exc:
                self.request_error = str(exc) or type(exc).__name__
                return False
            keyring = base64.b64encode(path.read_bytes()).decode("ascii")
        return self._ask(
            {"type": "set_keyring", "keyring": keyring, "password": password},
            lambda _answer: S.DONE_KEYS,
        )

    def senders(self) -> frozenset[int]:
        """The group addresses (raw) Home Assistant sends to."""
        return frozenset(raw for raw, usage in self.usage.items() if usage.sends)

    def uses(self) -> frozenset[int]:
        """The group addresses (raw) Home Assistant uses: the same set until it tells of others.
        A view asks this every frame."""
        if self._uses[0] is not self.usage:
            used = (raw for raw, use in self.usage.items() if use.users or use.sends)
            self._uses = (self.usage, frozenset(used))
        return self._uses[1]

    @property
    def history_loading(self) -> bool:
        return self._history_request is not None

    def request_history(self, hours: int = HISTORY_HOURS) -> bool:
        """Ask for the telegrams Home Assistant recorded in the last ``hours`` hours (they come
        to on_history); False without a connection or while one is asked for."""
        link = self._link()
        if link is None or not self.connected or self._history_request is not None:
            return False
        self._next_id += 1
        request = {"type": "telegram_history", "id": self._next_id, "hours": hours}
        if not link.send(request):
            return False
        self._history_request = self._next_id
        self.history_error = None
        return True

    def _forget_connection(self) -> None:
        """Nothing the integration reported, and no request or error of the connection to it,
        outlives the connection."""
        self.home_assistant_version = ""
        self.xknxproject_version = None
        self._knx_known = False
        self.knx_loaded = False
        self.knx_project = None
        self.connection = None
        self.cancel_build()
        self._wanted = None
        self._sending = None
        self._sent = None
        self.error = None
        self.usage = {}
        self._history_request = None
        self.history_error = None
        self.home_assistant_areas = None
        self._areas_request = None
        self.areas_error = None
        self.entity_checks = {}
        self._checked = None
        self._check_request = None
        self.entity_check_error = None
        self.entity_links = {}
        self._create_request = None
        self.entity_errors = {}
        self.entity_configs = {}
        self.time_server = None
        self.keyring_refused = None
        self._requests = {}
        self.request_error = None
        self.function_suggestions_supported = False
        self.function_suggestions = None
        self.function_suggestion_hints = {}
        self._suggested_for = None
        self._suggestion_request = None
        self.suggestions_error = None

    def poll(self) -> None:
        """Handle the integration's messages and send a changed, linked project (each frame)."""
        # Noted before the first edit.
        _ = self.opened_last_modified
        link = self._link()
        if link is None:
            self.cancel_build()
            self._wanted = None
            if self._building is not None and self._building.future.done():
                self._building = None
            return
        if link.generation != self._link_generation:
            # A new connection (or none): nothing is known until the integration reports.
            self._link_generation = link.generation
            self._forget_connection()
        for message in link.receive(self._link_generation):
            try:
                self._handle(message)
            except Exception as exc:  # a strange message must not stop the editor
                if self._log is not None:
                    self._log.error(
                        "message of Home Assistant not understood",
                        kind=str(message.get("type"))[:40],
                        error=type(exc).__name__,
                    )
        self._ask_for_suggestions()
        key = self._key()
        if key != self._seen:
            self._seen = key
            self._changed_at = self._clock()
            # A failed send is tried again with the next change.
            self.error = None
        if not self._project.is_open or self._wanted != self._project.generation:
            self._wanted = None
        if (job := self._building) is not None:
            if self._wanted is None or job.key != self._build_key(link):
                job.cancel.set()
            if job.future.done():
                self._finish_build(link)
        if self._wanted is not None and self._building is None:
            self._send()
        if (
            self._auto_update
            and self.state is LinkState.PENDING
            and self._clock() - self._changed_at >= DEBOUNCE_SECONDS
        ):
            self.send_now()

    def _handle(self, message: dict[str, Any]) -> None:
        kind = message.get("type")
        if kind == "result" and type(message.get("id")) is not int:
            # No answer to a request of the editor.
            return
        if kind == "hello":
            self.home_assistant_version = str(message.get("home_assistant") or "")
            # Missing from an older integration, null when Home Assistant cannot tell.
            version = message.get("xknxproject")
            self.xknxproject_version = (
                version if isinstance(version, str) and version else None
            )
            if not self.xknxproject_supported and self._log is not None:
                self._log.warning(
                    "Home Assistant's xknxproject not supported",
                    version=self.xknxproject_version,
                    supported=", ".join(SUPPORTED_VERSIONS),
                )
        elif kind == "knx":
            self._knx_known = True
            self.knx_loaded = bool(message.get("loaded"))
            project = message.get("project")
            self.knx_project = (
                cast("dict[str, Any]", project) if isinstance(project, dict) else None
            )
            connection = message.get("connection")
            self.connection = (
                cast("dict[str, Any]", connection)
                if isinstance(connection, dict)
                else None
            )
            self.time_server = _time_server(message.get("time_server"))
            refused = message.get("keyring_refused")
            self.keyring_refused = str(refused) if refused is not None else None
            self.function_suggestions_supported = bool(
                message.get("function_suggestions")
            )
            if not self.linked:
                # Another project replaced ours (e.g. an upload in the KNX panel).
                self._sent = None
            elif self.held_last_modified == self._sending_as:
                self._sending_reported = True
            if self.knx_loaded:
                # A check can have failed because it was not.
                self.check_entities_again()
        elif kind == "usage":
            self.usage = _usage(message.get("group_addresses"))
        elif kind == "areas":
            self.home_assistant_areas = {
                key: message.get(key)
                for key in ("floors", "areas", "links", "location_name")
            }
        elif kind == "entity_links":
            links = message.get("links")
            self.entity_links = (
                {str(k): str(v) for k, v in cast("dict[object, object]", links).items()}
                if isinstance(links, dict)
                else {}
            )
            configs = message.get("configs")
            self.entity_configs = (
                {
                    str(k): cast("dict[str, Any]", v) if isinstance(v, dict) else None
                    for k, v in cast("dict[object, object]", configs).items()
                }
                if isinstance(configs, dict)
                else {}
            )
        elif kind == "result" and message.get("id") in self._requests:
            self._requests.pop(cast("int", message.get("id")))(message)
        elif (
            kind == "result"
            and self._suggestion_request is not None
            and message.get("id") == self._suggestion_request[0]
        ):
            self._take_suggestions(message, self._suggestion_request[1])
        elif kind == "result" and message.get("id") == self._check_request:
            self._check_request = None
            self.entity_checks = _texts(message.get("checks"))
            if (error := message.get("error")) is not None:
                self.entity_check_error = str(error)
            elif any(e["key"] not in self.entity_checks for e in self._checked or ()):
                self.entity_check_error = "no verdict"
            if self.entity_check_error is not None and self._log is not None:
                self._log.warning(
                    "entities not checked by Home Assistant",
                    error=self.entity_check_error,
                )
        elif kind == "result" and message.get("id") == self._create_request:
            self._create_request = None
            self.entity_errors = _texts(message.get("errors"))
            if (error := message.get("error")) is not None:
                self.entity_errors[""] = str(error)
            if self.on_entities_created is not None:
                self.on_entities_created(_count(message.get("created")))
        elif kind == "result" and message.get("id") == self._areas_request:
            self._areas_request = None
            if (error := message.get("error")) is not None:
                self.areas_error = str(error)
            elif self.on_areas_applied is not None:
                changed = message.get("changed")
                self.on_areas_applied(
                    max(changed - self._areas_sent_twice, 0)
                    if isinstance(changed, int)
                    else 0
                )
        elif kind in ("values", "telegram"):
            telegrams = (
                message.get("telegrams")
                if kind == "values"
                else [message.get("telegram")]
            )
            if self.on_telegram is not None and isinstance(telegrams, list):
                for telegram in cast("list[object]", telegrams):
                    if isinstance(telegram, dict):
                        self.on_telegram(
                            cast("dict[str, Any]", telegram), kind == "telegram"
                        )
        elif kind == "result" and message.get("id") == self._history_request:
            self._history_request = None
            telegrams = message.get("telegrams")
            if (error := message.get("error")) is not None or not isinstance(
                telegrams, list
            ):
                self.history_error = str(error or "no telegrams")
            elif self.on_history is not None:
                self.on_history(
                    [
                        cast("dict[str, Any]", t)
                        for t in cast("list[object]", telegrams)
                        if isinstance(t, dict)
                    ]
                )
        elif kind == "result" and self._sending is not None:
            request, key = self._sending
            if message.get("id") != request:
                return
            self._sending = None
            if (error := message.get("error")) is not None:
                self.error = str(error)
                if self._log is not None:
                    self._log.error(
                        "Home Assistant did not take the project", error=self.error
                    )
            else:
                self._sent = key
                # The new project is reported first. Unless it was with its own time, whatever
                # is reported now is that project.
                held = self._sending_as
                if not self._sending_reported:
                    held = self.held_last_modified
                self._sent_as = frozenset((self._sending_as, held))
                self.error = None
