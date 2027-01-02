"""Home Assistant plugin: the open project as the KNX project of Home Assistant's KNX integration.

Only inside Home Assistant (``host.home_assistant()``): a Home Assistant menu, a part of the status
bar, and the question whether to use a project that Home Assistant does not hold yet. The work is
done by :class:`~xknxeditor.home_assistant.service.HomeAssistantService`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, cast

from imgui_bundle import imgui

from editor_gui.integration_plugin import IntegrationPlugin
from editor_gui.plugins.home_assistant.strings import S
from editor_gui.strings import S as app_strings
from editor_gui.theme import status_color
from editor_gui.web.program_socket import ProgramSocket
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.menu_action import MenuAction, render_menu_actions
from editor_gui.widgets.tables import begin_data_table, data_table_headers
from xknxeditor.app.integrations import find_integration
from xknxeditor.app.local_time import date_text, iso_date_text, parse_stamp, stamp_text
from xknxeditor.app.plugins.base import PanelDefinition, PluginAPI
from xknxeditor.app.plugins.connection.controller import parse_connection_type
from xknxeditor.app.settings_model import Setting, SettingsPage
from xknxeditor.home_assistant.areas import AreaRow, AreaState
from xknxeditor.home_assistant.entities import (
    AddressUse,
    FunctionWithoutEntity,
)
from xknxeditor.home_assistant.service import (
    HISTORY_HOURS,
    EntityRow,
    HomeAssistantService,
    LinkState,
)
from xknxeditor.proj.core.addressing import format_ga

if TYPE_CHECKING:
    from starlette.websockets import WebSocket

    from xknxeditor.app.plugins.connection.session import ConnectionSession
    from xknxeditor.app.plugins.project.service import (
        BusInterfaceInfo,
        SuggestedGroupAddresses,
    )
    from xknxeditor.app.runtime import Runtime
    from xknxeditor.home_assistant.host_link import HostLink

# The Home Assistant page of the Settings window.
SETTINGS_PAGE = "home_assistant"


@dataclass(frozen=True)
class HostSocket(ProgramSocket):
    link: HostLink


def host_socket(wake: Callable[[], None]) -> HostSocket:
    from editor_gui import host
    from xknxeditor.app import __version__
    from xknxeditor.home_assistant.host_link import PROTOCOL, HostLink
    from xknxeditor.proj.core.xknxproject_formats import SUPPORTED_VERSIONS

    link = HostLink(wake)

    async def serve(socket: WebSocket) -> None:
        await link.serve(
            socket,
            {
                "type": "hello",
                "protocol": PROTOCOL,
                "editor": __version__,
                "xknxproject_versions": list(SUPPORTED_VERSIONS),
            },
        )

    return HostSocket("/host", host.home_assistant, serve, link)


def active_host_link() -> HostLink | None:
    from editor_gui import web

    hub = web.active_hub
    program = hub.program_sockets.get("/host") if hub is not None else None
    return program.link if isinstance(program, HostSocket) else None


def _question_title() -> str:
    return f"{S.QUESTION_TITLE}###home_assistant_question"


# A row by its key (a space by its old one, which it keeps when it gets a lasting one) and what is
# unclear about it: a choice made before that became unclear (Home Assistant reported it later,
# say) does not count for it.
type _Choice = tuple[str, str | None]
# The same for an entity, with what its group addresses are used for where that is a guess.
type _EntityChoice = tuple[str, str | None, tuple[AddressUse, ...]]


def connect_like(session: ConnectionSession, transport: str, address: str) -> None:
    """Connect the editor over the interface or router Home Assistant's KNX integration
    uses (``address``: the gateway, or the multicast group for routing)."""
    routing = transport == "routing"
    session.configure(
        "" if routing else address,
        address if routing else "",
        routing,
        connection_type=parse_connection_type(transport),
    )
    session.connect()


class HomeAssistantPlugin(IntegrationPlugin):
    name = "home_assistant"

    def __init__(
        self,
        api: PluginAPI,
        service: HomeAssistantService,
    ) -> None:
        self._api = api
        self._service = service
        # Connects the editor's own connection like Home Assistant's: (transport, address).
        # Set by the app.
        self.connect_like: Callable[[str, str], None] | None = None
        # The project generation and the question that was shown (each once per opened project).
        self._asked: tuple[int, tuple[str, ...] | None] | None = None
        # The project generation a pending question was requested for.
        self._question_requested: int | None = None
        # The project generation and question of the open window, and whether it was not declined
        # yet when it opened.
        self._question_generation: int | None = None
        self._question: tuple[str, ...] | None = None
        self._question_waiting = False
        # The floors and areas dialog: asked for, what the user chose themselves, and whether
        # anything else is chosen by default (until something was applied).
        self._areas_requested = False
        self._areas_choice: dict[_Choice, bool] = {}
        self._areas_by_default = True
        # Home Assistant's floors and areas (by id) and group addresses (raw) the user chose not
        # to add (all are chosen by default), and the building chosen for them.
        self._spaces_unchosen: set[str] = set()
        self._building_index = 0
        self._addresses_requested = False
        self._addresses_unchosen: set[int] = set()
        self._service.on_areas_applied = self._areas_applied
        # The entities dialog: asked for, and what the user chose themselves.
        self._entities_requested = False
        self._entities_choice: dict[_EntityChoice, bool] = {}
        # The entities of removed functions chosen to be removed (never by default).
        self._orphans_chosen: set[str] = set()
        self._service.on_entities_created = self._entities_created
        self._service.on_done = self._request_done
        # The time server dialog: asked for, and the group address chosen for each kind.
        self._time_requested = False
        self._time_chosen: dict[str, str | None] = {}
        self._keys_requested = False
        # The keys dialog waits for the answer to the keys it sent, and Home Assistant took them.
        self._keys_sent = False
        self._keys_taken = False
        self._project = api.project

    @classmethod
    def attach(cls, runtime: Runtime) -> HomeAssistantPlugin:
        service = find_integration(runtime.integrations, HomeAssistantService)
        if service is None:
            raise RuntimeError("Home Assistant is not enabled")
        plugin = cls(runtime.api, service)
        plugin.connect_like = partial(connect_like, runtime.connection_session)
        return plugin

    def _tell(self, text: str) -> None:
        if self._api.notify is not None:
            self._api.notify(text)

    def _request_done(self, text: str) -> None:
        self._keys_taken = self._keys_sent
        self._tell(text)

    def _entities_created(self, count: int) -> None:
        if self._api.notify is not None:
            self._api.notify(S.ENTITIES_DONE.format(count=count))

    def _areas_applied(self, changed: int) -> None:
        self._areas_choice.clear()
        self._areas_by_default = False
        if self._api.notify is not None:
            self._api.notify(S.AREAS_APPLIED.format(count=changed))

    @property
    def service(self) -> HomeAssistantService:
        """The live service (shared with the embedded MCP server)."""
        return self._service

    def addresses_for_tunnel(
        self, interface: BusInterfaceInfo
    ) -> SuggestedGroupAddresses | None:
        """What the Device panel suggests for a tunnel."""
        return self._service.addresses_for_tunnel(interface)

    @property
    def panels(self) -> list[PanelDefinition]:
        return []

    def on_load(self) -> None:
        pass

    def on_unload(self) -> None:
        self._service.cancel_build()

    # --- UI ---

    @property
    def menu_label(self) -> str:
        return S.MENU

    def render_menu(self) -> None:
        """The Home Assistant menu's content (the app draws the menu itself, see
        ``menu_label``)."""
        service = self._service
        state = service.state
        text, color = self._status(state)
        imgui.text_colored(color, text)
        imgui.push_text_wrap_pos(imgui.get_cursor_pos_x() + px(360.0))
        imgui.text_disabled(self._detail(state))
        imgui.pop_text_wrap_pos()
        imgui.separator()
        render_menu_actions(self.menu_actions())
        if service.history_error is not None:
            imgui.text_colored(
                status_color("error"),
                S.HISTORY_FAILED.format(error=service.history_error),
            )
        if self.open_settings is not None:
            imgui.separator()
            if imgui.menu_item(app_strings.MENU_SETTINGS, "", False)[0]:
                self.open_settings(SETTINGS_PAGE)

    def menu_actions(self) -> list[MenuAction]:
        """What the menu offers, also in the command palette."""
        service, project = self._service, self._project
        state = service.state
        can_send = state in (
            LinkState.NOT_LINKED,
            LinkState.OLDER_COPY,
            LinkState.PENDING,
            LinkState.UP_TO_DATE,
            LinkState.FAILED,
        )

        def send() -> None:
            if service.linked and state is not LinkState.OLDER_COPY:
                service.send_now()
            else:
                self._open_question()

        def ask(request: str) -> Callable[[], None]:
            return lambda: setattr(self, request, True)

        with_areas = service.connected and project.is_open
        with_knx = with_areas and service.knx_loaded
        target, connect_like = service.connection_target(), self.connect_like
        own = self._api.connection.xknx is not None

        def connect() -> None:
            if target is not None and connect_like is not None:
                connect_like(*target)

        return [
            MenuAction(
                S.MENU_UPDATE_NOW if service.linked else S.MENU_USE_PROJECT,
                send,
                can_send,
            ),
            MenuAction(S.MENU_AREAS, ask("_areas_requested"), with_areas),
            MenuAction(S.MENU_ENTITIES, ask("_entities_requested"), with_knx),
            MenuAction(S.MENU_ADDRESSES, ask("_addresses_requested"), with_knx),
            MenuAction(S.MENU_TIME_SERVER, ask("_time_requested"), with_knx),
            MenuAction(S.MENU_KEYS, ask("_keys_requested"), with_knx),
            MenuAction(
                S.MENU_CONNECT_LIKE,
                connect,
                target is not None and not own and connect_like is not None,
                S.CONNECT_LIKE_HINT,
                S.CONNECT_LIKE_UNAVAILABLE if target is None else "",
            ),
            MenuAction(
                S.MENU_LOAD_TELEGRAMS,
                service.request_history,
                service.connected
                and service.knx_loaded
                and not service.history_loading,
                S.LOAD_TELEGRAMS_HINT(HISTORY_HOURS).format(hours=HISTORY_HOURS),
            ),
        ]

    def settings_page(self) -> SettingsPage:
        return SettingsPage(
            SETTINGS_PAGE,
            lambda: S.MENU,
            [
                Setting(
                    "home_assistant_auto_update",
                    lambda: S.MENU_AUTO_UPDATE,
                    "bool",
                    get=lambda: self._service.auto_update,
                    set=lambda value: self._service.set_auto_update(bool(value)),
                    hint=lambda: S.AUTO_UPDATE_HINT,
                )
            ],
        )

    def render_group_address(self, raw: int) -> None:
        """Below a group address's details: what Home Assistant does with it."""
        imgui.spacing()
        imgui.separator_text(S.MENU)
        service = self._service
        if not service.connected:
            imgui.text_disabled(S.USAGE_UNKNOWN)
            return
        usage = service.usage.get(raw)
        if usage is not None and usage.sends:
            imgui.text_wrapped(S.USAGE_SENDS)
        if usage is None or not usage.users:
            imgui.text_disabled(S.USAGE_NONE)
            return
        if not begin_data_table(
            "##home_assistant_usage", 3, imgui.TableFlags_.borders_inner_h
        ):
            return
        imgui.table_setup_column(S.COLUMN_NAME)
        imgui.table_setup_column(S.COLUMN_USE)
        imgui.table_setup_column(S.COLUMN_STATE)
        data_table_headers()
        for index, user in enumerate(usage.users):
            imgui.push_id(index)
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.text(str(user.get("name") or user.get("entity_id") or "?"))
            imgui.table_next_column()
            imgui.text(_use_text(user))
            imgui.table_next_column()
            state = user.get("state")
            if user.get("disabled"):
                imgui.text_disabled(S.USER_DISABLED)
            elif state is not None:
                imgui.text(str(state))
            imgui.pop_id()
        imgui.end_table()

    def render_status(self, part: Callable[..., Any]) -> None:
        """The status bar's part: ``part(text, color, tooltip=...)`` of the app's status bar."""
        state = self._service.state
        if state is LinkState.NO_PROJECT:
            return
        text, color = self._status(state)
        part(text, color, tooltip=self._detail(state))

    def render_window(self) -> None:
        """The question whether to use the open project in Home Assistant, or whether an older
        copy replaces the newer version there: asked once per opened project (and version there),
        after the other dialogs (e.g. the progress of opening it) have closed."""
        generation = self._project.generation
        asked = (generation, self._service.question)
        if self._asked != asked and self._service.wants_question():
            self._asked = asked
            self._question_requested = generation
        if (
            self._question_requested is not None
            and self._question_requested != generation
        ):
            self._question_requested = None
        other_dialog = imgui.is_popup_open("", imgui.PopupFlags_.any_popup_id)
        if self._question_requested is not None and not other_dialog:
            imgui.open_popup(_question_title())
            self._question_requested = None
            self._question_generation = generation
            self._question = self._service.question
            self._question_waiting = self._service.wants_question()
        self._render_question()
        if self._areas_requested:
            self._areas_requested = False
            self._areas_choice.clear()
            self._areas_by_default = True
            self._spaces_unchosen.clear()
            self._building_index = 0
            imgui.open_popup(_areas_title())
        self._render_areas()
        if self._addresses_requested:
            self._addresses_requested = False
            self._addresses_unchosen.clear()
            imgui.open_popup(_addresses_title())
        self._render_addresses()
        if self._entities_requested:
            self._entities_requested = False
            self._entities_choice.clear()
            self._orphans_chosen.clear()
            self._forget_request_error()
            self._service.check_entities_again()
            imgui.open_popup(_entities_title())
        self._render_entities()
        if self._time_requested:
            self._time_requested = False
            served = self._service.time_server
            self._time_chosen = {kind: (served or {}).get(kind) for kind in _TIME_KINDS}
            self._forget_request_error()
            imgui.open_popup(_time_title())
        self._render_time_server()
        if self._keys_requested:
            self._keys_requested = False
            self._keys_sent = self._keys_taken = False
            self._forget_request_error()
            imgui.open_popup(_keys_title())
        self._render_keys()

    def _forget_request_error(self) -> None:
        """A window about to open does not show why an earlier request of another one failed."""
        if not self._service.requesting:
            self._service.request_error = None

    def _render_connection_lost(self) -> None:
        """In a dialog: that Home Assistant is not connected (any more)."""
        if not self._service.connected:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(status_color("error"), S.DETAIL_UNAVAILABLE)
            imgui.pop_text_wrap_pos()

    def _render_time_server(self) -> None:
        if not begin_dialog(_time_title(), width=520.0):
            return
        service = self._service
        imgui.text_wrapped(S.TIME_INTRO)
        imgui.spacing()
        labels = {
            "time": S.TIME_TIME,
            "date": S.TIME_DATE,
            "datetime": S.TIME_DATETIME,
        }
        width = max(imgui.calc_text_size(text).x for text in labels.values())
        for kind in _TIME_KINDS:
            choices = [
                ga
                for ga in self._project.group_addresses
                if ga.datapoint_type in _TIME_TYPES[kind]
            ]
            names = [S.TIME_NONE, *(f"{ga.address} {ga.name}" for ga in choices)]
            addresses: list[str | None] = [None, *(ga.address for ga in choices)]
            # What the time server sends to now, also when the project does not have it (with
            # this data type): it is sent as it is shown.
            served = (service.time_server or {}).get(kind)
            current = self._time_chosen.get(kind)
            for address in dict.fromkeys((served, current)):
                if address not in addresses:
                    names.append(str(address))
                    addresses.append(address)
            index = addresses.index(current)
            imgui.align_text_to_frame_padding()
            imgui.text(labels[kind])
            imgui.same_line(width + px(16.0))
            imgui.set_next_item_width(-1)
            changed, index = combo(f"##time_{kind}", index, names)
            if changed:
                self._time_chosen[kind] = addresses[index]
        self._render_connection_lost()
        if service.request_error:
            imgui.text_colored(
                status_color("error"),
                S.AREAS_FAILED.format(error=service.request_error),
            )
        clicked = dialog_buttons(
            S.BTN_APPLY,
            app_strings.BTN_CLOSE,
            enabled=[service.connected and not service.requesting, True],
        )
        if clicked == 0:
            service.set_time_server(dict(self._time_chosen))
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _render_keys(self) -> None:
        if not begin_dialog(_keys_title(), width=QUESTION_WIDTH):
            return
        service = self._service
        imgui.text_wrapped(S.KEYS_INTRO)
        imgui.spacing()
        secured = sum(1 for ga in self._project.group_addresses if ga.data_secure)
        imgui.text_disabled(S.KEYS_COUNT.format(count=secured))
        if service.keyring_refused is not None:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(status_color("warning"), S.KEYS_REFUSED)
            imgui.pop_text_wrap_pos()
        self._render_connection_lost()
        if service.request_error:
            imgui.text_colored(
                status_color("error"),
                S.AREAS_FAILED.format(error=service.request_error),
            )
        clicked = dialog_buttons(
            S.BTN_SEND,
            app_strings.BTN_CLOSE,
            enabled=[
                service.connected
                and service.keyring_refused is None
                and not service.requesting,
                True,
            ],
        )
        if clicked == 0:
            self._keys_sent = service.send_keys()
        elif clicked == 1 or self._keys_taken:
            # Refused keys leave it open, with the reason.
            imgui.close_current_popup()
        end_dialog()

    def _entity_chosen(self, row: EntityRow) -> bool:
        """Chosen by default: what Home Assistant takes and has no entity of yet, and created
        ones whose group addresses changed, unless something is unclear; the user's own choice
        otherwise."""
        if not _actionable(row):
            return False
        default = not row.is_unclear and (
            row.changed or (row.check == "" and not row.existing)
        )
        return self._entities_choice.get(_entity_choice(row), default)

    def _area_chosen(self, row: AreaRow) -> bool:
        """Chosen by default: whatever is not in Home Assistant as it is here, unless something
        is unclear; the user's own choice otherwise."""
        if row.state is AreaState.LINKED:
            return False
        default = self._areas_by_default and row.unclear is None
        return self._areas_choice.get((row.planned.old_key, row.unclear), default)

    def _render_entities(self) -> None:
        if not begin_dialog(_entities_title(), width=760.0):
            return
        service = self._service
        rows = service.entity_rows()
        service.check_entities(rows)
        without = service.functions_without_entity(rows)
        imgui.text_wrapped(S.ENTITIES_INTRO)
        imgui.spacing()
        area_names = _area_names(service.home_assistant_areas)
        if not rows and not without:
            imgui.text_disabled(S.ENTITIES_NONE)
        elif rows and begin_data_table(
            "##home_assistant_entities",
            6,
            imgui.TableFlags_.borders_inner_h | imgui.TableFlags_.scroll_y,
            imgui.ImVec2(0, px(340.0)),
        ):
            imgui.table_setup_column("##chosen", imgui.TableColumnFlags_.width_fixed)
            imgui.table_setup_column(
                S.ENTITIES_COLUMN_FUNCTION, imgui.TableColumnFlags_.width_stretch, 1.7
            )
            imgui.table_setup_column(
                S.AREAS_COLUMN_KIND, imgui.TableColumnFlags_.width_stretch, 0.6
            )
            imgui.table_setup_column(
                S.ENTITIES_COLUMN_ADDRESSES, imgui.TableColumnFlags_.width_stretch, 1.0
            )
            imgui.table_setup_column(
                S.AREAS_AREA, imgui.TableColumnFlags_.width_stretch, 0.9
            )
            imgui.table_setup_column(
                S.AREAS_COLUMN_STATE, imgui.TableColumnFlags_.width_stretch, 2.2
            )
            data_table_headers()
            for row in rows:
                candidate = row.candidate
                imgui.push_id(candidate.key)
                imgui.table_next_row()
                imgui.table_next_column()
                imgui.begin_disabled(not _actionable(row))
                changed, chosen = checkbox("##chosen", self._entity_chosen(row))
                imgui.end_disabled()
                if changed:
                    self._entities_choice[_entity_choice(row)] = chosen
                imgui.table_next_column()
                imgui.text_wrapped(candidate.path)
                imgui.table_next_column()
                imgui.text(candidate.platform)
                imgui.table_next_column()
                for use in candidate.uses:
                    imgui.text_wrapped(_address_use_text(use))
                imgui.table_next_column()
                if row.area_id is not None:
                    imgui.text(area_names.get(row.area_id, row.area_id))
                else:
                    imgui.text_disabled(S.ENTITIES_NO_AREA)
                imgui.table_next_column()
                for text in _entity_state_texts(row, service.entities_checking):
                    imgui.text_wrapped(text)
                imgui.pop_id()
            imgui.end_table()
        if any(row.unclear for row in rows):
            imgui.text_wrapped(S.UNCLEAR_HINT)
        if any(row.candidate.unclear_roles for row in rows):
            imgui.text_wrapped(S.ENTITIES_UNCLEAR_ROLES_HINT)
        self._render_functions_without_entity(without)
        orphans = service.orphans()
        if orphans:
            imgui.spacing()
            imgui.separator_text(S.ENTITIES_ORPHANS)
            imgui.text_wrapped(S.ENTITIES_ORPHANS_HINT)
            for orphan in orphans:
                changed, _ = checkbox(
                    orphan.entity_id, orphan.key in self._orphans_chosen
                )
                if changed:
                    self._orphans_chosen ^= {orphan.key}
                if orphan.functions:
                    imgui.text_wrapped(
                        S.ENTITIES_ORPHAN_IN_USE.format(
                            entity=orphan.entity_id,
                            functions=", ".join(orphan.functions),
                        )
                    )
        self._render_connection_lost()
        if rows and service.entity_check_error is not None:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(
                status_color("error"),
                S.ENTITIES_CHECK_FAILED.format(error=service.entity_check_error),
            )
            imgui.pop_text_wrap_pos()
            if imgui.button(S.BTN_CHECK_AGAIN):
                service.check_entities_again()
        busy = service.entities_creating or service.requesting
        if busy:
            imgui.text_disabled(S.AREAS_APPLYING)
        for error in (*service.entity_errors.values(), service.request_error):
            if error:
                imgui.text_colored(
                    status_color("error"), S.AREAS_FAILED.format(error=error)
                )
        chosen = [row for row in rows if self._entity_chosen(row)]
        new = [row for row in chosen if row.created is None]
        changed_rows = [row for row in chosen if row.created is not None]
        removed = [o.key for o in orphans if o.key in self._orphans_chosen]
        clicked = dialog_buttons(
            S.BTN_APPLY,
            app_strings.BTN_CLOSE,
            enabled=[
                bool(new or changed_rows or removed) and service.connected and not busy,
                True,
            ],
        )
        if clicked == 0:
            if new:
                service.create_entities(new)
            if changed_rows:
                service.update_entities(changed_rows)
            if removed:
                service.remove_entities(removed)
            # What the user left out stays left out.
            for row in chosen:
                self._entities_choice.pop(_entity_choice(row), None)
            self._orphans_chosen.clear()
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _render_functions_without_entity(
        self, functions: list[FunctionWithoutEntity]
    ) -> None:
        """In the entities dialog: the functions that give no entity, and why."""
        if not functions:
            return
        imgui.spacing()
        imgui.separator_text(S.ENTITIES_WITHOUT)
        if not begin_data_table(
            "##home_assistant_without_entity",
            3,
            imgui.TableFlags_.borders_inner_h | imgui.TableFlags_.scroll_y,
            imgui.ImVec2(0, px(130.0)),
        ):
            return
        stretch = imgui.TableColumnFlags_.width_stretch
        imgui.table_setup_column(S.ENTITIES_COLUMN_FUNCTION, stretch, 1.7)
        imgui.table_setup_column(S.ENTITIES_COLUMN_ADDRESSES, stretch, 1.4)
        imgui.table_setup_column(S.ENTITIES_COLUMN_REASON, stretch, 2.2)
        data_table_headers()
        for function in functions:
            imgui.push_id(function.key)
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.text_wrapped(function.path)
            imgui.table_next_column()
            for use in function.uses:
                imgui.text_wrapped(_address_use_text(use))
            imgui.table_next_column()
            imgui.text_wrapped(_no_entity_text(function))
            entity = self._service.entity_links.get(function.key)
            if entity is not None:
                imgui.text_wrapped(S.ENTITIES_CREATED.format(entity=entity))
            imgui.pop_id()
        imgui.end_table()

    def _render_areas(self) -> None:
        if not begin_dialog(_areas_title(), width=640.0, undoable=True):
            return
        service = self._service
        rows = service.area_rows()
        imgui.text_wrapped(S.AREAS_INTRO)
        imgui.spacing()
        if not rows:
            imgui.text_disabled(S.AREAS_NONE)
        elif begin_data_table(
            "##home_assistant_areas",
            4,
            imgui.TableFlags_.borders_inner_h | imgui.TableFlags_.scroll_y,
            imgui.ImVec2(0, px(320.0)),
        ):
            imgui.table_setup_column("##chosen", imgui.TableColumnFlags_.width_fixed)
            imgui.table_setup_column(
                S.AREAS_COLUMN_SPACE, imgui.TableColumnFlags_.width_stretch, 1.0
            )
            imgui.table_setup_column(
                S.AREAS_COLUMN_KIND, imgui.TableColumnFlags_.width_stretch, 0.45
            )
            imgui.table_setup_column(
                S.AREAS_COLUMN_STATE, imgui.TableColumnFlags_.width_stretch, 1.95
            )
            data_table_headers()
            for row in rows:
                planned = row.planned
                imgui.push_id(planned.key)
                imgui.table_next_row()
                imgui.table_next_column()
                imgui.begin_disabled(row.state is AreaState.LINKED)
                changed, chosen = checkbox("##chosen", self._area_chosen(row))
                imgui.end_disabled()
                if changed:
                    self._areas_choice[planned.old_key, row.unclear] = chosen
                imgui.table_next_column()
                imgui.text(planned.path)
                imgui.table_next_column()
                imgui.text(S.AREAS_FLOOR if planned.kind == "floor" else S.AREAS_AREA)
                imgui.table_next_column()
                imgui.text_wrapped(_area_state_text(row))
                if row.unclear == "floor":
                    imgui.text_wrapped(S.AREAS_UNCLEAR_FLOOR)
                elif row.unclear == "name":
                    imgui.text_wrapped(S.AREAS_UNCLEAR_NAME)
                imgui.pop_id()
            imgui.end_table()
        if any(row.unclear in ("link", "floor") for row in rows):
            imgui.text_wrapped(S.UNCLEAR_HINT)
        self._render_spaces_from_home_assistant()
        self._render_connection_lost()
        if service.areas_applying:
            imgui.text_disabled(S.AREAS_APPLYING)
        elif service.areas_error is not None:
            imgui.text_colored(
                status_color("error"), S.AREAS_FAILED.format(error=service.areas_error)
            )
        chosen = [row for row in rows if self._area_chosen(row)]
        clicked = dialog_buttons(
            S.BTN_APPLY,
            app_strings.BTN_CLOSE,
            enabled=[
                bool(chosen) and service.connected and not service.areas_applying,
                True,
            ],
        )
        if clicked == 0:
            service.apply_areas(chosen)
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _render_spaces_from_home_assistant(self) -> None:
        """In the floors and areas dialog: Home Assistant's floors and areas the project has
        no space for, to add to a building of the project."""
        service = self._service
        spaces = service.spaces_to_add()
        if not spaces:
            return
        imgui.spacing()
        imgui.separator_text(S.FROM_HOME_ASSISTANT)
        imgui.push_text_wrap_pos(0.0)
        imgui.text_disabled(S.SPACES_FROM_INTRO)
        imgui.pop_text_wrap_pos()
        if begin_data_table(
            "##home_assistant_spaces_from",
            4,
            imgui.TableFlags_.borders_inner_h | imgui.TableFlags_.scroll_y,
            imgui.ImVec2(0, px(160.0)),
        ):
            imgui.table_setup_column("##chosen", imgui.TableColumnFlags_.width_fixed)
            imgui.table_setup_column(S.COLUMN_NAME)
            imgui.table_setup_column(S.AREAS_COLUMN_KIND)
            imgui.table_setup_column(S.AREAS_FLOOR)
            data_table_headers()
            for space in spaces:
                imgui.push_id(space.ha_id)
                imgui.table_next_row()
                imgui.table_next_column()
                changed, _chosen = checkbox(
                    "##chosen", space.ha_id not in self._spaces_unchosen
                )
                if changed:
                    self._spaces_unchosen ^= {space.ha_id}
                imgui.table_next_column()
                imgui.text(space.name)
                imgui.table_next_column()
                imgui.text(S.AREAS_FLOOR if space.kind == "floor" else S.AREAS_AREA)
                imgui.table_next_column()
                imgui.text(space.floor_name)
                imgui.pop_id()
            imgui.end_table()
        buildings = service.buildings()
        imgui.align_text_to_frame_padding()
        imgui.text(S.SPACES_BUILDING)
        imgui.same_line()
        if buildings:
            self._building_index = min(self._building_index, len(buildings) - 1)
            imgui.set_next_item_width(px(220.0))
            changed, index = combo(
                "##building", self._building_index, [b.name for b in buildings]
            )
            if changed:
                self._building_index = index
        else:
            imgui.text_disabled(S.SPACES_NEW_BUILDING)
        imgui.same_line()
        chosen = [s for s in spaces if s.ha_id not in self._spaces_unchosen]
        imgui.begin_disabled(not chosen or service.areas_applying)
        if imgui.button(S.BTN_ADD_TO_PROJECT):
            building = buildings[self._building_index].id if buildings else None
            added = service.add_spaces(chosen, building)
            self._tell(S.SPACES_ADDED.format(count=added))
        imgui.end_disabled()

    def _render_addresses(self) -> None:
        if not begin_dialog(_addresses_title(), width=720.0, undoable=True):
            return
        service = self._service
        addresses = service.addresses_to_add()
        imgui.text_wrapped(S.ADDRESSES_INTRO)
        imgui.spacing()
        style = self._project.group_address_style
        if not addresses:
            imgui.text_disabled(S.ADDRESSES_NONE)
        elif begin_data_table(
            "##home_assistant_addresses",
            5,
            imgui.TableFlags_.borders_inner_h | imgui.TableFlags_.scroll_y,
            imgui.ImVec2(0, px(340.0)),
        ):
            imgui.table_setup_column("##chosen", imgui.TableColumnFlags_.width_fixed)
            imgui.table_setup_column(S.COLUMN_ADDRESS)
            imgui.table_setup_column(S.COLUMN_NAME)
            imgui.table_setup_column(S.COLUMN_DATAPOINT_TYPE)
            imgui.table_setup_column(S.COLUMN_USED_BY)
            data_table_headers()
            for address in addresses:
                imgui.push_id(address.raw)
                imgui.table_next_row()
                imgui.table_next_column()
                changed, _chosen = checkbox(
                    "##chosen", address.raw not in self._addresses_unchosen
                )
                if changed:
                    self._addresses_unchosen ^= {address.raw}
                imgui.table_next_column()
                imgui.text(format_ga(address.raw, style))
                imgui.table_next_column()
                imgui.text(address.name)
                imgui.table_next_column()
                imgui.text(address.dpt or "")
                imgui.table_next_column()
                imgui.text_wrapped(", ".join(address.users))
                imgui.pop_id()
            imgui.end_table()
        self._render_connection_lost()
        chosen = [a for a in addresses if a.raw not in self._addresses_unchosen]
        clicked = dialog_buttons(
            S.BTN_ADD_TO_PROJECT, app_strings.BTN_CLOSE, enabled=[bool(chosen), True]
        )
        if clicked == 0:
            added = service.add_group_addresses(chosen)
            self._tell(S.ADDRESSES_ADDED.format(count=added))
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _open_question(self) -> None:
        self._question_requested = self._project.generation

    def _render_question(self) -> None:
        if not begin_dialog(_question_title(), width=QUESTION_WIDTH):
            return
        service = self._service
        if self._question_answered():
            imgui.close_current_popup()
            end_dialog()
            return
        if not service.connected:
            # What Home Assistant holds is not known until it is connected again.
            self._render_connection_lost()
            clicked = dialog_buttons(
                S.BTN_REPLACE, S.BTN_NOT_NOW, enabled=[False, True]
            )
            if clicked == 1:
                imgui.close_current_popup()
            end_dialog()
            return
        held = service.knx_project
        name = service.project_name()
        if service.state is LinkState.OLDER_COPY:
            self._render_older_question(name)
            return
        if held is None:
            imgui.text_wrapped(S.QUESTION_NONE.format(name=name))
        else:
            imgui.text_wrapped(
                S.QUESTION_OTHER.format(
                    other=held.get("name") or "?",
                    tool=held.get("tool_version") or "?",
                    date=_date(held.get("last_modified")),
                    name=name,
                )
            )
        imgui.spacing()
        imgui.text_wrapped(S.QUESTION_EFFECT)
        imgui.spacing()
        imgui.text_wrapped(
            S.QUESTION_AUTO if service.auto_update else S.QUESTION_MANUAL
        )
        clicked = dialog_buttons(
            S.BTN_USE if held is None else S.BTN_REPLACE, S.BTN_NOT_NOW
        )
        if clicked == 0:
            imgui.close_current_popup()
            service.send_now()
        elif clicked == 1:
            imgui.close_current_popup()
            service.decline()
        end_dialog()

    def _question_answered(self) -> bool:
        """Whether the open question was answered elsewhere (over MCP), or is another one now."""
        if self._project.generation != self._question_generation:
            return True
        service = self._service
        question = service.question
        if question is None:
            # Not while the project is busy or the connection is lost for a moment.
            return service.state in (
                LinkState.BUILDING,
                LinkState.SENDING,
                LinkState.UP_TO_DATE,
            )
        return question != self._question or (
            self._question_waiting and not service.wants_question()
        )

    def _render_older_question(self, name: str) -> None:
        """The question's content for an older copy of the project Home Assistant holds."""
        service = self._service
        text = S.QUESTION_OLDER if service.older_for_certain else S.QUESTION_MAYBE_OLDER
        imgui.text_wrapped(
            text.format(
                name=name,
                held=_time(service.held_last_modified),
                opened=_time(service.opened_last_modified),
            )
        )
        imgui.spacing()
        imgui.text_wrapped(S.QUESTION_OLDER_NOT_NOW)
        clicked = dialog_buttons(S.BTN_REPLACE, S.BTN_NOT_NOW)
        if clicked is not None:
            imgui.close_current_popup()
        if clicked == 0:
            service.send_now()
        elif clicked == 1:
            service.decline()
        end_dialog()

    def _status(self, state: LinkState) -> tuple[str, imgui.ImVec4]:
        text, kind = {
            LinkState.UNAVAILABLE: (S.STATUS_UNAVAILABLE, "error"),
            LinkState.KNX_MISSING: (S.STATUS_KNX_MISSING, "warning"),
            LinkState.UNSUPPORTED: (S.STATUS_UNSUPPORTED, "error"),
            LinkState.NO_PROJECT: (S.STATUS_NOT_LINKED, "warning"),
            LinkState.NOT_LINKED: (S.STATUS_NOT_LINKED, "warning"),
            LinkState.OLDER_COPY: (S.STATUS_OLDER_COPY, "warning"),
            LinkState.UP_TO_DATE: (S.STATUS_UP_TO_DATE, "success"),
            LinkState.PENDING: (S.STATUS_PENDING, "warning"),
            LinkState.BUILDING: (S.STATUS_BUILDING, "warning"),
            LinkState.SENDING: (S.STATUS_SENDING, "warning"),
            LinkState.FAILED: (S.STATUS_FAILED, "error"),
        }[state]
        return text, status_color(kind)

    def _detail(self, state: LinkState) -> str:
        service = self._service
        if state is LinkState.BUILDING:
            return S.STATUS_BUILDING
        if state is LinkState.UP_TO_DATE or state is LinkState.SENDING:
            return S.DETAIL_UP_TO_DATE
        if state is LinkState.PENDING:
            return (
                S.DETAIL_PENDING_AUTO
                if service.auto_update
                else S.DETAIL_PENDING_MANUAL
            )
        if state is LinkState.OLDER_COPY:
            return S.DETAIL_OLDER_COPY
        if state is LinkState.KNX_MISSING:
            return S.DETAIL_KNX_MISSING
        if state is LinkState.UNSUPPORTED:
            return service.unsupported_text() or ""
        if state is LinkState.FAILED:
            return S.DETAIL_FAILED.format(error=service.error or "?")
        if state is LinkState.UNAVAILABLE:
            return S.DETAIL_UNAVAILABLE
        held = service.knx_project
        if held is None:
            return S.DETAIL_NO_PROJECT
        return S.DETAIL_OTHER_PROJECT.format(
            name=held.get("name") or "?",
            tool=held.get("tool_version") or "?",
            date=_date(held.get("last_modified")),
        )


