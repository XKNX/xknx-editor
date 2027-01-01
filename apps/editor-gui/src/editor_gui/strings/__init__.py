"""Editor window texts in the same gettext domain as the shared messages."""

from xknxeditor.app.i18n import Translator as Translator
from xknxeditor.app.i18n import create_translator as create_translator
from xknxeditor.app.i18n import get_locale as get_locale
from xknxeditor.app.i18n import in_english as in_english
from xknxeditor.app.i18n import in_locale as in_locale
from xknxeditor.app.i18n import set_locale as set_locale
from xknxeditor.app.messages import EditorMessages, _
from xknxeditor.proj.core.project_store_left_out import LeftOutGroup, LeftOutKind


class BaseStrings(EditorMessages):
    @property
    def KEY_DELETE(self) -> str:
        # Translators: the Del key as shortcut labels name it (German keyboards: "Entf").
        return _("Del")

    @property
    def KEY_CTRL(self) -> str:
        # Translators: the Ctrl key as shortcut labels name it, e.g. "Ctrl+Z".
        return _("Ctrl")

    @property
    def APP_TITLE(self) -> str:
        return _("XKNX Editor")

    @property
    def WINDOW_TITLE(self) -> str:
        return _("{project} - {app}")

    @property
    def WINDOW_TITLE_FILE(self) -> str:
        return _("{project} – {file} - {app}")  # noqa: RUF001

    @property
    def MENU_HELP(self) -> str:
        return _("Help")

    @property
    def MENU_REPORT_BUG(self) -> str:
        return _("Report a Bug")

    @property
    def MENU_SUGGEST_FEATURE(self) -> str:
        return _("Suggest a Feature")

    @property
    def MENU_SHOW_ISSUES(self) -> str:
        return _("Show All Issues")

    @property
    def MENU_ABOUT(self) -> str:
        return _("About")

    @property
    def SETTING_LANGUAGE(self) -> str:
        return _("Language")

    @property
    def PALETTE_HINT(self) -> str:
        return _("Search commands, settings, panels and the project")

    def PALETTE_MORE(self, count: int) -> str:
        return _.plural("{count} more match", "{count} more matches", count)

    @property
    def PALETTE_NO_MATCH(self) -> str:
        return _("No matches")

    @property
    def ABOUT_TITLE(self) -> str:
        return _("About")

    @property
    def ABOUT_VERSION(self) -> str:
        return _("Version {version}")

    @property
    def ABOUT_TEXT(self) -> str:
        return _(
            "A desktop editor for building-automation installation projects, built on the "
            "open-source xknx library and based on xknxtoolkit by kewde. Not affiliated with "
            "or endorsed by the KNX Association."
        )

    @property
    def NETWORK_CONSENT_TITLE(self) -> str:
        return _("Network Location")

    @property
    def NETWORK_CONSENT_PROMPT(self) -> str:
        return _(
            "This location is on a network drive:\n{home}\n\n"
            "KNX project files use a database that cannot run reliably on network shares. The "
            "editor can work on a local copy instead and write it back to the network location "
            "when you close the project."
        )

    @property
    def NETWORK_CONSENT_USE_LOCAL(self) -> str:
        return _("Use a Local Copy")

    @property
    def FOLDER_NOT_WRITABLE_TITLE(self) -> str:
        return _("Folder Not Writable")

    @property
    def FOLDER_NOT_WRITABLE(self) -> str:
        return _(
            "The editor cannot write to this folder:\n{folder}\n\n"
            "Choose another folder for the project."
        )

    @property
    def EXIT_NOTES_TITLE(self) -> str:
        return _("Problems at the Last Exit")

    @property
    def NEWER_PROJECT_TITLE(self) -> str:
        return _("Project of a Newer Version")

    @property
    def NEWER_PROJECT_TEXT(self) -> str:
        return _(
            "A newer version of the editor has written {name}. This version does not know "
            "everything in it: changes you make here can lose data. It is best to update the "
            "editor first.\n\n"
            "{copy}: A copy is made beside the project, which then stays as it is."
        )

    @property
    def NEWER_PROJECT_COPY(self) -> str:
        return _("Open a Copy")

    @property
    def COPY_CONFLICT_TITLE(self) -> str:
        return _("Two Versions of the Project")

    @property
    def COPY_CONFLICT_TEXT(self) -> str:
        return _(
            "{name} on the network drive and the editor's local copy of it are different, and "
            "each may have changes the other one lacks.\n\n"
            "Network file, last changed: {network}\n"
            "Local copy, last changed: {local}\n\n"
            "Choose the version to go on with. The other one is kept as a separate file."
        )

    @property
    def COPY_CONFLICT_USE_LOCAL(self) -> str:
        return _("Use Local Copy")

    @property
    def COPY_CONFLICT_USE_NETWORK(self) -> str:
        return _("Use Network File")

    @property
    def MIRROR_NOTICE(self) -> str:
        return _(
            "Working on a local copy; written back to {home} when you close the project."
        )

    @property
    def BTN_ADD(self) -> str:
        return _("Add")

    @property
    def BTN_CLOSE(self) -> str:
        return _("Close")

    @property
    def BTN_CANCEL(self) -> str:
        return _("Cancel")

    @property
    def NEW_PROJECT_TITLE(self) -> str:
        return _("New Project")

    @property
    def NEW_PROJECT_NAME_LABEL(self) -> str:
        return _("Project Name")

    @property
    def NEW_PROJECT_STYLE_LABEL(self) -> str:
        return _("Group Address Style")

    @property
    def NEW_PROJECT_STYLE_FREE(self) -> str:
        return _("Free")

    @property
    def NEW_PROJECT_STYLE_TWO_LEVEL(self) -> str:
        return _("Two-level")

    @property
    def NEW_PROJECT_STYLE_THREE_LEVEL(self) -> str:
        return _("Three-level")

    @property
    def NEW_PROJECT_CREATE(self) -> str:
        return _("Create…")

    @property
    def BTN_COPY(self) -> str:
        return _("Copy")

    @property
    def BTN_CLEAR(self) -> str:
        return _("Clear")

    @property
    def BTN_STOP(self) -> str:
        return _("Stop")

    @property
    def FILE_DIALOG_ALL_FILES(self) -> str:
        return _("All Files")

    @property
    def STATUS_PROJECT(self) -> str:
        # {devices}: STATUS_DEVICES, {gas}: STATUS_GROUP_ADDRESSES.
        return _("Project: {name}  ·  {devices}  ·  {gas}")

    def STATUS_DEVICES(self, count: int) -> str:
        return _.plural("{count} device", "{count} devices", count)

    def STATUS_GROUP_ADDRESSES(self, count: int) -> str:
        return _.plural("{count} GA", "{count} GAs", count)

    @property
    def STATUS_PROGRAMMING(self) -> str:
        return _("Programming {address}…")

    @property
    def STATUS_READING(self) -> str:
        return _("Reading {address}…")

    @property
    def STATUS_PROGRAM_DONE(self) -> str:
        return _("Programming complete")

    @property
    def STATUS_PROGRAM_FAILED(self) -> str:
        return _("Programming failed")

    @property
    def STATUS_NO_CONNECTION(self) -> str:
        return _("No KNX connection")

    @property
    def STATUS_MASTER_DATA(self) -> str:
        return _("KNX Master v{version} ({date})")


