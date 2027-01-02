# Command Palette

**Command palette** (`app/palette.py::_render_command_palette`, `Ctrl+P`): every item of the menus that can run now, recent files, settings, languages, panels with their tabs, and the project's devices, building parts, functions and group addresses (`app/palette_project.py`), found by each word of their name, place or description (listed in this order, an entry named exactly as typed first, so Enter does not run what only its place finds).

`app/palette_search.py` compares each entry once per query, not per frame.

A plugin's menu is listed through its `menu_actions()` (`widgets/menu_action.py`), a panel's tabs through `tabs()`/`open_tab()` (`widgets/tab_request.py`).