def _areas_title() -> str:
    return f"{S.AREAS_TITLE}###home_assistant_areas"


def _addresses_title() -> str:
    return f"{S.ADDRESSES_TITLE}###home_assistant_addresses"


def _entities_title() -> str:
    return f"{S.ENTITIES_TITLE}###home_assistant_entities"


def _time_title() -> str:
    return f"{S.TIME_TITLE}###home_assistant_time_server"


def _keys_title() -> str:
    return f"{S.KEYS_TITLE}###home_assistant_keys"


# What the time server sends, and the data types of the group addresses for each.
_TIME_KINDS = ("time", "date", "datetime")
_TIME_TYPES = {
    "time": ("DPST-10-1", "DPT-10"),
    "date": ("DPST-11-1", "DPT-11"),
    "datetime": ("DPST-19-1", "DPT-19"),
}


def _area_names(state: dict[str, Any] | None) -> dict[str, str]:
    """Home Assistant's areas by id: their names."""
    areas = (state or {}).get("areas")
    if not isinstance(areas, list):
        return {}
    names: dict[str, str] = {}
    for area in cast("list[object]", areas):
        if isinstance(area, dict) and "area_id" in area:
            entry = cast("dict[str, Any]", area)
            names[str(entry["area_id"])] = str(entry.get("name", ""))
    return names


