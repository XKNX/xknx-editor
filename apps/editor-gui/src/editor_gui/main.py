"""Set up the editor process before importing the chosen user interface."""

import os
import sys

from editor_gui import cli, host, start_options
from editor_gui.certs import ensure_ca_bundle
from xknxeditor.app import interfaces
from xknxeditor.app.i18n import set_locale
from xknxeditor.app.languages import default_locale, set_product_language, supported
from xknxeditor.app.messages import S
from xknxeditor.app.regional import os_language
from xknxeditor.app.settings import load_settings
from xknxeditor.app.translation_files import compile_for_checkout


def _restore_subprocess_library_path() -> None:
    """PyInstaller's Linux bootloader prepends the bundle directory to ``LD_LIBRARY_PATH`` and saves
    the caller's original value as ``LD_LIBRARY_PATH_ORIG``. External binaries the app spawns (the
    zenity/kdialog file-dialog helpers, the MCP subprocess) otherwise inherit the bundle's libraries
    and fail to start, which looks like a file dialog that never opens. Restore the original path so
    child processes see the system libraries."""
    if not getattr(sys, "frozen", False) or sys.platform != "linux":
        return
    original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
    if original:
        os.environ["LD_LIBRARY_PATH"] = original
    else:
        os.environ.pop("LD_LIBRARY_PATH", None)


def _detect_locale() -> str:
    import locale

    language = os_language()
    try:
        locale.setlocale(locale.LC_ALL, "")
        lang, _ = locale.getlocale()
    except (ValueError, locale.Error):
        lang = None
    return supported(language or lang or "")


def main() -> None:
    # --help only tells the arguments; nothing starts.
    if cli.wants_help(sys.argv):
        cli.show_help()
        return

    # Before anything can reach the network: the packaged app's OpenSSL points at a trust store
    # that only exists on the build machine, so fall back to the bundled certifi (see certs.py).
    ensure_ca_bundle()

    # Before spawning any external binary (file-dialog helpers, MCP subprocess): drop the frozen
    # bundle's library path so children load system libraries, not PyInstaller's bundled ones.
    _restore_subprocess_library_path()

    if "--profile" in sys.argv:
        import cProfile
        import io
        import pstats

        pr = cProfile.Profile()
        pr.enable()
        try:
            _main()
        finally:
            pr.disable()
            s = io.StringIO()
            ps = pstats.Stats(pr, stream=s).sort_stats("cumulative")
            ps.print_stats(80)
            print(s.getvalue())
        return
    _main()


def _main() -> None:
    compile_for_checkout()
    # What is not understood is left out here and told once the log is there.
    arguments = start_options.check(sys.argv)
    argv = arguments.argv
    # Where the editor runs (inside Home Assistant, an MCP server set up by its launcher).
    host.set_current(host.host_options(argv))
    # Applies the OS locale, whose regional formats are used in every UI language. A persisted
    # choice (Settings > General) wins over the language of the program that started the editor
    # (Home Assistant's), and that one over the auto-detected OS language.
    os_language = _detect_locale()
    settings = load_settings("app")
    saved = settings.get("locale")
    set_locale(
        saved
        if isinstance(saved, str) and saved
        else default_locale(host.current().language, os_language)
    )
    product = settings.get("product_language")
    set_product_language(product if isinstance(product, str) else None)

    classic = interfaces.Interface(
        interfaces.CLASSIC, lambda: S.INTERFACE_CLASSIC, _start_classic
    )
    selected = start_options.interface(
        arguments, settings.get("interface", classic.name), classic
    )
    selected.run(arguments)


def _start_classic(arguments: interfaces.Start) -> None:
    from editor_gui.classic import start

    start(arguments)


if __name__ == "__main__":
    # Started with ``python -m editor_gui.main`` (Docker, Home Assistant). Every helper process that
    # parses product data would import the program's start module again, found by these two names:
    # the whole user interface, 3 s and 175 MB for each. They need nothing of it.
    __spec__ = None
    __file__ = None  # pyright: ignore[reportAssignmentType]
    main()
