"""What is drawn while the window is minimized: the same as before, at its last size."""

from __future__ import annotations

from imgui_bundle import hello_imgui, imgui

_NO_SIZE = imgui.ImVec2(0.0, 0.0)


class _LastSize:
    """Windows gives a minimized window the size 0, and imgui then hides the docked panels: a field
    in use would lose the text typed into it, as it is not drawn any more. So the frame gets the
    size the window had, once imgui took over the current one."""

    def __init__(self) -> None:
        # The size of the window, and where its content is without the menu bar.
        self._size: tuple[float, float] | None = None
        self._work = (0.0, 0.0, 0.0, 0.0)
        self._minimized = False

    def after_new_frame(self) -> None:
        viewport = imgui.get_main_viewport()
        width, height = viewport.size.x, viewport.size.y
        self._minimized = width <= 0 or height <= 0
        if not self._minimized:
            pos, size = viewport.work_pos, viewport.work_size
            self._size = (width, height)
            self._work = (pos.x, pos.y, size.x, size.y)
        elif self._size is not None:
            viewport.size = imgui.ImVec2(*self._size)
            viewport.work_pos = imgui.ImVec2(*self._work[:2])
            viewport.work_size = imgui.ImVec2(*self._work[2:])
            imgui.get_io().display_size = imgui.ImVec2(*self._size)

    def before_render(self) -> None:
        """Nothing goes to the graphics card, as there is nothing to show it in."""
        if self._minimized:
            imgui.get_main_viewport().size = _NO_SIZE
            imgui.get_io().display_size = _NO_SIZE


def draw_while_minimized(runner_params: hello_imgui.RunnerParams) -> None:
    """Let the app go on in a minimized window as in one behind another window."""
    callbacks = runner_params.callbacks
    after_new_frame = callbacks.post_new_frame or _nothing
    before_render = callbacks.before_imgui_render or _nothing
    last = _LastSize()

    def post_new_frame() -> None:
        last.after_new_frame()
        after_new_frame()

    def before_imgui_render() -> None:
        before_render()
        last.before_render()

    callbacks.post_new_frame = post_new_frame
    callbacks.before_imgui_render = before_imgui_render


def _nothing() -> None:
    pass
