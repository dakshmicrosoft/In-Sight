"""
ui.py — always-on-top floating "Siri-style" mic icon (PySide6).

States: idle / listening / capturing / thinking / speaking.
Clicking the icon emits `triggered`, which the orchestrator treats the same
as a spoken wake command.

Run directly to preview the widget (cycles through states):

    python ui.py
"""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt, Signal, QTimer, QPointF
from PySide6.QtGui import QColor, QPainter, QRadialGradient, QFont
from PySide6.QtWidgets import QApplication, QWidget

# State → (label, color)
_STATE_STYLE: dict[str, tuple[str, QColor]] = {
    "idle": ("Idle", QColor("#4a90d9")),
    "listening": ("Listening", QColor("#e94e77")),
    "capturing": ("Capturing", QColor("#f5a623")),
    "thinking": ("Thinking", QColor("#9b59b6")),
    "speaking": ("Speaking", QColor("#2ecc71")),
}


class FloatingMic(QWidget):
    """Frameless, always-on-top circular mic button."""

    triggered = Signal()

    def __init__(self, diameter: int = 92):
        super().__init__()
        self._diameter = diameter
        self._state = "idle"
        self._pulse = 0.0
        self._drag_offset: QPointF | None = None

        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool  # keeps it off the taskbar
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(diameter, diameter + 22)  # extra space for label
        self._move_to_corner()

        # Gentle pulse animation while active.
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(40)

    # ── public API ───────────────────────────────────────────────────
    def set_state(self, state: str) -> None:
        if state in _STATE_STYLE:
            self._state = state
            self.update()

    # ── layout ───────────────────────────────────────────────────────
    def _move_to_corner(self) -> None:
        screen = QApplication.primaryScreen().availableGeometry()
        margin = 28
        self.move(
            screen.right() - self.width() - margin,
            screen.bottom() - self.height() - margin,
        )

    # ── animation ────────────────────────────────────────────────────
    def _tick(self) -> None:
        if self._state == "idle":
            self._pulse = 0.0
        else:
            self._pulse = (self._pulse + 0.06) % 1.0
        self.update()

    # ── painting ─────────────────────────────────────────────────────
    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt naming)
        label, color = _STATE_STYLE[self._state]
        d = self._diameter
        cx, cy = d / 2, d / 2

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        # Pulsing halo when active.
        if self._state != "idle":
            halo = int(8 * (0.5 + 0.5 * abs(0.5 - self._pulse) * 2))
            glow = QColor(color)
            glow.setAlpha(70)
            p.setBrush(glow)
            p.setPen(Qt.NoPen)
            p.drawEllipse(int(cx - d / 2), int(cy - d / 2), d, d)
            d_inner = d - halo * 2
            offset = halo
        else:
            d_inner = d - 16
            offset = 8

        # Main circle with a soft radial gradient.
        grad = QRadialGradient(cx, cy - d_inner * 0.15, d_inner * 0.7)
        grad.setColorAt(0.0, color.lighter(130))
        grad.setColorAt(1.0, color.darker(115))
        p.setBrush(grad)
        p.setPen(Qt.NoPen)
        p.drawEllipse(offset, offset, d_inner, d_inner)

        # Simple mic glyph.
        p.setBrush(QColor("white"))
        mic_w = d_inner * 0.22
        mic_h = d_inner * 0.34
        p.drawRoundedRect(
            int(cx - mic_w / 2), int(cy - mic_h / 2 - d_inner * 0.05),
            int(mic_w), int(mic_h), int(mic_w / 2), int(mic_w / 2),
        )
        p.setPen(QColor("white"))
        p.drawArc(
            int(cx - mic_w * 0.9), int(cy - d_inner * 0.02),
            int(mic_w * 1.8), int(mic_h * 0.8), 200 * 16, 140 * 16,
        )

        # State label under the circle.
        p.setPen(QColor("white"))
        font = QFont()
        font.setPointSize(8)
        font.setBold(True)
        p.setFont(font)
        p.drawText(0, d + 2, self.width(), 18, Qt.AlignHCenter, label)
        p.end()

    # ── interaction: click to trigger, drag to move ──────────────────
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._drag_offset = event.globalPosition() - QPointF(self.x(), self.y())
            self._press_pos = event.globalPosition()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is not None:
            new = event.globalPosition() - self._drag_offset
            self.move(int(new.x()), int(new.y()))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is not None:
            moved = (event.globalPosition() - self._press_pos).manhattanLength()
            self._drag_offset = None
            if moved < 6:  # treat as a click, not a drag
                self.triggered.emit()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    mic = FloatingMic()
    mic.triggered.connect(lambda: print("clicked!"))
    mic.show()

    # Cycle through states for a visual preview.
    states = ["idle", "listening", "capturing", "thinking", "speaking"]
    idx = {"i": 0}

    def cycle():
        mic.set_state(states[idx["i"] % len(states)])
        idx["i"] += 1

    t = QTimer()
    t.timeout.connect(cycle)
    t.start(1200)
    sys.exit(app.exec())