def _actionable(row: EntityRow) -> bool:
    """Whether Apply can do something for ``row``: create it (Home Assistant takes it), or give
    its entity the new group addresses (its devices are downloaded)."""
    if row.created is not None:
        return row.changed and row.downloaded
    return row.check == ""


def _entity_choice(row: EntityRow) -> _EntityChoice:
    candidate = row.candidate
    guessed = candidate.uses if candidate.unclear_roles else ()
    return candidate.key, row.unclear, guessed


def _role_text(role: str) -> str:
    """What a group address is used for; what the KNX integration calls it where it has no role
    of KNX."""
    return S.ENTITIES_ROLES.get(role, role) if role else S.ENTITIES_ADDRESS_NOT_USED


def _address_use_text(use: AddressUse) -> str:
    text = S.ENTITIES_ADDRESS_USE if use.certain else S.ENTITIES_ADDRESS_USE_UNCLEAR
    return text.format(address=use.address, use=_role_text(use.role))


def _no_entity_text(function: FunctionWithoutEntity) -> str:
    """Why ``function`` gives no entity."""
    if not function.missing:
        return S.ENTITIES_WITHOUT_TYPE
    return S.ENTITIES_WITHOUT_ADDRESS.format(
        uses=", ".join(map(_role_text, function.missing))
    )


