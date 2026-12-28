from __future__ import annotations

import sys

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


def main() -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("GalLove")

    storage = Storage()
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
