"""Wake the browser frame loop from a worker thread."""


def wake_frame() -> None:
    """Request a frame if the browser UI is running."""
    from editor_gui.web import active_hub

    if active_hub is not None:
        active_hub.wake.set()
