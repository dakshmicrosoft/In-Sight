"""
main.py — entry point. Launches the floating mic UI and the orchestrator.

The orchestrator's pipeline runs on a worker thread so the Qt event loop
(and the mic animation) stay responsive. A global hotkey (Ctrl+Alt+I) is a
keyboard fallback for the wake action.

    python main.py
"""

from __future__ import annotations

import sys
import threading

from PySide6.QtCore import QObject, Signal, QTimer
from PySide6.QtWidgets import QApplication

from config import CONFIG
from orchestrator import Orchestrator
from ui import FloatingMic


class _Bridge(QObject):
    """Marshals state updates from worker threads onto the Qt main thread."""

    state_changed = Signal(str)


def main() -> int:
    issues = CONFIG.validate()
    if issues:
        print("Configuration problems (the app will still start, but calls will fail):")
        for p in issues:
            print(f"  - {p}")
        print("Copy .env.example to .env and fill in your keys.\n")

    app = QApplication(sys.argv)
    mic = FloatingMic()
    bridge = _Bridge()
    bridge.state_changed.connect(mic.set_state)

    # status_fn is called from worker threads → emit a signal (thread-safe).
    orch = Orchestrator(status_fn=lambda state: bridge.state_changed.emit(state))

    def wake_async() -> None:
        threading.Thread(target=orch.handle_wake, daemon=True).start()

    mic.triggered.connect(wake_async)
    mic.show()

    # Consent + watcher start on a worker thread (consent may speak/listen).
    def bootstrap() -> None:
        if orch.ensure_consent():
            orch.start_watcher()
        else:
            print("No consent granted — capture stays disabled until you re-consent.")

    threading.Thread(target=bootstrap, daemon=True).start()

    # Optional global hotkey fallback (Ctrl+Alt+I).
    _install_hotkey(wake_async)

    # Clean shutdown.
    app.aboutToQuit.connect(orch.shutdown)
    return app.exec()


def _install_hotkey(callback) -> None:
    """Best-effort global hotkey via pynput; silently skips if unavailable."""
    try:
        from pynput import keyboard
    except Exception as exc:  # noqa: BLE001
        print(f"[hotkey] disabled ({exc}).")
        return

    def on_activate():
        callback()

    try:
        listener = keyboard.GlobalHotKeys({"<ctrl>+<alt>+i": on_activate})
        listener.daemon = True
        listener.start()
        print("[hotkey] Ctrl+Alt+I → wake")
    except Exception as exc:  # noqa: BLE001
        print(f"[hotkey] failed to register ({exc}).")


if __name__ == "__main__":
    raise SystemExit(main())
