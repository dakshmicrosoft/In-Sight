"""
overlay.py — frameless, translucent, always-on-top listening overlay.

Not a window: no title bar, no taskbar entry. It shows the assistant's state
(listening / processing / speaking) with an animated indicator and an optional
caption, then hides itself. Driven by the background service via signals.

Run directly to preview:

    python overlay.py
"""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QTimer, QPropertyAnimation, Property, QObject
from PySide6.QtGui import QColor, QPainter, QFont, QBrush, QPen
from PySide6.QtWidgets import QApplication, QWidget

# state → (caption default, accent color)
_STATES = {
    "idle": ("", QColor("#5a6470")),
    "wake": ("Yes? I'm listening…", QColor("#e94e77")),
    "listening": ("Listening…", QColor("#e94e77")),
    "processing": ("Thinking…", QColor("#9b59b6")),
    "speaking": ("Speaking…", QColor("#2ecc71")),
}


class ListeningOverlay(QWidget):
    """A pill-shaped overlay with animated voice bars."""

    def __init__(self, width: int = 360, height: int = 96):
        super().__init__()
        self._w = width
        self._h = height
        self._state = "idle"
        self._caption = ""
        self._phase = 0.0
        self._levels = [0.3, 0.6, 0.9, 0.5, 0.7]

        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowTransparentForInput  # clicks pass through
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(width, height)
        self._place_top_center()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(45)

        self.setWindowOpacity(0.0)
        self._fade = QPropertyAnimation(self, b"windowOpacity")
        self._fade.setDuration(180)
        self._fade_hide_connected = False

    # ── placement ────────────────────────────────────────────────────
    def _place_top_center(self) -> None:
        screen = QApplication.primaryScreen().availableGeometry()
        x = screen.center().x() - self._w // 2
        y = screen.top() + 48
        self.move(x, y)

    # ── public API (call on GUI thread) ──────────────────────────────
    def show_state(self, state: str, caption: str | None = None) -> None:
        if state not in _STATES:
            state = "idle"
        self._state = state
        self._caption = caption if caption is not None else _STATES[state][0]
        if state == "idle":
            self._fade_to(0.0, hide_after=True)
        else:
            if not self.isVisible():
                self.show()
            self._fade_to(0.95)
        self.update()

    def hide_overlay(self) -> None:
        self.show_state("idle")

    # ── fade ─────────────────────────────────────────────────────────
    def _fade_to(self, target: float, hide_after: bool = False) -> None:
        self._fade.stop()
        self._fade.setStartValue(self.windowOpacity())
        self._fade.setEndValue(target)
        # Only disconnect the hide handler if we previously connected it, so we
        # never warn about disconnecting a signal with no connections.
        if self._fade_hide_connected:
            self._fade.finished.disconnect(self.hide)
            self._fade_hide_connected = False
        if hide_after:
            self._fade.finished.connect(self.hide)
            self._fade_hide_connected = True
        self._fade.start()

    # ── animation ────────────────────────────────────────────────────
    def _tick(self) -> None:
        if self._state in ("listening", "wake", "speaking"):
            self._phase += 0.25
            import math
            self._levels = [
                0.35 + 0.5 * abs(math.sin(self._phase + i * 0.7))
                for i in range(5)
            ]
        elif self._state == "processing":
            self._phase += 0.18
        if self.isVisible():
            self.update()

    # ── painting ─────────────────────────────────────────────────────
    def paintEvent(self, _e) -> None:  # noqa: N802
        _, accent = _STATES[self._state]
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        # Pill background.
        p.setBrush(QBrush(QColor(28, 30, 38, 235)))
        p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 180), 2))
        radius = self._h / 2
        p.drawRoundedRect(1, 1, self._w - 2, self._h - 2, radius, radius)

        # Left indicator: animated bars (listening/speaking) or spinner (processing).
        cx, cy = 46, self._h // 2
        if self._state == "processing":
            import math
            p.setBrush(Qt.NoBrush)
            for i in range(8):
                ang = self._phase + i * (math.pi / 4)
                alpha = int(60 + 195 * (i / 8))
                pen = QPen(QColor(accent.red(), accent.green(), accent.blue(), alpha), 3)
                p.setPen(pen)
                x1 = cx + 10 * math.cos(ang)
                y1 = cy + 10 * math.sin(ang)
                x2 = cx + 18 * math.cos(ang)
                y2 = cy + 18 * math.sin(ang)
                p.drawLine(int(x1), int(y1), int(x2), int(y2))
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(accent)
            bar_w = 6
            gap = 5
            total = 5 * bar_w + 4 * gap
            start_x = cx - total // 2
            for i, lvl in enumerate(self._levels):
                bh = int(self._h * 0.5 * lvl)
                x = start_x + i * (bar_w + gap)
                p.drawRoundedRect(x, cy - bh // 2, bar_w, bh, 3, 3)

        # Caption text.
        p.setPen(QColor("white"))
        f = QFont()
        f.setPointSize(12)
        f.setBold(True)
        p.setFont(f)
        text_rect = self.rect().adjusted(86, 0, -18, 0)
        p.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, self._caption or "")
        p.end()


