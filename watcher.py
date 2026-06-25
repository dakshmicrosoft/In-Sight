"""
watcher.py — background screen-change detector (perceptual hashing).

Every N seconds it hashes the screen; when the hash distance from the last
seen frame exceeds the threshold, it fires a callback so the orchestrator can
offer to explain the new screen. Runs on a daemon thread.

Run directly to watch and print change events:

    python watcher.py
"""

from __future__ import annotations

import io
import threading
import time
from typing import Callable, Optional

import imagehash
from PIL import Image

import mss

from config import CONFIG


class ScreenWatcher:
    """Detects meaningful screen changes via perceptual hash diff."""

    def __init__(
        self,
        on_change: Callable[[], None],
        interval_seconds: Optional[int] = None,
        threshold: Optional[int] = None,
    ):
        self._on_change = on_change
        self._interval = interval_seconds or CONFIG.capture_interval_seconds
        self._threshold = threshold or CONFIG.change_diff_threshold
        self._last_hash: Optional[imagehash.ImageHash] = None
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # ── hashing ──────────────────────────────────────────────────────
    @staticmethod
    def _hash_screen() -> imagehash.ImageHash:
        with mss.MSS() as sct:
            shot = sct.grab(sct.monitors[0])
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        return imagehash.phash(img)

    # ── lifecycle ────────────────────────────────────────────────────
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)

    def pause(self) -> None:
        """Pause change detection (e.g., while we are actively capturing)."""
        self._paused.set()

    def resume(self) -> None:
        # Re-baseline so our own UI changes don't immediately re-trigger.
        try:
            self._last_hash = self._hash_screen()
        except Exception:  # noqa: BLE001
            pass
        self._paused.clear()

    # ── loop ─────────────────────────────────────────────────────────
    def _run(self) -> None:
        try:
            self._last_hash = self._hash_screen()
        except Exception as exc:  # noqa: BLE001
            print(f"[watcher] initial hash failed: {exc}")
        while not self._stop.is_set():
            time.sleep(self._interval)
            if self._paused.is_set() or self._stop.is_set():
                continue
            try:
                current = self._hash_screen()
            except Exception as exc:  # noqa: BLE001
                print(f"[watcher] hash failed: {exc}")
                continue
            if self._last_hash is None:
                self._last_hash = current
                continue
            distance = current - self._last_hash
            if distance >= self._threshold:
                self._last_hash = current
                try:
                    self._on_change()
                except Exception as exc:  # noqa: BLE001
                    print(f"[watcher] on_change error: {exc}")
            else:
                self._last_hash = current


if __name__ == "__main__":
    def announce():
        print("Screen changed!")

    w = ScreenWatcher(on_change=announce)
    print(f"Watching every {w._interval}s (threshold {w._threshold}). Ctrl+C to stop.")
    w.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        w.stop()
        print("Stopped.")