class MenuStrings:
    @property
    def MENU_NEW_PROJECT(self) -> str:
        return _("New Project")

    @property
    def MENU_OPEN_PROJECT(self) -> str:
        return _("Open Project (.knxproj/.xknx)…")

    @property
    def SAVE_AS_OK(self) -> str:
        return _("Saved as {name}")

    @property
    def SAVE_AS_FAILED(self) -> str:
        return _(
            "The project could not be saved as {path}: {error}. It is still open where it was."
        )

    @property
    def NEW_PROJECT_FAILED(self) -> str:
        return _("The project could not be created as {path}: {error}")

    @property
    def SAVE_AS_OTHER_PROJECT(self) -> str:
        return _(
            "Not saved as {path}: the project was closed, or another one was opened meanwhile."
        )

    @property
    def SAVED_AUTOMATICALLY(self) -> str:
        # Ctrl+S: there is nothing to save by hand.
        return _("The project is saved automatically with every change")

    @property
    def UNTITLED_NOTICE(self) -> str:
        # {recent} and {save_as}: the menu items Open Recent and Save As….
        return _(
            "The new project has no name yet and is kept under “{recent}”. "
            "Choose its name and folder with “{save_as}”."
        )

    @property
    def MENU_OPEN_RECENT(self) -> str:
        return _("Open Recent")

    @property
    def MENU_SETTINGS(self) -> str:
        return _("Settings…")

    @property
    def PANEL_MCP(self) -> str:
        return _("MCP Server")

    @property
    def MENU_MCP(self) -> str:
        return _("MCP")

    @property
    def SETTINGS_TITLE(self) -> str:
        return _("Settings")

    @property
    def SETTINGS_TAB_GATEWAY(self) -> str:
        return _("Gateway")

    @property
    def SETTINGS_TAB_MCP(self) -> str:
        return _("MCP")

    @property
    def SETTINGS_TAB_CATALOG(self) -> str:
        return _("Catalog")

    @property
    def SETTINGS_ROUTING(self) -> str:
        return _("Use multicast routing (instead of tunneling)")

    @property
    def SETTINGS_CONTROLLER_IP(self) -> str:
        return _("Gateway IP")

    @property
    def SETTINGS_MULTICAST(self) -> str:
        return _("Multicast Group")

    @property
    def SETTINGS_MCP_HINT(self) -> str:
        return _(
            "Run the MCP server so an LLM can drive the editor over Streamable HTTP. "
            "It shares this app's catalog database."
        )

    @property
    def SETTINGS_MCP_HOST(self) -> str:
        return _("MCP Host")

    @property
    def SETTINGS_MCP_PORT(self) -> str:
        return _("MCP Port")

    @property
    def SETTINGS_MCP_TOKEN(self) -> str:
        return _("Bearer Token (Optional)")

    @property
    def SETTING_MCP_TOOL_DISCOVERY(self) -> str:
        return _("Tool Discovery")

    @property
    def MCP_DISCOVERY_ALL(self) -> str:
        return _("All tools")

    @property
    def MCP_DISCOVERY_SEARCH(self) -> str:
        return _("Search")

    @property
    def MCP_DISCOVERY_CATALOG(self) -> str:
        return _("Tool catalog")

    @property
    def SETTING_MCP_TOOL_DISCOVERY_HINT(self) -> str:
        return _(
            "All tools lists every tool to the AI tool. Search lists only a search for the "
            "tools and one that calls them, for AI models whose context is too small for the "
            "whole list. Tool catalog adds a compact inventory of every tool. An AI tool sees a "
            "change once it reconnects."
        )

    @property
    def SETTING_MCP_READ_ONLY(self) -> str:
        return _("Read Only")

    @property
    def SETTING_MCP_READ_ONLY_HINT(self) -> str:
        return _(
            "AI tools can look at the project, preview changes and read from the bus, but change "
            "nothing: they cannot edit, write files, connect or program devices. Only you can "
            "turn this off again. An AI tool sees a change once it reconnects."
        )

    @property
    def SETTINGS_MCP_RUNNING(self) -> str:
        return _("Server: Running")

    @property
    def SETTINGS_MCP_STOPPED(self) -> str:
        return _("Server: Stopped")

    @property
    def MCP_PORT_IN_USE(self) -> str:
        return _(
            "Port {port} is already in use by another program, so the MCP server cannot start. "
            "Choose another port, or end the other program."
        )

    @property
    def MCP_START_FAILED(self) -> str:
        return _("The MCP server could not start: {error}")

    # Why a server could not start, as {error} of MCP_START_FAILED and WEB_START_FAILED.
    @property
    def SERVER_ADDRESS_NOT_LOCAL(self) -> str:
        return _(
            "This computer does not have the address {host}. Use one of its own addresses, or 127.0.0.1 for this computer only."
        )

    @property
    def SERVER_ADDRESS_NOT_FOUND(self) -> str:
        return _(
            "The address {host} was not found. Check how it is written, or use 127.0.0.1 for this computer only."
        )

    @property
    def SERVER_PORT_NOT_ALLOWED(self) -> str:
        return _(
            "The system does not allow the editor to use port {port}. Choose another port, usually above 1023."
        )

    @property
    def LANGUAGE_PRODUCT_TOO(self) -> str:
        # Asked when the interface language changes; {language}: the product language it has.
        return _(
            "Also show the texts of product data (parameters, group objects) in {language}?"
        )

    @property
    def BTN_YES(self) -> str:
        return _("Yes")

    @property
    def BTN_NO(self) -> str:
        return _("No")

    @property
    def MENU_PANELS(self) -> str:
        # The View menu's submenu that shows and hides the docked panels (tabs).
        return _("Panels")

    @property
    def MENU_MORE_THEMES(self) -> str:
        return _("More Themes…")

    @property
    def MENU_COMMAND_PALETTE(self) -> str:
        return _("Command Palette")

    @property
    def SETTINGS_SEARCH(self) -> str:
        return _("Search settings")

    @property
    def SETTINGS_NOTHING_FOUND(self) -> str:
        return _("No setting matches the search.")

    @property
    def SETTING_VALUE_REFUSED(self) -> str:
        return _("This value cannot be used and is not saved.")

    @property
    def SETTINGS_FILE_DAMAGED(self) -> str:
        return _(
            "The settings file {file} is damaged. Its settings are back to the defaults."
        )

    @property
    def SETTINGS_FILE_KEPT(self) -> str:
        return _("The damaged file was kept as {file}.")

    @property
    def SETTINGS_FILE_UNREADABLE(self) -> str:
        return _(
            "The settings file {file} cannot be read. Its settings are back to the defaults."
        )

    @property
    def SETTINGS_NOT_SAVED(self) -> str:
        return _(
            "Settings cannot be saved in {folder}. Changes are lost when the editor ends."
        )

    @property
    def SETTINGS_PROTECTION_LOST(self) -> str:
        return _(
            "The settings that protect the bus cannot be read, so Block Bus Writes is on. "
            "Check it and the Protected Group Addresses in Settings > Connection."
        )

    @property
    def CATALOG_DAMAGED(self) -> str:
        return _(
            "The product catalog {file} was damaged and is kept as {kept}. "
            "A new catalog has taken its place."
        )

    @property
    def CATALOG_BEING_FILLED(self) -> str:
        return _("It is being filled from the stored product files.")

    def CATALOG_FILLED(self, count: int) -> str:
        return _.plural(
            "{count} stored product file was taken over into the new product catalog.",
            "{count} stored product files were taken over into the new product catalog.",
            count,
        ).format(count=count)

    def CATALOG_NOT_FILLED(self, count: int) -> str:
        return _.plural(
            "{count} stored product file could not be taken over into the new product "
            "catalog. It was kept.",
            "{count} stored product files could not be taken over into the new product "
            "catalog. They were kept.",
            count,
        ).format(count=count)

    @property
    def CATALOG_UNUSABLE(self) -> str:
        return _(
            "The product catalog {file} cannot be opened ({error}) and stays as it is. An empty "
            "catalog is used until the editor ends; products imported into it are lost then."
        )

    @property
    def LOG_FILE_NOT_WRITTEN(self) -> str:
        return _(
            "The log file cannot be written in {folder} ({error}). The editor runs without it."
        )

    @property
    def SETTINGS_PAGE_GENERAL(self) -> str:
        return _("General")

    @property
    def SETTINGS_PAGE_CONNECTION(self) -> str:
        return _("Connection")

    @property
    def SETTINGS_PAGE_BACKUPS(self) -> str:
        return _("Backups")

    @property
    def SETTINGS_PAGE_MCP(self) -> str:
        # The page with the MCP server that AI tools use.
        return _("AI/MCP")

    @property
    def SETTINGS_PAGE_FOLDERS(self) -> str:
        return _("Folders")

    @property
    def SETTINGS_PAGE_CATALOG(self) -> str:
        return _("Catalog")

    @property
    def SETTING_EXPORT_FORMAT(self) -> str:
        return _("Export Format")

    @property
    def SETTING_EXPORT_METHOD_ETS6(self) -> str:
        return _("Export Method for ETS 6")

    @property
    def SETTING_EXPORT_METHOD_ETS5(self) -> str:
        return _("Export Method for ETS 5")

    @property
    def SETTING_EXPORT_METHOD_AUTO(self) -> str:
        return _("Automatic")

    @property
    def SETTING_PRODUCT_LANGUAGE_HINT(self) -> str:
        return _(
            "Texts of product data (parameters, group objects) are shown in this language "
            "where the product has them."
        )

    @property
    def SETTING_IDLING_HINT(self) -> str:
        return _(
            "Lowers the frame rate while nothing changes on the screen, to save power."
        )

    @property
    def SETTING_CACHE_FOLDER(self) -> str:
        return _("Cache Folder")

    @property
    def SETTING_CONFIG_FOLDER(self) -> str:
        return _("Config Folder")

    @property
    def SETTING_LOG_FOLDER(self) -> str:
        return _("Log Folder")

    @property
    def SETTING_MCP_CLIENTS(self) -> str:
        return _("AI Tools")

    @property
    def SETTINGS_MCP_START(self) -> str:
        return _("Start Server")

    @property
    def SETTINGS_MCP_STOP(self) -> str:
        return _("Stop Server")

    @property
    def MCP_INFO(self) -> str:
        return _(
            "This editor is controllable by an AI assistant (Claude, Codex, …) through the "
            "built-in MCP server: it exposes the catalog and project as tools over Streamable "
            "HTTP. Start the server below, then register its endpoint in your AI tool."
        )

    @property
    def MCP_INFO_MANAGED(self) -> str:
        # MCP_INFO when the program that started the editor runs the MCP server (Home Assistant).
        return _(
            "This editor is controllable by an AI assistant through the built-in MCP server: it "
            "exposes the catalog and project as tools over Streamable HTTP. Register its "
            "endpoint in your AI tool."
        )

    @property
    def MCP_ENDPOINT(self) -> str:
        return _("MCP Endpoint")

    @property
    def MCP_COMMANDS_HINT(self) -> str:
        return _("Choose your AI app. The MCP server has to run while you use it.")

    @property
    def MCP_COMMANDS_HINT_HOME_ASSISTANT(self) -> str:
        # HOME_ASSISTANT_TOKEN stays as it is: it stands for the token in the commands below.
        return _(
            "Example: register the MCP server in your AI tool, with your token in place of "
            "HOME_ASSISTANT_TOKEN:"
        )

    @property
    def MCP_HOME_ASSISTANT(self) -> str:
        return _(
            "Home Assistant provides the MCP server: AI tools sign in with a long-lived access "
            "token of a Home Assistant user who may use the editor (Profile > Security)."
        )

    @property
    def MCP_MANAGED(self) -> str:
        return _("The program that started XKNX Editor set up its MCP server.")

    @property
    def MCP_HOST_HINT(self) -> str:
        return _(
            "Use host 0.0.0.0 to make the server reachable from other devices on the "
            "network; 127.0.0.1/localhost only allows this machine."
        )

    @property
    def MCP_HOST_PRESET_LOCAL(self) -> str:
        # Combo entry for host 127.0.0.1 (loopback only).
        return _("This Machine Only")

    @property
    def MCP_HOST_PRESET_NETWORK(self) -> str:
        # Combo entry for host 0.0.0.0 (all interfaces).
        return _("On the Network")

    @property
    def MCP_APP_CHATGPT(self) -> str:
        # Names of menus and fields in the ChatGPT app.
        return _(
            "In the ChatGPT app on this computer, open Settings > MCP servers > Add server. "
            "Choose Streamable HTTP, enter {name} as the name and the address below, then save "
            "and restart:"
        )

    @property
    def MCP_APP_COMMAND(self) -> str:
        return _("Enter this command in a terminal:")

    @property
    def MCP_APP_OR_COMMAND(self) -> str:
        # Below the way through the settings of the ChatGPT app, above a command to copy.
        return _(
            "Or enter this command in a terminal. ChatGPT and Codex use the same settings:"
        )

    @property
    def MCP_APP_FILE(self) -> str:
        return _("Add this to the file {file}, then restart the app:")

    @property
    def MCP_APP_LINK(self) -> str:
        return _(
            "Click the button and confirm in the app. If that does not work, add this to the file "
            "{file}, then restart the app:"
        )

    @property
    def MCP_APP_FILE_NOTE(self) -> str:
        return _(
            "~ is your user folder (%USERPROFILE% on Windows). Create the file if it does not "
            "exist."
        )

    @property
    def MCP_APP_JSON_NOTE(self) -> str:
        # Follows MCP_APP_FILE_NOTE. mcpServers is a word in the file.
        return _(
            'If the file already lists other servers under "mcpServers", add only the entry '
            '"{name}" there.'
        )

    @property
    def MCP_APP_ADD(self) -> str:
        # Button: opens the AI app, which asks whether to add the editor's MCP server.
        return _("Add to {app}")

    @property
    def MCP_APP_NOT_OPENED(self) -> str:
        return _("{app} could not be opened. Is it installed?")

    @property
    def SETTING_MCP_QUESTIONS(self) -> str:
        return _("Example Questions")

    @property
    def SETTING_MCP_QUESTIONS_HINT(self) -> str:
        return _("To try it out: copy one into your AI app.")

    @property
    def MCP_QUESTIONS(self) -> dict[str, str]:
        # What a user may ask an AI app about the open project.
        return {
            "overview": _("Give me an overview of the open project. Change nothing."),
            "check": _(
                "Check the project and explain in simple words what is wrong or unfinished. "
                "Change nothing."
            ),
            "fault": _(
                "The push button in the hall does not switch the light. Find out why, but "
                "change nothing yet."
            ),
            "unused": _("Which group addresses are not linked to any device?"),
            "compare": _(
                "Compare the travel times of all blind actuators and show me which differ."
            ),
            "plan": _(
                "Plan the group addresses for lights, blinds and heating in these rooms: ... "
                "Show me the list before you create anything."
            ),
        }

    @property
    def COPIED(self) -> str:
        return _("Copied")

    @property
    def SETTINGS_CATALOG_LANGUAGE(self) -> str:
        return _("Download Language")

    @property
    def STATUS_MCP_RUNNING(self) -> str:
        return _("MCP running")

    @property
    def WELCOME_TITLE(self) -> str:
        return _("Welcome")

    @property
    def WELCOME_HINT(self) -> str:
        return _("Create a new project or open an existing one to get started.")

    @property
    def WELCOME_RECENT(self) -> str:
        return _("Recent Projects")

    @property
    def WELCOME_RECOVER(self) -> str:
        return _("Recover from Bus…")

    @property
    def WELCOME_CLOSE(self) -> str:
        return _("Close")

    @property
    def MENU_EXPORT_KNXPROJ(self) -> str:
        return _("Export .knxproj…")

    @property
    def MENU_EXPORT_ETS5_STORE(self) -> str:
        return _("Export to ETS 5 ProjectStore")

    @property
    def MENU_EXPORT_GA_EXPORT(self) -> str:
        return _("Export Group Addresses…")

    @property
    def MENU_IMPORT_GA(self) -> str:
        return _("Import Group Addresses…")

    def GA_EXPORT_OK(self, count: int) -> str:
        return _.plural(
            "Exported {count} group address",
            "Exported {count} group addresses",
            count,
        )

    @property
    def GA_EXPORT_LOSSY(self) -> str:
        # {items}: GA_EXPORT_LOSSY_ADDRESSES and/or GA_EXPORT_LOSSY_GROUPS.
        return _(
            "Some characters became question marks, as the CSV file (Windows-1252) cannot hold "
            "them. Affected: {items}. Export as XML to keep them."
        )

    def GA_EXPORT_LOSSY_ADDRESSES(self, count: int) -> str:
        return _.plural("{count} group address", "{count} group addresses", count)

    def GA_EXPORT_LOSSY_GROUPS(self, count: int) -> str:
        # Main and middle groups.
        return _.plural("{count} group", "{count} groups", count)

    @property
    def GA_EXPORT_OPTIONS_TITLE(self) -> str:
        return _("Export Group Addresses")

    @property
    def GA_EXPORT_OUTPUT_FORMAT(self) -> str:
        return _("Output Format")

    @property
    def GA_EXPORT_CSV_FORMAT(self) -> str:
        return _("CSV Format")

    @property
    def GA_EXPORT_CSV_3_1(self) -> str:
        return _("3/1 - three columns, Main/Middle/Sub group separated")

    @property
    def GA_EXPORT_CSV_1_3(self) -> str:
        return _("1/3 - Group address name/Main - Middle - Sub group")

    @property
    def GA_EXPORT_CSV_1_1(self) -> str:
        return _("1/1 - Name/Address")

    @property
    def GA_EXPORT_CSV_3_3(self) -> str:
        return _(
            "3/3 - Main - Middle - Sub group name/Main - Middle - Sub group address"
        )

    @property
    def GA_EXPORT_CSV_HEADER(self) -> str:
        return _("Export with header line")

    @property
    def GA_EXPORT_CSV_SEPARATOR(self) -> str:
        return _("CSV Separator")

    @property
    def GA_EXPORT_SEPARATOR_TAB(self) -> str:
        return _("Tabulator")

    @property
    def GA_EXPORT_SEPARATOR_COMMA(self) -> str:
        return _("Comma")

    @property
    def GA_EXPORT_SEPARATOR_SEMICOLON(self) -> str:
        return _("Semicolon")

    @property
    def BTN_EXPORT(self) -> str:
        return _("Export")

    @property
    def FILE_DIALOG_GA_EXPORT_CSV_FILTER(self) -> str:
        return _("Group Address Export (*.csv)")

    @property
    def EXPORT_DONE(self) -> str:
        return _("Exported to {path} ({size}) as {schema}")

    @property
    def EXPORT_SUMMARY_TITLE(self) -> str:
        return _("Export Complete")

    @property
    def EXPORT_SUMMARY_INTRO(self) -> str:
        return _("Successfully created {name}")

    @property
    def EXPORT_SUMMARY_FILE_SIZE(self) -> str:
        return _("File Size")

    @property
    def EXPORT_SUMMARY_PROJECT(self) -> str:
        return _("Project")

    @property
    def EXPORT_SUMMARY_FORMAT(self) -> str:
        return _("Format")

    @property
    def EXPORT_SUMMARY_DEVICES(self) -> str:
        return _("Devices")

    @property
    def EXPORT_SUMMARY_BUILDINGS(self) -> str:
        return _("Buildings")

    @property
    def EXPORT_SUMMARY_GROUP_ADDRESSES(self) -> str:
        return _("Group Addresses")

    @property
    def EXPORT_SUMMARY_GROUP_OBJECT_LINKS(self) -> str:
        return _("Group Object Links")

    @property
    def EXPORT_SUMMARY_TOPOLOGY(self) -> str:
        return _("Areas/Lines")

    @property
    def EXPORT_SUMMARY_FLOORS_ROOMS(self) -> str:
        return _("Floors/Rooms")

    @property
    def EXPORT_SUMMARY_FUNCTIONS(self) -> str:
        return _("Functions")

    @property
    def EXPORT_SUMMARY_MASTER_VERSION(self) -> str:
        return _("KNX Master Version")

    @property
    def EXPORT_SUMMARY_EXPORTED_AT(self) -> str:
        return _("Exported at")

    @property
    def EXPORT_SUMMARY_MANUFACTURERS(self) -> str:
        return _("Manufacturer Data (M Folders)")

    @property
    def EXPORT_SUMMARY_SIGNED(self) -> str:
        return _("Signed")

    @property
    def EXPORT_SUMMARY_CERTIFICATE(self) -> str:
        return _("Certificate")

    @property
    def EXPORT_SUMMARY_YES(self) -> str:
        return _("yes")

    @property
    def EXPORT_SUMMARY_NO(self) -> str:
        return _("no")

    @property
    def BTN_OPEN_FOLDER(self) -> str:
        return _("Open Folder")

    @property
    def EXPORT_SUMMARY_CLOSE(self) -> str:
        return _("Close")

    @property
    def IMPORT_NOTES_CLOSE(self) -> str:
        return _("Close")

    @property
    def EXPORT_STAGE_BUNDLE(self) -> str:
        return _("Collecting the manufacturer data…")

    @property
    def EXPORT_STAGE_WRITE(self) -> str:
        return _("Writing the archive…")

    @property
    def EXPORT_STAGE_CERTIFICATE(self) -> str:
        return _("Getting the certificate from MyKNX…")

    @property
    def EXPORT_STAGE_CANCELLING(self) -> str:
        return _("Cancelling…")

    @property
    def EXPORT_CLEANED_TEXTS(self) -> str:
        # A list of the texts follows.
        return _(
            "These texts contain invisible control characters, which the file cannot hold. They "
            "were left out of the file or became a space:"
        )

    @property
    def EXPORT_FAILED_CONTROL_CHARACTERS(self) -> str:
        # A list of devices and values follows.
        return _(
            "These parameter values contain invisible control characters, which the file cannot "
            "hold. Enter the values again, then repeat the export:"
        )

    def EXPORT_FAILED_DAMAGED_FILES(self, count: int) -> str:
        # The names of the files follow.
        return _.plural(
            "{count} product file was already damaged in the file this project was imported "
            "from. Import the project again from an undamaged copy of that file:",
            "{count} product files were already damaged in the file this project was imported "
            "from. Import the project again from an undamaged copy of that file:",
            count,
        ).format(count=count)

    @property
    def EXPORT_CANCELLED(self) -> str:
        return _("Export cancelled, no file was written")

    @property
    def EXPORT_OTHER_PROJECT(self) -> str:
        return _(
            "Not exported to {path}: the project was closed, or another one was opened meanwhile."
        )

    @property
    def EXPORT_FAILED_TITLE(self) -> str:
        return _("Export Failed")

    @property
    def EXPORT_FAILED_TEXT(self) -> str:
        return _("The project could not be exported to {name}.")

    @property
    def EXPORT_FAILED_CERTIFICATE(self) -> str:
        return _("MyKNX did not issue the certificate for the project:")

    @property
    def EXPORT_FAILED_CERTIFICATE_HINT(self) -> str:
        return _("The ways to export without it are in the Export Project window.")

    @property
    def EXPORT_FAILED_NOT_IMPORTABLE(self) -> str:
        return _("{name} cannot be imported.")

    @property
    def EXPORT_FAILED_MISSING(self) -> str:
        return _(
            "The file was written, but it refers to product data that is not in the catalog: "
            "{references}. Add these products to the catalog and export again."
        )

    @property
    def MYKNX_SIGN_TITLE(self) -> str:
        return _("Export Project")

    @property
    def EXPORT_FOR_QUESTION(self) -> str:
        return _("What is the file for?")

    @property
    def EXPORT_FOR_EDITOR(self) -> str:
        return _("For the editor, or to pass it on")

    @property
    def EXPORT_NEEDS_ETS6(self) -> str:
        return _(
            "ETS 6 opens a project with a certificate for your license. Choose how to get "
            "it:"
        )

    @property
    def EXPORT_NEEDS_ETS5(self) -> str:
        return _(
            "ETS 5 opens a project only if it is signed with the key from your own ETS."
        )

    @property
    def EXPORT_NEEDS_EDITOR(self) -> str:
        return _("No login and no key are needed. The editor can open the file.")

    @property
    def EXPORT_WAY_ETS6_HELP(self) -> str:
        return _(
            "ETS 6 on this computer writes the file. It needs Windows and your license, but "
            "no signing key."
        )

    @property
    def EXPORT_WAY_ETS5_HELP(self) -> str:
        return _(
            "ETS 5 on this computer writes the file. It needs Windows and a dongle, but no "
            "signing key. Keep ETS closed until the export finishes."
        )

    @property
    def EXPORT_WAY_DONGLE_HELP(self) -> str:
        return _(
            "The editor puts the project into the project store of ETS 6, and you copy it "
            "there. It needs a dongle, but no signing key."
        )

    @property
    def EXPORT_WAY_MYKNX_HELP(self) -> str:
        return _(
            "MyKNX issues the certificate online. It needs a cloud license and the signing "
            "key."
        )

    @property
    def EXPORT_WAY_NONE(self) -> str:
        return _("Without a certificate")

    @property
    def EXPORT_WAY_NONE_HELP(self) -> str:
        return _("The editor only signs the file. It needs the signing key.")

    @property
    def EXPORT_WAY_KEY(self) -> str:
        return _("Sign with the signing key")

    @property
    def EXPORT_WAY_KEY_HELP(self) -> str:
        return _(
            "The editor signs the file. It needs the signing key and nothing else."
        )

    @property
    def EXPORT_OTHER_WAYS(self) -> str:
        return _("Other Ways")

    @property
    def EXPORT_BEFORE_NOTE(self) -> str:
        return _(
            "This considers only the signature and the certificate. Whether the product data "
            "and the names fit is known after the export."
        )

    @property
    def SIGNING_KEY_EXPLAINED(self) -> str:
        return _(
            "The signing key is the key ETS checks project files with. The editor can read "
            "it from your own ETS installation."
        )

    @property
    def SIGNING_KEY_SET(self) -> str:
        return _("Set Signing Key…")

    @property
    def MYKNX_ETS_NOT_IN_BROWSER(self) -> str:
        return _(
            "This does not work in the browser UI, as the editor cannot reach the ETS on "
            "your computer."
        )

    @property
    def MYKNX_DONGLE_DONE(self) -> str:
        return _(
            "The project is in the project store. Restart ETS 6 and make a copy of the "
            "project there."
        )

    @property
    def MYKNX_DONGLE_COPY(self) -> str:
        return _(
            "Copy the folder {folder} into the project store of ETS 6. Then restart ETS 6 and "
            "make a copy of the project there."
        )

    @property
    def MYKNX_SIGN_TAB(self) -> str:
        return _("Sign with MyKNX login")

    @property
    def MYKNX_DONGLE_TAB(self) -> str:
        return _("License with a dongle")

    @property
    def MYKNX_ETS_TAB(self) -> str:
        return _("License through installed ETS")

    @property
    def MYKNX_ETS_FOUND(self) -> str:
        return _("Found ETS {version}.")

    @property
    def MYKNX_ETS_VERSION_UNKNOWN(self) -> str:
        return _("(unknown version)")

    @property
    def MYKNX_ETS_NOT_WINDOWS(self) -> str:
        return _(
            "This runs only on Windows with an installed ETS; this system is not Windows."
        )

    @property
    def MYKNX_ETS_NONE_FOUND(self) -> str:
        return _("{ets} was not found on this computer.")

    @property
    def MYKNX_ETS_NO_BACKEND(self) -> str:
        return _(
            "ETS was found, but the .NET SDK (or a prebuilt helper) is needed to run the export."
        )

    @property
    def MYKNX_ETS5_SLOW_HINT(self) -> str:
        return _(
            "Exporting through ETS 5 is slow: about 3 minutes for 80 devices and 800 group "
            "addresses, and longer for bigger projects."
        )

    @property
    def MYKNX_ETS_HINT(self) -> str:
        return _(
            "Export through ETS works with a licensed dongle or a MyKNX cloud licence (ETS 6.4). "
            "Keep ETS closed until the export finishes. For a cloud licence, sign in to MyKNX once "
            "in ETS first."
        )

    @property
    def MYKNX_ETS_ACCEPT_UNTESTED(self) -> str:
        return _("Use this untested ETS version anyway")

    @property
    def MYKNX_ETS_DONE_CERT(self) -> str:
        return _("Exported through ETS and certified for {name}.")

    @property
    def MYKNX_ETS_ADD_TO_STORE(self) -> str:
        return _("Add the project to ETS 6 instead of saving a file")

    @property
    def MYKNX_ETS_REPLACE_IN_STORE(self) -> str:
        return _("Replace an earlier state of the project in ETS 6")

    @property
    def MYKNX_ETS_REPLACE_HINT(self) -> str:
        return _(
            "ETS 6 then has only this state: what was changed there since is lost, also the keys "
            "of KNX Secure devices programmed there."
        )

    @property
    def MYKNX_ETS_DONE_ADDED(self) -> str:
        return _(
            "The project is in ETS 6 now, with the ID {project}, licensed for {name}. "
            "Open it in ETS 6."
        )

    @property
    def MYKNX_SIGN_ETS_RUNNING(self) -> str:
        return _(
            "ETS must not be running on any computer with this MyKNX account while you log in "
            "and export here."
        )

    @property
    def MYKNX_SIGN_USERNAME(self) -> str:
        return _("MyKNX Username")

    @property
    def MYKNX_SIGN_PASSWORD(self) -> str:
        return _("MyKNX Password")

    @property
    def MYKNX_SIGN_LOGIN(self) -> str:
        return _("Log in")

    @property
    def MYKNX_SIGN_2FA_WAITING(self) -> str:
        return _("Complete sign-in in your browser. Code: {code}")

    @property
    def MYKNX_2FA_PROMPT(self) -> str:
        return _(
            "Login failed (HTTP 401). Either the password is wrong, or this account uses "
            "two-factor authentication - the server does not say which."
        )

    @property
    def MYKNX_2FA_REENTER(self) -> str:
        return _("Re-enter Credentials")

    @property
    def MYKNX_2FA_START(self) -> str:
        return _("Start 2FA Sign-In")

    @property
    def MYKNX_OAUTH_TITLE(self) -> str:
        return _("MyKNX OAuth Credentials (2FA)")

    @property
    def MYKNX_OAUTH_HELP(self) -> str:
        return _(
            "Needed only for accounts with two-factor authentication. The 2FA sign-in opens in "
            "your browser automatically when a normal login is rejected. Enter the OAuth client "
            "id/secret, or extract them from your installed ETS: pick 'Knx.Ets.MyKnx.dll' from the "
            "ETS program folder (e.g. C:\\Program Files (x86)\\ETS6\\Knx.Ets.MyKnx.dll).\n"
            "\n"
            "Alternatively, if you have any licensed ETS installed, skip online signing entirely "
            "and use the local project store instead - see 'License with a dongle'."
        )

    @property
    def MYKNX_OAUTH_CLIENT_ID(self) -> str:
        return _("Client ID")

    @property
    def MYKNX_OAUTH_CLIENT_SECRET(self) -> str:
        return _("Client Secret")

    @property
    def MYKNX_OAUTH_EXTRACT(self) -> str:
        return _("Extract from ETS…")

    @property
    def MYKNX_OAUTH_EXTRACTING(self) -> str:
        return _("Extracting…")

    @property
    def MYKNX_OAUTH_SAVE(self) -> str:
        return _("Save")

    @property
    def MYKNX_OAUTH_ALL_FILES(self) -> str:
        return _("All files")

    @property
    def MYKNX_SIGN_LOGGING_IN(self) -> str:
        return _("Logging in…")

    @property
    def MYKNX_SIGN_LICENSE(self) -> str:
        return _("License")

    @property
    def MYKNX_SIGN_NO_LICENSES(self) -> str:
        return _("No licenses found on this account")

    @property
    def MYKNX_SIGN_NO_CLOUD(self) -> str:
        return _("no online certificate")

    @property
    def MYKNX_SIGN_EXPIRED(self) -> str:
        return _("expired")

    @property
    def MYKNX_SIGN_NO_CLOUD_HINT(self) -> str:
        return _(
            "None of these licenses can sign online. Only ETS6 (or a cloud-enabled ETS app) "
            "licenses produce a certificate; ETS5/older licenses cannot. Use 'License with a "
            "dongle' instead."
        )

    @property
    def MYKNX_SIGN_LOGIN_FAILED(self) -> str:
        return _("Login failed: {error}")

    def EXPORT_INCOMPAT_LEAVE_OUT(self, count: int) -> str:
        return _.plural(
            "Export Without This Device",
            "Export Without These Devices",
            count,
        )

    def EXPORT_SUMMARY_LEFT_OUT(self, count: int) -> str:
        return _.plural(
            "This device is missing in the file, as the chosen ETS version cannot read its "
            "product data. The project still has it:",
            "These devices are missing in the file, as the chosen ETS version cannot read their "
            "product data. The project still has them:",
            count,
        )

    def EXPORT_SUMMARY_NO_PRODUCT(self, count: int) -> str:
        # A list of the devices follows.
        return _.plural(
            "Import the missing product into the catalog and export again. The file does not have "
            "the product of this device:",
            "Import the missing products into the catalog and export again. The file does not have "
            "the products of these devices:",
            count,
        )

    @property
    def EXPORT_SUMMARY_UNSIGNED(self) -> str:
        return _(
            "The signature of this export may be invalid, so ETS may reject the import: the file "
            "names below contain special characters whose sort order is unknown (e.g. Cyrillic or "
            "Japanese). Rename these files in the original project and import it again."
        )

    @property
    def EXPORT_SUMMARY_NO_KEY(self) -> str:
        return _(
            "ETS will reject this file: it has to be signed with a signing key, and none was set "
            "for the export. The editor can still open it. For ETS, set the key under {place} and "
            "export the project again."
        )

    @property
    def EXPORT_SUMMARY_NOT_CERTIFIED(self) -> str:
        return _(
            "No certificate was requested, as it would not be valid without a correct signature."
        )

    @property
    def EXPORT_SUMMARY_INCOMPAT(self) -> str:
        return _(
            "This file will NOT import into the chosen ETS version: the product data of these "
            "manufacturers only exists for a newer ETS (e.g. an ETS 6 product in an ETS 5 "
            "export), so the whole project is rejected."
        )

    def EXPORT_SUMMARY_INCOMPAT_LEAVE_OUT(self, count: int) -> str:
        return _.plural(
            "Export for the newer ETS, or leave the affected device out of the file. The project "
            "keeps it.",
            "Export for the newer ETS, or leave the affected devices out of the file. The project "
            "keeps them.",
            count,
        )

    @property
    def EXPORT_FORMAT_ETS6(self) -> str:
        return _("ETS 6 (schema 23)")

    @property
    def EXPORT_FORMAT_ETS5(self) -> str:
        return _("ETS 5 (schema 20)")

    @property
    def SIGNING_KEY_BUTTON(self) -> str:
        return _(".knxproj Signing Key…")

    @property
    def SIGNING_KEY_TITLE(self) -> str:
        return _(".knxproj Signing Key")

    @property
    def SIGNING_KEY_CLOSE(self) -> str:
        return _("Close")

    @property
    def SIGNING_WARNING_TITLE(self) -> str:
        return _("No Signing Key")

    @property
    def SIGNING_WARNING_TEXT(self) -> str:
        return _(
            "No signing key is set, so ETS will reject the exported file. ETS checks project "
            "files with this key; the editor can read it from your own ETS installation. Set it "
            "now, or later under {place}. Without it, the editor can still open the file."
        )

    @property
    def SIGNING_KEY_PLACE(self) -> str:
        """Where the signing key is set, by the names the Settings window shows."""
        return (
            f"{self.SETTINGS_TITLE} > {self.SETTINGS_PAGE_GENERAL} > "
            f"{self.SIGNING_KEY_TITLE}"
        )

    @property
    def SIGNING_WARNING_EXPORT_ANYWAY(self) -> str:
        return _("Export Anyway")

    @property
    def MYKNX_DONGLE_EXPORT_STORE(self) -> str:
        return _("Export to ProjectStore")

    @property
    def MYKNX_DONGLE_PICK_STORE(self) -> str:
        return _("Select the {ets} ProjectStore folder")

    @property
    def MYKNX_DONGLE_PICK_INSTALLER(self) -> str:
        return _("Select the ETS installer.guid file")

    @property
    def MYKNX_DONGLE_INSTALLER_FILTER(self) -> str:
        return _("ETS installer id")

    @property
    def PROJECTSTORE_KEYS_TITLE(self) -> str:
        return _("Group Keys Not Protected")

    @property
    def PROJECTSTORE_KEYS_PROMPT(self) -> str:
        return _(
            "The project password does not protect an export to the ProjectStore: whoever can open "
            "the exported folder can read the keys of the secured group addresses. Delete copies "
            "of the folder you no longer need."
        )

    @property
    def PROJECTSTORE_MISSING(self) -> str:
        return _(
            "Add the missing product data to the catalog and export again: {references}"
        )

    @property
    def PROJECTSTORE_IN_USE(self) -> str:
        return _(
            "The project in this folder cannot be replaced. Nothing was changed. Close it in ETS "
            "and in other programs, then export again: {folder}"
        )

    @property
    def PROJECTSTORE_NOT_PUT_BACK(self) -> str:
        return _(
            "The project could not be put back into its place. It is complete in this folder, and "
            "the next export puts it back: {folder}"
        )

    @property
    def PROJECTSTORE_IN_TWO_PLACES(self) -> str:
        return _(
            "An earlier export was interrupted, and its place is taken by a project with the same "
            "number. The earlier project is still in this folder. Move the folder to another "
            "place, then export again: {folder}"
        )

    def PROJECTSTORE_UNASSIGNED_OMITTED(self, count: int) -> str:
        return _.plural(
            "{count} device is not on a line and is missing in the exported ETS project. "
            "Put it on a line first and export again.",
            "{count} devices are not on a line and are missing in the exported ETS project. "
            "Put them on a line first and export again.",
            count,
        )

    @property
    def PROJECTSTORE_LEFT_OUT_TITLE(self) -> str:
        return _("Not Everything Is Exported")

    @property
    def PROJECTSTORE_LEFT_OUT_PROMPT(self) -> str:
        return _(
            "An export to the ProjectStore leaves out these parts of this project. The project "
            "in the editor keeps them, and a .knxproj file contains them."
        )

    @property
    def PROJECTSTORE_LEFT_OUT_DONE(self) -> str:
        return _("These parts of the project are missing in the exported ETS project:")

    @property
    def PROJECTSTORE_LEFT_OUT_GROUPS(self) -> dict[LeftOutGroup, str]:
        return {
            LeftOutGroup.DEVICES: _("Devices"),
            LeftOutGroup.TOPOLOGY: _("Topology"),
            LeftOutGroup.PROJECT: _("Project"),
        }

    @property
    def PROJECTSTORE_LEFT_OUT_KINDS(self) -> dict[LeftOutKind, str]:
        # Translators: entries of a list. The number of them follows in brackets, e.g.
        # "Devices with a serial number (12)".
        return {
            LeftOutKind.UNASSIGNED_DEVICES: _("Devices on no line"),
            LeftOutKind.SERIAL_NUMBER: _("Devices with a serial number"),
            LeftOutKind.LOADED_STATE: _(
                "Devices with their last download and what is loaded"
            ),
            LeftOutKind.SECURITY: _("Devices with keys or passwords of KNX Secure"),
            LeftOutKind.BUS_INTERFACES: _("Devices with bus interfaces"),
            LeftOutKind.INSTALLATION_HINTS: _("Devices with installation hints"),
            LeftOutKind.DEVICE_DETAILS: _(
                "Devices with channel names, radio settings or descriptions of additional addresses"
            ),
            LeftOutKind.TOPOLOGY_TEXTS: _(
                "Areas and lines with a description, comment or segment name"
            ),
            LeftOutKind.DOMAIN_ADDRESS: _(
                "RF and powerline segments with a domain address"
            ),
            LeftOutKind.LINE_GROUP_ADDRESSES: _(
                "Lines with additional group addresses"
            ),
            LeftOutKind.BUS_ACCESS: _("Lines with a saved bus connection"),
            LeftOutKind.IP_ROUTING: _("Multicast address or key of the IP routing"),
            LeftOutKind.FUNCTIONS: _("Functions"),
            LeftOutKind.TRADES: _("Trades"),
            LeftOutKind.COMPLETION_STATUS: _(
                "Areas, lines, devices and rooms with a completion status"
            ),
            LeftOutKind.BCU_KEY: _("The project's own BCU key"),
            LeftOutKind.POINT_TO_POINT: _("Secure point-to-point links"),
            LeftOutKind.DEVICE_CERTIFICATES: _("Device certificates"),
            LeftOutKind.USER_FILES: _("Attached files"),
            LeftOutKind.PROJECT_DETAILS: _(
                "Project details (project and contract number, end date, tags, to-do and "
                "history entries)"
            ),
        }

    @property
    def MYKNX_DONGLE_EXISTS_TITLE(self) -> str:
        return _("Project Already in the Store")

    @property
    def MYKNX_DONGLE_EXISTS_PROMPT(self) -> str:
        return _(
            "A project folder '{pid}' already exists in this ETS ProjectStore. Overwrite it, "
            "or add it as a separate copy?"
        )

    @property
    def MYKNX_DONGLE_OVERWRITE(self) -> str:
        return _("Overwrite")

    @property
    def MYKNX_DONGLE_NEW_COPY(self) -> str:
        return _("Add Copy")

    @property
    def MYKNX_DONGLE_COPY_SUFFIX(self) -> str:
        return _("XKNX Export")

    @property
    def MYKNX_DONGLE_STEPS(self) -> str:
        return _(
            "Re-license the project through your own licensed ETS, which re-signs the copy with "
            "your dongle license:\n"
            "\n"
            "ETS 6 - use the local project store:\n"
            "1. Click 'Export to ProjectStore'. It writes the project's 'P-XXXX' folder "
            "straight into your ETS 6 project store. If ETS is not installed on this computer, you "
            "are asked for the store folder (or any folder you then copy over manually). The "
            "project password does not protect this folder: the keys of secured group addresses "
            "can be read in it.\n"
            "2. The export needs your 'installer.guid' from C:\\ProgramData\\KNX\\ETS6\\Installer. "
            "If it cannot be found automatically, you are asked to select it.\n"
            "3. Restart ETS 6 - the project appears in the project overview.\n"
            "4. Make a copy of it there (Copy in the overview). The copy is re-signed with your "
            "license - open it, then use or export it normally.\n"
            "\n"
            "This is bounded by the device-per-project limit of your license."
        )

    @property
    def FILE_DIALOG_KNXPROJ_SAVE_TITLE(self) -> str:
        return _("Export ETS Project")

    @property
    def FILE_DIALOG_GA_EXPORT_SAVE_TITLE(self) -> str:
        return _("Export Group Addresses")

    @property
    def MENU_LOAD_PRODUCT(self) -> str:
        return _("Load KNX Product (.knxprod/.vd1-.vd5)…")

    @property
    def MENU_LOAD_FROM_URL(self) -> str:
        return _("Load Products from URL or Folder…")

    @property
    def MENU_LOAD_FROM_URL_FILES(self) -> str:
        return _("Load Products from URL or Files…")

    @property
    def URL_PROMPT_TITLE(self) -> str:
        return _("Load Products from URL or Folder")

    @property
    def URL_PROMPT_TITLE_FILES(self) -> str:
        return _("Load Products from URL or Files")

    @property
    def URL_PROMPT_HINT(self) -> str:
        return _(
            "Paste an OpenKNX GitHub release URL (the release page works — the .zip asset is found "
            "automatically). A direct .knxprod or KNX product XML link also works.\n"
            "\n"
            "Examples:\n"
            "  https://github.com/OpenKNX/OAM-RaumController/releases/tag/v5.4.3\n"
            "  https://github.com/OpenKNX/OAM-RaumController/releases/latest"
        )

    @property
    def URL_PROMPT_FOLDER_HINT(self) -> str:
        return _(
            "Or choose a local folder with product files (.knxprod, .vd1-.vd5, .zip with such files, "
            "OpenKNX release .zip, or KNX product XML) to import all of them."
        )

    @property
    def URL_PROMPT_BROWSE_FOLDER(self) -> str:
        return _("Choose Folder…")

    @property
    def URL_PROMPT_FILES_HINT(self) -> str:
        return _(
            "Or upload product files (.knxprod, .vd1-.vd5, .zip with such files, OpenKNX release "
            ".zip, or KNX product XML) from this computer to import all of them."
        )

    @property
    def URL_PROMPT_CHOOSE_FILES(self) -> str:
        return _("Choose Files…")

    @property
    def URL_PROMPT_LOAD(self) -> str:
        return _("Load")

    @property
    def URL_PROMPT_CANCEL(self) -> str:
        return _("Cancel")

    @property
    def URL_DOWNLOADING(self) -> str:
        return _("Downloading and importing…")

    @property
    def URL_IMPORT_EMPTY(self) -> str:
        return _("Nothing new imported (already in the catalog)")

    @property
    def URL_IMPORT_FAILED(self) -> str:
        return _("Import from URL failed: {error}")

    @property
    def FOLDER_IMPORT_TITLE(self) -> str:
        return _("Choose a Folder with KNX Product Files")

    @property
    def FOLDER_IMPORTING(self) -> str:
        return _("Importing from folder…")

    @property
    def FOLDER_IMPORT_EMPTY(self) -> str:
        return _(
            "Nothing new imported from folder (no product files found, or already in the catalog)"
        )

    @property
    def FOLDER_IMPORT_FAILED(self) -> str:
        return _("Import from folder failed: {error}")

    @property
    def FILES_IMPORT_TITLE(self) -> str:
        return _("Choose KNX Product Files")

    @property
    def FILES_IMPORT_FILTER(self) -> str:
        return _("KNX Product Files (*.knxprod, *.vd1-*.vd5, *.zip, *.xml)")

    @property
    def FILES_IMPORTING(self) -> str:
        return _("Importing files…")

    @property
    def FILES_IMPORT_EMPTY(self) -> str:
        return _(
            "Nothing new imported from the files (no product files, or already in the catalog)"
        )

    @property
    def FILES_IMPORT_FAILED(self) -> str:
        return _("Import of the files failed: {error}")

    @property
    def MENU_EXIT(self) -> str:
        return _("Exit")

    @property
    def EXIT_PENDING_TITLE(self) -> str:
        return _("Operations Not Finished")

    @property
    def EXIT_PENDING_TEXT(self) -> str:
        return _(
            "Operations on the bus are still running or waiting. If you exit now, a running "
            "download stops partway and can leave its device partially loaded, and waiting "
            "operations are dropped."
        )

    @property
    def EXIT_PROGRAMMING_LED_ON(self) -> str:
        return _(
            "{device} did not confirm that its programming LED is off. If you exit now, it may "
            "stay on, and the device may take the next individual address that is assigned."
        )

    @property
    def EXIT_TASKS_TEXT(self) -> str:
        return _(
            "Tasks are still running. If you exit now, they are canceled, or finished first "
            "if they cannot be canceled:"
        )

    @property
    def EXIT_ENDING_TEXT(self) -> str:
        return _(
            "The editor exits once these tasks have ended. A task that does not end is cut off "
            "after a while."
        )

    @property
    def EXIT_ANYWAY(self) -> str:
        return _("Exit Anyway")

    @property
    def EXIT_KEEP_WORKING(self) -> str:
        return _("Keep Working")

    @property
    def MENU_EDIT(self) -> str:
        return _("Edit")

    @property
    def MENU_VIEW(self) -> str:
        return _("View")

    @property
    def MENU_RESTORE_LAYOUT(self) -> str:
        return _("Restore Default Layout")

    @property
    def MENU_SHOW_ALL(self) -> str:
        return _("Show All")

    @property
    def MENU_HIDE_ALL(self) -> str:
        return _("Hide All")

    @property
    def MENU_HIGHLIGHT_CHANGES(self) -> str:
        return _("Highlight Changes")

    @property
    def MENU_CONTEXT_HELP(self) -> str:
        return _("Context Help")

    @property
    def MENU_STATUS_BAR(self) -> str:
        return _("Status Bar")

    @property
    def SETTING_STATUS_FPS(self) -> str:
        return _("FPS in Status Bar")

    @property
    def SETTING_IDLING(self) -> str:
        return _("Enable Idling")

    @property
    def STATUS_ENABLE_IDLING(self) -> str:
        return _("Enable idling")

    @property
    def STATUS_FPS(self) -> str:
        return _("FPS: {fps:.1f}{idling}")

    @property
    def STATUS_IDLING(self) -> str:
        return _(" (Idling)")

    @property
    def SETTING_THEME(self) -> str:
        return _("Theme")

    @property
    def MENU_THEME_LIGHT(self) -> str:
        return _("Light Theme")

    @property
    def MENU_THEME_DARK(self) -> str:
        return _("Dark Theme")

    @property
    def SETTING_THEME_CUSTOMIZE(self) -> str:
        return _("Customize Theme…")

    @property
    def THEME_WINDOW_TITLE(self) -> str:
        return _("Customize Theme")

    @property
    def THEME_TAB_SIZES(self) -> str:
        return _("Sizes")

    @property
    def THEME_TAB_COLORS(self) -> str:
        return _("Colors")

    @property
    def THEME_TAB_RENDERING(self) -> str:
        return _("Rendering")

    @property
    def THEME_SECTION_ADJUSTMENTS(self) -> str:
        return _("Adjustments")

    @property
    def THEME_DEFAULT(self) -> str:
        return _("Theme Default")

    @property
    def THEME_RESET(self) -> str:
        return _("Reset to Theme")

    @property
    def THEME_ROUNDING(self) -> str:
        return _("Rounding")

    @property
    def THEME_SCROLLBAR_ROUNDING_RATIO(self) -> str:
        return _("Scrollbar Rounding Ratio")

    @property
    def THEME_OPACITY(self) -> str:
        return _("Opacity")

    @property
    def THEME_HUE(self) -> str:
        return _("Hue")

    @property
    def THEME_SATURATION(self) -> str:
        return _("Saturation")

    @property
    def THEME_BRIGHTNESS_WIDGETS(self) -> str:
        return _("Brightness of Controls")

    @property
    def THEME_BRIGHTNESS_BACKGROUNDS(self) -> str:
        return _("Brightness of Backgrounds")

    @property
    def THEME_BRIGHTNESS_TEXT(self) -> str:
        return _("Brightness of Text")

    @property
    def THEME_BRIGHTNESS_FIELDS(self) -> str:
        return _("Brightness of Input Fields")

    @property
    def THEME_SECTION_SPACING(self) -> str:
        return _("Spacing")

    @property
    def THEME_SECTION_BORDERS(self) -> str:
        return _("Borders")

    @property
    def THEME_SECTION_ALIGNMENT(self) -> str:
        return _("Alignment")

    @property
    def THEME_WINDOW_PADDING(self) -> str:
        return _("Window Padding")

    @property
    def THEME_FRAME_PADDING(self) -> str:
        return _("Field Padding")

    @property
    def THEME_CELL_PADDING(self) -> str:
        return _("Cell Padding")

    @property
    def THEME_ITEM_SPACING(self) -> str:
        return _("Item Spacing")

    @property
    def THEME_ITEM_INNER_SPACING(self) -> str:
        return _("Item Inner Spacing")

    @property
    def THEME_TOUCH_PADDING(self) -> str:
        return _("Extra Touch Padding")

    @property
    def THEME_INDENT(self) -> str:
        return _("Indent")

    @property
    def THEME_SCROLLBAR_SIZE(self) -> str:
        return _("Scrollbar Width")

    @property
    def THEME_GRAB_SIZE(self) -> str:
        return _("Minimum Slider Grip Size")

    @property
    def THEME_WINDOWS(self) -> str:
        return _("Windows")

    @property
    def THEME_CHILD_WINDOWS(self) -> str:
        return _("Child Windows")

    @property
    def THEME_POPUPS(self) -> str:
        return _("Popups")

    @property
    def THEME_FIELDS(self) -> str:
        return _("Fields")

    @property
    def THEME_TABS(self) -> str:
        return _("Tabs")

    @property
    def THEME_TAB_BAR(self) -> str:
        return _("Tab Bar")

    @property
    def THEME_SCROLLBARS(self) -> str:
        return _("Scrollbars")

    @property
    def THEME_SLIDER_GRIPS(self) -> str:
        return _("Slider Grips")

    @property
    def THEME_WINDOW_TITLE_ALIGN(self) -> str:
        return _("Window Title")

    @property
    def THEME_BUTTON_TEXT_ALIGN(self) -> str:
        return _("Button Text")

    @property
    def THEME_SELECTABLE_TEXT_ALIGN(self) -> str:
        return _("List Entry Text")

    @property
    def THEME_SEPARATOR_TEXT_ALIGN(self) -> str:
        return _("Separator Text")

    @property
    def THEME_FONT_SCALE(self) -> str:
        return _("Font Scale")

    @property
    def THEME_ANTI_ALIASED_LINES(self) -> str:
        return _("Anti-Aliased Lines")

    @property
    def THEME_ANTI_ALIASED_FILL(self) -> str:
        return _("Anti-Aliased Fills")

    @property
    def THEME_CURVE_ERROR(self) -> str:
        return _("Maximum Curve Tessellation Error")

    @property
    def THEME_CIRCLE_ERROR(self) -> str:
        return _("Maximum Circle Tessellation Error")

    @property
    def THEME_GLOBAL_OPACITY(self) -> str:
        return _("Global Opacity")

    @property
    def THEME_DISABLED_OPACITY(self) -> str:
        return _("Opacity of Disabled Items")

    @property
    def THEME_DEMO_WINDOW(self) -> str:
        return _("Show ImGui Demo Window")

    @property
    def THEME_FILTER_COLORS(self) -> str:
        return _("Filter colors")

    @property
    def MENU_UNDO(self) -> str:
        return _("Undo")

    @property
    def MENU_REDO(self) -> str:
        return _("Redo")

    @property
    def FILE_DIALOG_PRODUCT_TITLE(self) -> str:
        return _("Open KNX Product Archive")

    @property
    def FILE_DIALOG_UNAVAILABLE_TITLE(self) -> str:
        return _("File Dialog Unavailable")

    @property
    def FILE_DIALOG_UNAVAILABLE_TEXT(self) -> str:
        return _(
            "The file dialog cannot open. Required programs were not found:\n{programs}\n\n"
            "On Debian 13, run this command in a terminal, then restart XKNX Editor:\n"
            "{command}"
        )

    @property
    def FILE_DIALOG_PRODUCT_FILTER(self) -> str:
        return _("KNX Products (*.knxprod, *.vd1-*.vd5, *.zip)")

    @property
    def FILE_DIALOG_KNXPROJ_FILTER(self) -> str:
        return _("ETS Project (*.knxproj)")

    @property
    def FILE_DIALOG_ETS6_FILTER(self) -> str:
        return _("ETS 6 Project (*.knxproj)")

    @property
    def FILE_DIALOG_ETS5_FILTER(self) -> str:
        return _("ETS 5 Project (*.knxproj)")

    @property
    def FILE_DIALOG_GA_IMPORT_FILTER(self) -> str:
        return _("Group Address Exports (*.xml, *.csv)")

    @property
    def FILE_DIALOG_GA_EXPORT_FILTER(self) -> str:
        return _("Group Address Export (*.xml)")

    @property
    def FILE_DIALOG_PROJECT_TITLE(self) -> str:
        return _("Open XKNX Project")

    @property
    def FILE_DIALOG_PROJECT_SAVE_TITLE(self) -> str:
        return _("Save XKNX Project")

    @property
    def FILE_DIALOG_IMPORT_PROJECT_SAVE_TITLE(self) -> str:
        return _("Save Imported Project As")

    @property
    def FILE_DIALOG_SAVE_AS_TITLE(self) -> str:
        return _("Save Project As")

    @property
    def OVERWRITE_TITLE(self) -> str:
        return _("Replace File")

    @property
    def OVERWRITE_HEADING(self) -> str:
        return _("{name} already exists.")

    @property
    def OVERWRITE_PROMPT(self) -> str:
        return _(
            "It is in {dir}. Replacing it overwrites its current content; this cannot be undone."
        )

    @property
    def OVERWRITE_PROJECT_PROMPT(self) -> str:
        """Before a project file is replaced. ``menu``: the menu command that shows the backups."""
        return _(
            "It is in {dir}. The project in it is kept as a backup before it is replaced. You can restore it there afterwards: {menu}"
        )

    @property
    def BTN_OVERWRITE(self) -> str:
        return _("Replace")

    @property
    def FILE_DIALOG_PROJECT_FILTER(self) -> str:
        return _("XKNX Project (*.xknx)")

    @property
    def FILE_DIALOG_OPEN_FILTER(self) -> str:
        return _("Projects (*.xknx, *.knxproj, *.xml, *.csv)")

    @property
    def PROGRESS_TITLE(self) -> str:
        return _("Working…")

    @property
    def IMPORT_PROGRESS_TEXT(self) -> str:
        return _("Importing project — this can take a while for large projects.")

    @property
    def PROGRESS_PREPARING_VIEWS(self) -> str:
        return _("Preparing the views…")

    @property
    def PROGRESS_LOAD_KNXPROD(self) -> str:
        return _("Loading product catalog…")

    @property
    def PROGRESS_CONVERT_VD(self) -> str:
        return _("Converting product database…")

    @property
    def PROGRESS_APPLICATION_PROGRAMS(self) -> str:
        return _("{done}/{total} application programs")

    @property
    def IMPORT_FAILED_TITLE(self) -> str:
        return _("Import Failed")

    @property
    def IMPORT_FAILED(self) -> str:
        return _("The ETS project {file} could not be opened.")

    @property
    def IMPORT_FAILED_IMPORTED(self) -> str:
        return _("The ETS project {file} was imported, but not without an error.")

    @property
    def IMPORT_FAILED_DAMAGED(self) -> str:
        return _(
            "The file is damaged or incomplete, for example because it was not downloaded completely. Get it again, or export it from ETS again."
        )

    @property
    def IMPORT_FAILED_NO_PROJECT(self) -> str:
        return _(
            "There is no ETS project in this file. Choose a .knxproj file exported from ETS."
        )

    @property
    def IMPORT_FAILED_UNREADABLE(self) -> str:
        return _(
            "The file cannot be read. Check that it is still there, that its drive is connected and that you are allowed to open it."
        )

    @property
    def IMPORT_FAILED_REPLACES_SOURCE(self) -> str:
        return _(
            "The new project would replace the file it is imported from. Choose another name for it."
        )

    @property
    def IMPORT_FAILED_NOT_SAVED(self) -> str:
        return _(
            "The new project cannot be saved as {path}. Check that the disk is not full, that no other program is using the file and that you are allowed to write to the folder, or choose another folder."
        )

    @property
    def IMPORT_FAILED_UNEXPECTED(self) -> str:
        return _(
            'An unexpected error occurred. Try again. If it happens again, please report it with "{menu}".'
        )

    @property
    def IMPORT_FAILED_AFTERWARDS(self) -> str:
        return _(
            "The new project was saved, but an unexpected error occurred afterwards. Check that the project is complete."
        )

    @property
    def IMPORT_FAILED_KEPT(self) -> str:
        return _(
            "The project file {path} could not be put back as it was before. What was there is kept as {kept}."
        )

    @property
    def IMPORT_FAILED_UNFINISHED(self) -> str:
        return _("An unfinished project file is left at {path}. You can delete it.")

    @property
    def IMPORT_FAILED_NOT_REOPENED(self) -> str:
        return _("The project that was open before could not be opened again: {path}")

    @property
    def IMPORT_FAILED_OPEN_NOW(self) -> str:
        return _("The project open now: {path}")

    @property
    def IMPORT_FAILED_NONE_OPEN(self) -> str:
        return _("No project is open now.")

    @property
    def IMPORT_FAILED_DETAILS(self) -> str:
        return _("Details: {error}")

    @property
    def IMPORT_CANCELLED(self) -> str:
        return _("Import cancelled, nothing was imported")

    @property
    def IMPORT_DEST_CANCELLED(self) -> str:
        return _(
            "Nothing was opened. Importing needs a location for the new project file."
        )

    def KNXPROD_IMPORT_ALL_NEW(self, count: int) -> str:
        return _.plural(
            "Imported {count} new product version from {name}:",
            "Imported {count} new product versions from {name}:",
            count,
        )

    def KNXPROD_IMPORT_NONE_NEW(self, count: int) -> str:
        return _.plural(
            "{count} product version from {name}, already in the catalog:",
            "{count} product versions from {name}, all already in the catalog:",
            count,
        )

    @property
    def KNXPROD_IMPORT_SOME_NEW(self) -> str:
        """Put together from KNXPROD_IMPORT_VERSIONS and KNXPROD_IMPORT_NEW_OF_THEM."""
        return _("Imported {versions} from {name}, {new}:")

    def KNXPROD_IMPORT_VERSIONS(self, count: int) -> str:
        return _.plural("{count} product version", "{count} product versions", count)

    def KNXPROD_IMPORT_NEW_OF_THEM(self, count: int) -> str:
        return _.plural("{count} of them new", "{count} of them new", count)

    @property
    def KNXPROD_DETAIL_SECURE(self) -> str:
        return _("KNX Secure")

    @property
    def KNXPROD_DETAIL_RAIL(self) -> str:
        return _("DIN rail")

    @property
    def KNXPROD_DETAIL_FLUSH(self) -> str:
        return _("Flush-mounted")

    @property
    def KNXPROD_DETAIL_REGISTERED(self) -> str:
        return _("Registered: {info}")

    @property
    def KNXPROD_COL_MANUFACTURER(self) -> str:
        return _("Manufacturer")

    @property
    def KNXPROD_COL_PRODUCT(self) -> str:
        return _("Product")

    @property
    def KNXPROD_COL_ORDER(self) -> str:
        return _("Order no.")

    @property
    def KNXPROD_COL_APPLICATION(self) -> str:
        return _("Application")

    @property
    def KNXPROD_COL_VERSION(self) -> str:
        return _("Version")

    @property
    def KNXPROD_COL_MASK(self) -> str:
        return _("Mask")

    @property
    def KNXPROD_COL_HARDWARE(self) -> str:
        return _("Hardware")

    @property
    def KNXPROD_COL_REGISTERED(self) -> str:
        return _("Registered")

    @property
    def KNXPROD_COL_STATUS(self) -> str:
        return _("Status")

    @property
    def KNXPROD_STATUS_NEW(self) -> str:
        return _("New")

    @property
    def KNXPROD_STATUS_EXISTING(self) -> str:
        return _("In catalog")

    @property
    def KNXPROD_STATUS_NOT_IMPORTED(self) -> str:
        return _("Not imported")

    @property
    def KNXPROD_STATUS_NO_PROGRAM(self) -> str:
        return _("Program missing")

    @property
    def KNXPROD_IMPORT_NO_PRODUCTS(self) -> str:
        return _("No products found in {name}, nothing was imported")

    @property
    def KNXPROD_IMPORT_FAILED(self) -> str:
        return _("Import of {name} failed: {error}")

    @property
    def KNXPROD_IMPORT_SKIPPED(self) -> str:
        return _("Files not imported ({count}):")

    @property
    def KNXPROD_IMPORT_NONE_INSIDE(self) -> str:
        return _("No products found in it")

    @property
    def KNXPROD_IMPORT_NO_PASSWORD(self) -> str:
        return _("No password was entered")

    @property
    def ZIP_HOLDS_PROJECT(self) -> str:
        return _(
            "This is an ETS project, not a product file. Open it in the File menu (if it is in a "
            "ZIP, unpack it first)."
        )

    @property
    def ZIP_IN_ZIP(self) -> str:
        return _("A ZIP inside a ZIP is not read. Unpack the outer one first.")

    @property
    def ZIP_TOO_LARGE(self) -> str:
        return _("Too large to be unpacked here. Unpack the ZIP first.")

    @property
    def ZIP_PASSWORD(self) -> str:
        return _("The ZIP is protected with a password. Unpack it first.")

    @property
    def KNXPROD_IMPORT_TITLE(self) -> str:
        return _("Product Catalog Import")

    @property
    def PROGRESS_OPEN_PROJECT(self) -> str:
        return _("Opening project…")

    @property
    def PROGRESS_PROJECT_PRODUCTS(self) -> str:
        return _("Importing the project's product data…")

    @property
    def PROGRESS_PROJECT_PRODUCTS_COUNT(self) -> str:
        return _(
            "Importing the project's product data: {done} of {total} application programs"
        )

    @property
    def PROGRESS_PROJECT_PRODUCTS_NOTE(self) -> str:
        return _(
            "This is done once on this computer, for the products its catalog does not have yet. "
            "For a large project it can take a few minutes."
        )

    @property
    def PROGRESS_IMPORT_GA_EXPORT(self) -> str:
        return _("Importing group addresses…")

    @property
    def PROGRESS_LANGUAGE(self) -> str:
        return _("Switching language…")

    @property
    def PROGRESS_CANCELLING(self) -> str:
        return _("Cancelling…")

    @property
    def IMPORT_PASSWORD_TITLE(self) -> str:
        return _("Project Password")

    @property
    def IMPORT_PASSWORD_PROMPT(self) -> str:
        return _("This ETS project is password protected. Enter its password:")

    @property
    def IMPORT_PASSWORD_WRONG(self) -> str:
        return _("Wrong password, please try again.")

    @property
    def VD_PASSWORD_TITLE(self) -> str:
        return _("Product Database Password")

    @property
    def VD_PASSWORD_PROMPT(self) -> str:
        return _(
            "This product database is password-protected. Enter its password to import it:"
        )

    @property
    def VD_PASSWORD_HINT(self) -> str:
        return _(
            "These files use a fixed, publicly documented password, for example here:"
        )

    @property
    def OPEN_PASSWORD_PROMPT(self) -> str:
        return _(
            "This project is protected with a password. Enter it to open the project:"
        )

    @property
    def NEW_PASSWORD_PROMPT(self) -> str:
        return _(
            "This project contains KNX Secure keys. Set a project password to protect them; the "
            "project can then only be opened with it."
        )

    @property
    def PASSWORD_LABEL(self) -> str:
        return _("Password")

    @property
    def PASSWORD_REPEAT_LABEL(self) -> str:
        return _("Repeat Password")

    @property
    def PASSWORD_MISMATCH(self) -> str:
        return _("The passwords do not match.")

    @property
    def PROGRESS_CREATE_PROJECT(self) -> str:
        return _("Creating the project…")

    @property
    def PROGRESS_SAVE_AS(self) -> str:
        return _("Saving the project…")

    @property
    def PROGRESS_PROTECT_PROJECT(self) -> str:
        return _("Protecting the project with the password…")

    @property
    def BTN_OK(self) -> str:
        return _("OK")

    @property
    def BTN_CANCEL(self) -> str:
        return _("Cancel")

    # --- update check ---------------------------------------------------
    @property
    def MENU_CHECK_UPDATES(self) -> str:
        return _("Check for Updates")

    @property
    def SETTING_UPDATE_CHECK(self) -> str:
        return _("Check for Updates on Startup")

    @property
    def SETTING_MEMORY_USE(self) -> str:
        return _("Memory Use")

    @property
    def SETTING_MEMORY_USE_HINT(self) -> str:
        return _(
            "How much stays loaded to switch between devices quickly. Automatic sizes it "
            "from the memory free at the start; Low suits a small computer such as a "
            "Raspberry Pi, High a computer with plenty of memory."
        )

    @property
    def MEMORY_USE_AUTOMATIC(self) -> str:
        return _("Automatic")

    @property
    def MEMORY_USE_LOW(self) -> str:
        return _("Low")

    @property
    def MEMORY_USE_HIGH(self) -> str:
        return _("High")

    @property
    def SETTING_OPEN_LAST_PROJECT(self) -> str:
        return _("Open Last Project on Startup")

    @property
    def SETTING_OPEN_LAST_PROJECT_HINT(self) -> str:
        return _(
            "When no project is given at the start, opens the project that was open last. "
            "A protected project asks for its password, unless --password-file gives it."
        )

    @property
    def SETTING_DESCRIPTION_FIRST(self) -> str:
        return _("Show the description of a device before its name")

    @property
    def SETTING_DESCRIPTION_FIRST_HINT(self) -> str:
        return _("In Topology and Buildings.")

    @property
    def UPDATE_TITLE(self) -> str:
        return _("Update Available")

    @property
    def UPDATE_AVAILABLE(self) -> str:
        return _("Version {latest} is available. You have {current}.")

    @property
    def UPDATE_UP_TO_DATE(self) -> str:
        return _("You are up to date (version {version}).")

    @property
    def UPDATE_DOWNLOAD(self) -> str:
        return _("Download")

    @property
    def UPDATE_INSTALL(self) -> str:
        return _("Install Update")

    @property
    def UPDATE_INSTALL_HINT(self) -> str:
        return _(
            "Install Update downloads the update, closes XKNX Editor and starts it again "
            "with the open project."
        )

    @property
    def UPDATE_HOME_ASSISTANT_INTEGRATION(self) -> str:
        # The update dialog inside Home Assistant's integration, which installs the editor.
        return _(
            "Home Assistant updates XKNX Editor with its integration: check Home Assistant for "
            "an update of the XKNX Editor integration. It may follow this release a little later."
        )

    @property
    def PROGRESS_DOWNLOAD_UPDATE(self) -> str:
        return _("Downloading the update…")

    @property
    def UPDATE_DOWNLOAD_PROGRESS(self) -> str:
        return _("{done} of {total} MB")

    @property
    def UPDATE_SKIP(self) -> str:
        return _("Skip This Version")

    @property
    def UPDATE_LATER(self) -> str:
        return _("Later")

    @property
    def UPDATE_NOTES_HEADER(self) -> str:
        return _("Release Notes:")

    @property
    def ABOUT_LICENSE(self) -> str:
        return _("License: GPL-2.0-only")

    @property
    def ABOUT_WEBSITE(self) -> str:
        return _("Website:")

    # --- compact project ------------------------------------------------
    @property
    def MENU_COMPACT_PROJECT(self) -> str:
        return _("Compact Project…")

    @property
    def COMPACT_TITLE(self) -> str:
        return _("Compact Project")

    @property
    def PROGRESS_COMPACT_ANALYSE(self) -> str:
        return _("Analysing project…")

    @property
    def PROGRESS_COMPACT(self) -> str:
        return _("Compacting project…")

    @property
    def COMPACT_STEP_DEVICES(self) -> str:
        return _("Analysing devices")

    @property
    def COMPACT_STEP_ANALYSE(self) -> str:
        return _("Analysing product data ({manufacturer})")

    @property
    def COMPACT_STEP_REMOVE(self) -> str:
        return _("Removing unused product data ({manufacturer})")

    @property
    def COMPACT_STEP_STORE(self) -> str:
        return _("Saving product data")

    @property
    def COMPACT_STEP_VACUUM(self) -> str:
        return _("Compacting project file")

    @property
    def COMPACT_INTRO(self) -> str:
        return _(
            "The following product data is not used by any device in this project and will be "
            "removed:"
        )

    @property
    def COMPACT_NOTHING_UNUSED(self) -> str:
        return _(
            "All product data in this project is used by its devices, nothing to remove. The "
            "project file can still be compacted to free unused space."
        )

    @property
    def COMPACT_APPLICATIONS(self) -> str:
        return _("Application Programs")

    @property
    def COMPACT_PRODUCTS(self) -> str:
        return _("Device Types (Products)")

    @property
    def COMPACT_HARDWARE(self) -> str:
        return _("Hardware")

    @property
    def COMPACT_MANUFACTURERS(self) -> str:
        return _("Manufacturers")

    @property
    def COMPACT_CATALOG_ITEMS(self) -> str:
        return _("Catalog Entries")

    @property
    def COMPACT_BAGGAGES(self) -> str:
        return _("Help and Plug-in Files")

    @property
    def COMPACT_DETAILS(self) -> str:
        return _("Details")

    @property
    def COMPACT_SIZE_NOW(self) -> str:
        return _("Current File Size")

    @property
    def COMPACT_SIZE_ESTIMATE(self) -> str:
        return _("Estimated Size Afterwards")

    @property
    def COMPACT_WARNING(self) -> str:
        return _(
            "This cannot be undone. Removed product data has to be imported again if these "
            "products are added to the project later."
        )

    @property
    def COMPACT_CONFIRM(self) -> str:
        return _("Compact")

    @property
    def COMPACT_RESULT_TITLE(self) -> str:
        return _("Project Compacted")

    @property
    def COMPACT_RESULT_TEXT(self) -> str:
        return _("The project file was compacted.")

    @property
    def COMPACT_SIZE_BEFORE(self) -> str:
        return _("Size before")

    @property
    def COMPACT_SIZE_AFTER(self) -> str:
        return _("Size after")

    @property
    def COMPACT_CANCELLED(self) -> str:
        return _("Compacting cancelled, the project was not changed")

    @property
    def COMPACT_CHANGED(self) -> str:
        return _(
            "The project was changed meanwhile and more would be removed now. Nothing was "
            "removed yet, please check the list again."
        )

    @property
    def COMPACT_CLOSE(self) -> str:
        return _("Close")

    @property
    def EXPORT_REMOVE_UNUSED(self) -> str:
        return _("Remove unused product data")

    @property
    def EXPORT_REMOVE_UNUSED_HELP(self) -> str:
        return _("(only in the export, the project stays unchanged)")

    @property
    def DOCK_HIDE_TAB_BAR(self) -> str:
        return _("Hide Tab Bar")

    @property
    def LINK_OPEN(self) -> str:
        return _("Open {url}")

    @property
    def LINK_COPY(self) -> str:
        return _("Copy Link")

    @property
    def WEB_LOGIN_HINT(self) -> str:
        return _("Enter the password for access to the editor.")

    @property
    def WEB_LOGIN_PASSWORD(self) -> str:
        return _("Password")

    @property
    def WEB_LOGIN_BUTTON(self) -> str:
        return _("Sign In")

    @property
    def WEB_LOGIN_WRONG(self) -> str:
        return _("Wrong password.")

    @property
    def WEB_RECONNECTING(self) -> str:
        return _("Disconnected. Reconnecting…")

    @property
    def WEB_DENIED(self) -> str:
        return _("Access denied. Please sign in again.")

    @property
    def WEB_DRAWING_LOST(self) -> str:
        return _(
            "The browser stopped showing the editor. Load the page again if it does not come back by itself."
        )

    @property
    def WEB_RELOAD(self) -> str:
        return _("Reload Page")

    @property
    def WEB_UPLOAD(self) -> str:
        return _("Upload from This Computer…")

    @property
    def WEB_DROP_HINT(self) -> str:
        return _("Or drop files here.")

    @property
    def WEB_SERVER_FILES(self) -> str:
        return _("Files on the Server")

    @property
    def WEB_NO_FILES(self) -> str:
        return _("No files yet.")

    def WEB_FILES_HIDDEN(self, count: int) -> str:
        return _.plural(
            "{count} file of another file type is not shown.",
            "{count} files of other file types are not shown.",
            count,
        )

    @property
    def WEB_NO_FOLDERS(self) -> str:
        return _("No folders here.")

    @property
    def WEB_FOLDER_UNREADABLE(self) -> str:
        return _("This folder cannot be read.")

    @property
    def WEB_NO_SUCH_FOLDER(self) -> str:
        return _("There is no folder {name} here.")

    @property
    def WEB_FOLDER_HINT(self) -> str:
        return _("Without a name, the folder shown is selected.")

    @property
    def WEB_NOT_DOWNLOADED(self) -> str:
        return _("{name} cannot be downloaded: {error}")

    @property
    def WEB_OPEN(self) -> str:
        return _("Open")

    @property
    def WEB_SAVE(self) -> str:
        return _("Save")

    @property
    def WEB_SELECT(self) -> str:
        return _("Select")

    @property
    def WEB_FILE_NAME(self) -> str:
        return _("File Name")

    @property
    def WEB_FOLDER_NAME(self) -> str:
        return _("Folder Name")

    @property
    def WEB_FILE_TYPE(self) -> str:
        return _("File Type")

    @property
    def WEB_DOWNLOAD_AFTER(self) -> str:
        return _("Download to this computer")

    @property
    def WEB_UPLOADING(self) -> str:
        return _("Uploading {name}…")

    @property
    def WEB_UPLOAD_FAILED(self) -> str:
        return _("Upload failed: {error}")

    @property
    def WEB_DOWNLOAD(self) -> str:
        return _("Download")

    @property
    def WEB_DELETE(self) -> str:
        return _("Delete")

    @property
    def WEB_DELETE_TITLE(self) -> str:
        return _("Delete File")

    @property
    def WEB_DELETE_HINT(self) -> str:
        return _("Delete from the server")

    @property
    def WEB_DELETE_QUESTION(self) -> str:
        return _("Delete {name} from the server? This cannot be undone.")

    @property
    def WEB_FILE_IN_USE(self) -> str:
        return _("{name} belongs to the open project and is not deleted.")

    @property
    def WEB_DELETE_FAILED(self) -> str:
        return _("{name} could not be deleted: {error}")

    @property
    def WEB_NAME_REFUSED(self) -> str:
        return _("{name} cannot be used here. Choose another name.")

    @property
    def WEB_SHOW(self) -> str:
        return _("Show")

    @property
    def WEB_FOLDER_TITLE(self) -> str:
        return _("Folder on the Server")

    @property
    def WEB_VIEW_ONLY(self) -> str:
        return _("View only: another browser controls the editor.")

    @property
    def WEB_TAKE_CONTROL(self) -> str:
        return _("Take Control")

    @property
    def WEB_COL_NAME(self) -> str:
        return _("Name")

    @property
    def WEB_COL_SIZE(self) -> str:
        return _("Size")

    @property
    def WEB_COL_MODIFIED(self) -> str:
        return _("Modified")

    @property
    def WEB_LINK_BLOCKED(self) -> str:
        return _("The browser did not open it by itself.")

    @property
    def WEB_DOWNLOAD_STARTED(self) -> str:
        return _("Download started: {name}")

    @property
    def WEB_DOWNLOAD_FAILED(self) -> str:
        return _("{name} was saved, but cannot be downloaded: {error}")

    @property
    def WEB_CHOOSE_FILE(self) -> str:
        return _("Choose File…")

    @property
    def WEB_FILE_READY(self) -> str:
        return _("{name} is ready.")

    @property
    def WEB_OPEN_LINK(self) -> str:
        return _("Open Link")


