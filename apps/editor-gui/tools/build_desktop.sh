#!/usr/bin/env bash
# Build the XKNX Editor as a standalone desktop app with PyInstaller.
#
#   apps/editor-gui/tools/build_desktop.sh
#
# Output: apps/editor-gui/dist/  ("XKNX-Editor.app" on macOS, a folder elsewhere).
# PyInstaller comes from the dependency group "desktop", so it is no dependency of the editor; so does
# typer, which mcp's command line needs to be collected.
set -euo pipefail

cd "$(dirname "$0")/.."  # -> apps/editor-gui

# Freeze the app from the spec (the icons are committed, see tools/make_icon.py).
uv run --package xknxeditor-gui --group desktop \
    pyinstaller --noconfirm --clean xknx-editor.spec

echo
echo "Done. Result in: $(pwd)/dist/"
