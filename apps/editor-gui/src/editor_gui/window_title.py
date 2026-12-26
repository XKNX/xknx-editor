"""The main window: its title, changeable while the app runs, bringing it to the front, and the
keyboard layout its keys have."""

from __future__ import annotations

import ctypes
import os
from typing import cast

from imgui_bundle import hello_imgui

_glfw: ctypes.CDLL | None = None
_GLFW_ICONIFIED = 0x00020002
_GLFW_PRESS = 1
_title: str | None = None


def _library() -> ctypes.CDLL | None:
    """The GLFW library imgui_bundle created the window with (its path is set on import)."""
    global _glfw
    if _glfw is None:
        path = os.environ.get("PYGLFW_LIBRARY")
        if not path:
            return None
        try:
            _glfw = ctypes.CDLL(path)
        except OSError:
            return None
        _glfw.glfwSetWindowTitle.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        _glfw.glfwSetWindowTitle.restype = None
        for name in ("glfwRestoreWindow", "glfwShowWindow", "glfwFocusWindow"):
            getattr(_glfw, name).argtypes = [ctypes.c_void_p]
            getattr(_glfw, name).restype = None
        _glfw.glfwGetWindowAttrib.argtypes = [ctypes.c_void_p, ctypes.c_int]
        _glfw.glfwGetWindowAttrib.restype = ctypes.c_int
        _glfw.glfwPostEmptyEvent.argtypes = []
        _glfw.glfwPostEmptyEvent.restype = None
        _glfw.glfwGetKeyName.argtypes = [ctypes.c_int, ctypes.c_int]
        _glfw.glfwGetKeyName.restype = ctypes.c_char_p
        _glfw.glfwGetKey.argtypes = [ctypes.c_void_p, ctypes.c_int]
        _glfw.glfwGetKey.restype = ctypes.c_int
    return _glfw


def _window() -> int:
    # Missing from the imgui_bundle stubs; imgui_bundle.glfw_utils uses it the same way.
    return cast(
        "int",
        hello_imgui.get_glfw_window_address(),  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
    )


def key_name(place: int) -> str:
    """The character the keyboard layout has on the key at ``place`` (GLFW's code: the character a US
    keyboard has there), typed without Shift; "" when unknown. Call from the render thread."""
    try:
        library = _library() if _window() else None
    except RuntimeError:  # hello_imgui does not run
        return ""
    name = library.glfwGetKeyName(place, 0) if library is not None else None
    return name.decode("utf-8", "replace") if name else ""


def key_held(place: int) -> bool:
    """Whether the key at ``place`` (see :func:`key_name`) is held; call from the render thread."""
    window = _window()
    library = _library() if window else None
    return (
        library is not None
        and library.glfwGetKey(ctypes.c_void_p(window), place) == _GLFW_PRESS
    )


def bring_to_front() -> None:
    """Show the main window in front, restored when minimized; call from the render thread."""
    window = _window()
    library = _library() if window else None
    if library is None:
        return
    handle = ctypes.c_void_p(window)
    if library.glfwGetWindowAttrib(handle, _GLFW_ICONIFIED):
        library.glfwRestoreWindow(handle)
    library.glfwShowWindow(handle)
    library.glfwFocusWindow(handle)


def wake() -> None:
    """Let an idle render loop run its next frame now; callable from any thread. Without a window
    yet (or any more) nothing is idle."""
    try:
        library = _library() if _window() else None
    except RuntimeError:  # hello_imgui does not run
        return
    if library is not None:
        library.glfwPostEmptyEvent()


def set_window_title(title: str) -> None:
    """Set the main window's title; call from the render thread. No-op when unchanged."""
    global _title
    if title == _title:
        return
    window = _window()
    library = _library() if window else None
    if library is None:
        return
    library.glfwSetWindowTitle(ctypes.c_void_p(window), title.encode("utf-8"))
    _title = title