def _entity_state_texts(row: EntityRow, checking: bool) -> list[str]:
    """What Home Assistant has of ``row``, and what is unclear about it; ``checking``: it is
    being asked whether it takes the entities."""
    texts = _entity_link_texts(row, checking)
    if row.candidate.unclear_roles:
        texts.append(S.ENTITIES_UNCLEAR_ROLES)
    return texts


def _entity_link_texts(row: EntityRow, checking: bool) -> list[str]:
    if row.unclear == "link":
        text = S.ENTITIES_UNCLEAR.format(entity=row.created)
        return [text] if row.downloaded else [text, S.ENTITIES_CHANGED_WAIT]
    text = _entity_state_text(row, checking)
    # Only what can be created goes into an area.
    unclear_area = row.unclear == "area" and _actionable(row)
    return [text, S.ENTITIES_UNCLEAR_AREA] if unclear_area else [text]


def _entity_state_text(row: EntityRow, checking: bool) -> str:
    if row.created is not None and row.changed:
        if not row.downloaded:
            return S.ENTITIES_CHANGED_WAIT
        return S.ENTITIES_CHANGED.format(entity=row.created)
    if row.created is not None:
        return S.ENTITIES_CREATED.format(entity=row.created)
    if row.existing:
        return S.ENTITIES_EXISTING.format(entities=", ".join(row.existing))
    if row.check is None:
        return S.ENTITIES_CHECKING if checking else S.ENTITIES_NOT_CHECKED
    if row.check:
        return S.ENTITIES_NOT_POSSIBLE.format(error=row.check)
    return S.AREAS_NEW