class _CombinedStrings(BaseStrings, MenuStrings):
    pass

    @property
    def UPDATE_CHECKING(self) -> str:
        return _("Checking for updates…")

    @property
    def UPDATE_CHECK_FAILED(self) -> str:
        return _("The check for updates failed: {error}")

    @property
    def GA_EXPORT_EMPTY(self) -> str:
        return _("The project has no group addresses to export.")

    @property
    def BTN_CLEAR_CACHE(self) -> str:
        return _("Clear Cache…")

    @property
    def CLEAR_CACHE_TITLE(self) -> str:
        return _("Clear Cache")

    @property
    def CLEAR_CACHE_CONFIRM(self) -> str:
        return _("Clear Cache")

    @property
    def CLEAR_CACHE_TEXT(self) -> str:
        return _(
            "The cache holds {size} of parsed product data and of documentation fetched for the AI tools. All of it is made again when needed; afterwards only the first use of each product takes longer."
        )

    @property
    def CLEAR_CACHE_DONE(self) -> str:
        return _("Cache cleared, {size} freed")

    @property
    def DATA_SECURE_DEVICE(self) -> str:
        return _("KNX Secure")

    @property
    def MENU_ZOOM_IN(self) -> str:
        return _("Zoom In")

    @property
    def MENU_ZOOM_OUT(self) -> str:
        return _("Zoom Out")

    @property
    def MENU_ZOOM_RESET(self) -> str:
        return _("Reset Zoom")

    @property
    def WEB_CUT(self) -> str:
        return _("Cut")

    @property
    def WEB_COPY(self) -> str:
        return _("Copy")

    @property
    def WEB_PASTE(self) -> str:
        return _("Paste")

    @property
    def WEB_SELECT_ALL(self) -> str:
        return _("Select All")

    @property
    def WEB_PASTE_HINT(self) -> str:
        return _("Long-press in the field below and choose Paste.")

    @property
    def WEB_LOGIN_LOCKED(self) -> str:
        return _("Too many wrong passwords. Please try again in a few minutes.")

    @property
    def WEB_PORT_IN_USE(self) -> str:
        return _(
            "Port {port} is already in use by another program, so the browser UI cannot start there. Start it with another port (e.g. --web={example}) or without a port to take a free one."
        )

    @property
    def WEB_START_FAILED(self) -> str:
        return _("The browser UI could not start: {error}")

    @property
    def TRAY_OPEN_IN_BROWSER(self) -> str:
        return _("Open in Browser")

    @property
    def TRAY_STOP(self) -> str:
        return _("Stop XKNX Editor")

    @property
    def EDITOR_RUNNING_TITLE(self) -> str:
        return _("XKNX Editor Already Running")

    @property
    def EDITOR_RUNNING_TEXT(self) -> str:
        return _(
            "XKNX Editor is already running on this computer. Switch to it, or start another one, "
            "e.g. to work on a second project or with another bus connection."
        )

    @property
    def EDITOR_WINDOW(self) -> str:
        return _("Window")

    @property
    def EDITOR_BROWSER(self) -> str:
        return _("Browser UI ({url})")

    @property
    def EDITOR_NO_PROJECT(self) -> str:
        return _("No project open")

    @property
    def EDITOR_ENTRY(self) -> str:
        return _("{kind}: {project}")

    @property
    def EDITOR_ENTRY_WRITES_BLOCKED(self) -> str:
        return _("{kind}: {project}, bus writes blocked")

    @property
    def EDITOR_WRITES_NOT_BLOCKED(self) -> str:
        return _(
            "Started now, this editor writes to the bus, unlike an editor above that blocks bus "
            "writes. To block them in this one too, start it with --no-bus-writes or turn on "
            "Block Bus Writes in Settings > Connection."
        )

    @property
    def EDITOR_SWITCH(self) -> str:
        return _("Switch to It")

    @property
    def EDITOR_START_ANOTHER(self) -> str:
        return _("Start Another")

    @property
    def EDITOR_GONE(self) -> str:
        return _("That XKNX Editor has ended in the meantime.")

    @property
    def EDITOR_NO_ANSWER(self) -> str:
        return _("That XKNX Editor does not answer.")

    @property
    def FILE_WAITS_FOR_BUS(self) -> str:
        return _("{name} opens once the operations on the bus have ended.")

    @property
    def FILES_NOT_OPENED(self) -> str:
        return _("Not opened, as only one project can be open at a time: {names}")

    @property
    def PROJECT_ELSEWHERE_TITLE(self) -> str:
        return _("Project Already Open")

    @property
    def PROJECT_OPEN_ANYWAY(self) -> str:
        return _("Open Anyway")

    @property
    def LANGUAGE_ITEM(self) -> str:
        return _("{name} ({native})")

    @property
    def SETTING_PRODUCT_LANGUAGE(self) -> str:
        return _("Preferred Product Language")


S = _CombinedStrings()
