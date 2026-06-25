"""
interrupt.py — shared barge-in / interrupt signal.

A tiny thread-safe object that lets the user cut off the assistant mid-speech,
either by saying the wake word ("alex") or by clicking the on-screen Stop
button. The TTS player polls `is_set()` and stops immediately; the service
then handles any command captured during the barge-in.
"""

from __future__ import annotations

import threading


class InterruptController:
    """Thread-safe interrupt flag with an optional captured follow-up command."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._pending_command: str | None = None

    # ── trigger ──────────────────────────────────────────────────────
    def trigger(self, command: str | None = None) -> None:
        """Request an interrupt. `command` is an optional spoken request that
        was captured during a voice barge-in (handled after speech stops)."""
        with self._lock:
            self._pending_command = command
        self._event.set()

    # ── query ────────────────────────────────────────────────────────
    def is_set(self) -> bool:
        return self._event.is_set()

    def take_command(self) -> str | None:
        """Return and clear any command captured during the barge-in."""
        with self._lock:
            cmd = self._pending_command
            self._pending_command = None
        return cmd

    def clear(self) -> None:
        """Reset for the next turn."""
        self._event.clear()
        with self._lock:
            self._pending_command = None
