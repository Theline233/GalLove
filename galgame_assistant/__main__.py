from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from galgame_assistant.providers import detect_available_clis, pick_default_provider
from galgame_assistant.storage import Storage
from galgame_assistant.ui.overlay_window import GalgameOverlayWindow
from galgame_assistant.win32_utils import (
    create_hotkey_event_filter,
    register_global_hotkeys,
    unregister_global_hotkeys,
)


def main(default_data: Path | None = None) -> int:
    parser = argparse.ArgumentParser(prog="GalLove", allow_abbrev=False)
    parser.add_argument("--data-dir", type=Path, default=default_data or Path.cwd() / "data")
    parser.add_argument("--check-codex-once", action="store_true")
    args, qt_options = parser.parse_known_args()
    data_dir = args.data_dir.resolve()
    if args.check_codex_once:
        from galgame_assistant.live.check import check_codex_once, confirm_console

        if not confirm_console():
            return 0
        return check_codex_once(data_dir / "codex-check.json")

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication([sys.argv[0], *qt_options])
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("GalLove")

    storage = Storage(data_dir / "gallove.db")
    settings = storage.load_settings()

    # If configured CLI is missing on first launch, gracefully pick an installed one.
    clis = detect_available_clis()
    if settings.provider in ("codex", "claude", "agy") and not clis.get(settings.provider):
        settings.provider = pick_default_provider()
        storage.save_settings(settings)

    window = GalgameOverlayWindow(storage=storage, settings=settings)
    window.show()

    hotkey_ids = register_global_hotkeys()
    hotkey_filter = create_hotkey_event_filter(window.handle_hotkey)
    app.installNativeEventFilter(hotkey_filter)

    try:
        return app.exec()
    finally:
        unregister_global_hotkeys(hotkey_ids)


if __name__ == "__main__":
    raise SystemExit(main())
