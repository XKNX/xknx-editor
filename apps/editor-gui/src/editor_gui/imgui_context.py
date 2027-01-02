"""The Dear ImGui context of the frame being drawn."""

from imgui_bundle import imgui


def current_context() -> imgui.internal.Context:
    """The current context, for code that runs only while there is one (inside a frame)."""
    context = imgui.get_current_context()
    if context is None:
        raise RuntimeError("No ImGui context")
    return context
