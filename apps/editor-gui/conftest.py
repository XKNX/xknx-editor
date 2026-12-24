"""Keep GUI tests off the developer's desktop."""

from collections.abc import Iterator
from typing import Never

import pytest
from imgui_bundle import portable_file_dialogs as pfd


@pytest.fixture(scope="session", autouse=True)
def no_desktop_dialogs() -> Iterator[None]:
    def blocked(*args: object, **kwargs: object) -> Never:
        raise AssertionError("Mock the native dialog or notification in this test")

    with pytest.MonkeyPatch.context() as patch:
        # The portal tests supply their own private session bus.
        patch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/nonexistent")
        for name in ("open_file", "save_file", "select_folder", "message", "notify"):
            patch.setattr(pfd, name, blocked)
        yield


@pytest.fixture(autouse=True)
def no_tasks_of_other_tests() -> Iterator[None]:
    """A task a test never ends is not asked about at the exit in the next one."""
    from editor_gui import running_tasks

    yield
    running_tasks._running.clear()  # pyright: ignore[reportPrivateUsage]