class StopButton(QWidget):
    """A small always-on-top clickable button to interrupt the assistant.

    Unlike the overlay, this DOES accept clicks. It only appears while the
    assistant is thinking or speaking, sitting just right of the overlay pill.
    """

    def __init__(self, on_click, size: int = 44):
        super().__init__()
        self._on_click = on_click
        self._sz = size
        self._hover = False

        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Stop (or say the wake word)")
        self._place()

    def _place(self) -> None:
        screen = QApplication.primaryScreen().availableGeometry()
        # Right of the 360px-wide centered overlay pill.
        x = screen.center().x() + 360 // 2 - self._sz + 8
        y = screen.top() + 48 + (96 - self._sz) // 2
        self.move(x, y)

    def enterEvent(self, _e):  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, _e):  # noqa: N802
        self._hover = False
        self.update()

    def mousePressEvent(self, _e):  # noqa: N802
        if self._on_click:
            self._on_click()

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        accent = QColor("#e74c3c") if self._hover else QColor("#c0392b")
        p.setBrush(QBrush(accent))
        p.setPen(QPen(QColor(255, 255, 255, 200), 2))
        p.drawEllipse(2, 2, self._sz - 4, self._sz - 4)
        # White stop square.
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(QColor("white")))
        s = self._sz // 3
        off = (self._sz - s) // 2
        p.drawRoundedRect(off, off, s, s, 3, 3)
        p.end()


class OverlayController(QObject):
    """Thread-safe bridge: the service emits, the overlay reacts on GUI thread."""

    from PySide6.QtCore import Signal
    request_state = Signal(str, str)

    def __init__(self, overlay: ListeningOverlay, stop_button: "StopButton | None" = None):
        super().__init__()
        self._overlay = overlay
        self._stop_button = stop_button
        self.request_state.connect(self._apply)

    def _apply(self, state: str, caption: str) -> None:
        self._overlay.show_state(state, caption or None)
        if self._stop_button is not None:
            # The Stop button is only useful while the assistant is busy.
            if state in ("processing", "speaking"):
                self._stop_button.show()
                self._stop_button.raise_()
            else:
                self._stop_button.hide()

    # Called from any thread.
    def set(self, state: str, caption: str = "") -> None:
        self.request_state.emit(state, caption)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    ov = ListeningOverlay()
    seq = [
        ("wake", "Yes? I'm listening…"),
        ("listening", "Listening…"),
        ("processing", "Thinking…"),
        ("speaking", "Here's what I see…"),
        ("idle", ""),
    ]
    idx = {"i": 0}

    def step():
        s, c = seq[idx["i"] % len(seq)]
        ov.show_state(s, c)
        idx["i"] += 1

    step()
    t = QTimer()
    t.timeout.connect(step)
    t.start(1600)
    sys.exit(app.exec())