def _area_state_text(row: AreaRow) -> str:
    if row.state is AreaState.LINKED:
        return S.AREAS_LINKED
    if row.state is AreaState.RENAMED:
        if row.unclear == "link":
            return S.AREAS_RENAMED.format(name=row.current_name)
        if row.current_name.casefold() != row.planned.name.casefold():
            return S.AREAS_RENAME.format(name=row.current_name)
    if row.unclear == "link":
        # Linked as a floor and now an area, or the other way round.
        return S.AREAS_OTHER_KIND
    if row.state is AreaState.NEW:
        return S.AREAS_NEW
    # Of the same name, linked or not (then at most written in another case).
    return S.AREAS_MATCH.format(name=row.current_name)


def _use_text(user: dict[str, Any]) -> str:
    """How a user of a group address uses it: an entity (its id, from YAML or the UI), an
    expose or the time server."""
    kind = user.get("kind")
    if kind == "expose":
        return S.USER_EXPOSE
    if kind == "time":
        return S.USER_TIME_SERVER
    entity = str(user.get("entity_id") or user.get("platform") or "")
    return S.USER_YAML.format(entity=entity) if user.get("ui") is False else entity


def _time(stamp: str | None) -> str:
    """The local date and time of a stored time."""
    return stamp_text(stamp, seconds=True) if stamp else S.UNKNOWN_DATE


def _date(value: object) -> str:
    """The local date of an ISO timestamp (as the project info gives it) in the regional date
    format."""
    if not isinstance(value, str) or not value:
        return S.UNKNOWN_DATE
    moment = parse_stamp(value)
    return (
        iso_date_text(value.split("T", 1)[0]) if moment is None else date_text(moment)
    )
