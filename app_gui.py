"""
app_gui.py — InsightReader desktop frontend.

A windowed UI that lets a user **take/upload an image or PDF**, runs the
grounded understanding pipeline (OCR → GPT-4o insight → Sarvam translate),
shows the insight + explanation, and **speaks it** in the chosen Indian
language. Supports follow-up Q&A and a session summary over everything
uploaded in the session.

Run:

    python app_gui.py
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt, QThread, Signal, QObject
from PySide6.QtGui import QGuiApplication, QPixmap, QImage, QFont
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QCheckBox,
)

import capture as capture_mod
import preprocess
import understanding
from config import CONFIG, CAPTURES_DIR
from localize import to_native
from session import CaptureRecord, SessionStore
from speech_out import speak as tts_speak

# Supported target languages (label → BCP-47 code).
LANGUAGES: list[tuple[str, str]] = [
    ("Hindi", "hi-IN"),
    ("Telugu", "te-IN"),
    ("Tamil", "ta-IN"),
    ("Kannada", "kn-IN"),
    ("Marathi", "mr-IN"),
    ("Bengali", "bn-IN"),
    ("Malayalam", "ml-IN"),
    ("Gujarati", "gu-IN"),
    ("Punjabi", "pa-IN"),
    ("English", "en-IN"),
]

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tiff"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ts_filename(prefix: str = "upload") -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    return CAPTURES_DIR / f"{prefix}_{stamp}.png"


# ──────────────────────────────────────────────────────────────────────
# Controller — wraps the pipeline + session (UI-agnostic, easy to test).
# ──────────────────────────────────────────────────────────────────────
@dataclass
class ExplainResult:
    insight: str
    explanation_en: str
    explanation_native: str
    ocr_text: str
    image_path: str
    source_type: str


class InsightController:
    def __init__(self) -> None:
        self.store = SessionStore()
        self.store.start_session(language=CONFIG.target_language)
        # File uploads are user-initiated; record consent for this session.
        self.store.set_consent(_now())
        self.lang = CONFIG.target_language

    def set_language(self, code: str) -> None:
        self.lang = code

    def explain_file(self, path: str) -> ExplainResult:
        cap = capture_mod.load_source(path)
        img = preprocess.resize_for_api(cap.image_bytes)

        if cap.source_type == "pdf":
            ocr_text = capture_mod.extract_pdf_text(path) or preprocess.ocr(img)
        else:
            ocr_text = preprocess.ocr(img)

        explanation_en, insight = understanding.explain(img, ocr_text)
        explanation_native = to_native(explanation_en, self.lang)

        img_path = _ts_filename(cap.source_type)
        img_path.write_bytes(img)
        self.store.add_capture(
            CaptureRecord(
                timestamp=_now(),
                source_type=cap.source_type,
                image_path=str(img_path),
                ocr_text=ocr_text,
                explanation_en=explanation_en,
                explanation_native=explanation_native,
                insight_oneline=insight,
            )
        )
        return ExplainResult(
            insight=insight,
            explanation_en=explanation_en,
            explanation_native=explanation_native,
            ocr_text=ocr_text,
            image_path=str(img_path),
            source_type=cap.source_type,
        )

    def ask(self, question: str) -> tuple[str, str]:
        context = self.store.get_context(k=8)
        answer_en = understanding.answer(question, context)
        answer_native = to_native(answer_en, self.lang)
        self.store.add_interaction("question", question, answer_en, answer_native)
        return answer_en, answer_native

    def summarize(self) -> tuple[str, str]:
        context = self.store.get_context(k=30)
        summary_en = understanding.summarize(context)
        summary_native = to_native(summary_en, self.lang)
        self.store.add_interaction("summary", "(session summary)", summary_en, summary_native)
        return summary_en, summary_native

    def speak(self, text_native: str) -> None:
        tts_speak(text_native, self.lang)

    def has_captures(self) -> bool:
        return self.store.last_capture() is not None

    def close(self) -> None:
        self.store.end_session()
        self.store.close()


# ──────────────────────────────────────────────────────────────────────
# Worker — runs a blocking callable off the UI thread.
# ──────────────────────────────────────────────────────────────────────
class Worker(QThread):
    ok = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable[[], object]):
        super().__init__()
        self._fn = fn

    def run(self) -> None:  # noqa: D401
        try:
            self.ok.emit(self._fn())
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


# ──────────────────────────────────────────────────────────────────────
# Main window.
# ──────────────────────────────────────────────────────────────────────
class InsightWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.controller = InsightController()
        self._current_path: Optional[str] = None
        self._workers: list[Worker] = []

        self.setWindowTitle("InsightReader — AI Screen Reader")
        self.resize(1100, 720)
        self.setAcceptDrops(True)
        self._build_ui()
        self._refresh_state()

    # ── UI construction ──────────────────────────────────────────────
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        # Header
        header = QLabel("InsightReader")
        hf = QFont()
        hf.setPointSize(18)
        hf.setBold(True)
        header.setFont(hf)
        subtitle = QLabel("Upload an image or PDF — hear the insight in your language.")
        subtitle.setStyleSheet("color: #666;")
        root.addWidget(header)
        root.addWidget(subtitle)

        splitter = QSplitter(Qt.Horizontal)
        root.addWidget(splitter, 1)

        # ── Left panel: image preview + upload controls ──────────────
        left = QWidget()
        lv = QVBoxLayout(left)

        self.preview = QLabel("Drop an image here\nor click “Open Image / PDF”.")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumSize(420, 360)
        self.preview.setStyleSheet(
            "border: 2px dashed #bbb; border-radius: 10px; color: #888; background: #fafafa;"
        )
        preview_scroll = QScrollArea()
        preview_scroll.setWidgetResizable(True)
        preview_scroll.setWidget(self.preview)
        lv.addWidget(preview_scroll, 1)

        btn_row = QHBoxLayout()
        self.open_btn = QPushButton("Open Image / PDF")
        self.open_btn.clicked.connect(self._open_file)
        self.paste_btn = QPushButton("Paste from Clipboard")
        self.paste_btn.clicked.connect(self._paste_clipboard)
        btn_row.addWidget(self.open_btn)
        btn_row.addWidget(self.paste_btn)
        lv.addLayout(btn_row)

        lang_row = QHBoxLayout()
        lang_row.addWidget(QLabel("Language:"))
        self.lang_combo = QComboBox()
        for label, code in LANGUAGES:
            self.lang_combo.addItem(label, code)
        # Default to configured language if present.
        idx = next((i for i, (_, c) in enumerate(LANGUAGES) if c == CONFIG.target_language), 0)
        self.lang_combo.setCurrentIndex(idx)
        self.lang_combo.currentIndexChanged.connect(self._on_lang_changed)
        lang_row.addWidget(self.lang_combo, 1)
        self.autospeak = QCheckBox("Auto-speak")
        self.autospeak.setChecked(True)
        lang_row.addWidget(self.autospeak)
        lv.addLayout(lang_row)

        self.explain_btn = QPushButton("🔍  Explain This Image")
        self.explain_btn.setMinimumHeight(44)
        self.explain_btn.setStyleSheet(
            "QPushButton { background:#4a90d9; color:white; font-weight:bold; border-radius:8px; }"
            "QPushButton:disabled { background:#aac6e6; }"
        )
        self.explain_btn.clicked.connect(self._explain)
        lv.addWidget(self.explain_btn)

        splitter.addWidget(left)

        # ── Right panel: insight + explanation + Q&A ─────────────────
        right = QWidget()
        rv = QVBoxLayout(right)

        rv.addWidget(self._section_label("Key insight"))
        self.insight_label = QLabel("—")
        self.insight_label.setWordWrap(True)
        inf = QFont()
        inf.setPointSize(13)
        inf.setBold(True)
        self.insight_label.setFont(inf)
        self.insight_label.setStyleSheet("color:#1a5f1a; padding:6px;")
        rv.addWidget(self.insight_label)

        rv.addWidget(self._section_label("Explanation (English)"))
        self.explanation_en = QTextEdit()
        self.explanation_en.setReadOnly(True)
        rv.addWidget(self.explanation_en, 1)

        self.native_header = self._section_label("Explanation (native language)")
        rv.addWidget(self.native_header)
        self.explanation_native = QTextEdit()
        self.explanation_native.setReadOnly(True)
        rv.addWidget(self.explanation_native, 1)

        speak_row = QHBoxLayout()
        self.speak_btn = QPushButton("🔊  Speak")
        self.speak_btn.clicked.connect(self._speak_native)
        self.summarize_btn = QPushButton("📋  Summarize Session")
        self.summarize_btn.clicked.connect(self._summarize)
        speak_row.addWidget(self.speak_btn)
        speak_row.addWidget(self.summarize_btn)
        rv.addLayout(speak_row)

        rv.addWidget(self._section_label("Ask a question about what you uploaded"))
        q_row = QHBoxLayout()
        self.question_input = QLineEdit()
        self.question_input.setPlaceholderText("e.g. What was the main takeaway?")
        self.question_input.returnPressed.connect(self._ask)
        self.ask_btn = QPushButton("Ask")
        self.ask_btn.clicked.connect(self._ask)
        q_row.addWidget(self.question_input, 1)
        q_row.addWidget(self.ask_btn)
        rv.addLayout(q_row)

        self.answer_box = QTextEdit()
        self.answer_box.setReadOnly(True)
        self.answer_box.setMaximumHeight(140)
        rv.addWidget(self.answer_box)

        splitter.addWidget(right)
        splitter.setSizes([460, 640])

        # ── Status bar ───────────────────────────────────────────────
        self.status = QLabel("Ready.")
        self.status.setStyleSheet("color:#444; padding:4px; border-top:1px solid #ddd;")
        root.addWidget(self.status)

        # Warn if keys missing.
        problems = CONFIG.validate()
        if problems:
            self._set_status("⚠ " + " | ".join(problems), error=True)

    def _section_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        f = QFont()
        f.setBold(True)
        f.setPointSize(9)
        lbl.setFont(f)
        lbl.setStyleSheet("color:#555; margin-top:6px;")
        return lbl

    # ── state helpers ────────────────────────────────────────────────
    def _set_status(self, text: str, *, error: bool = False, busy: bool = False) -> None:
        color = "#b00020" if error else ("#9b59b6" if busy else "#444")
        prefix = "⏳ " if busy else ""
        self.status.setText(prefix + text)
        self.status.setStyleSheet(f"color:{color}; padding:4px; border-top:1px solid #ddd;")

    def _set_busy(self, busy: bool) -> None:
        for w in (self.explain_btn, self.open_btn, self.paste_btn, self.ask_btn,
                  self.summarize_btn, self.speak_btn):
            w.setEnabled(not busy)

    def _refresh_state(self) -> None:
        has_img = self._current_path is not None
        self.explain_btn.setEnabled(has_img)
        has_caps = self.controller.has_captures()
        self.summarize_btn.setEnabled(has_caps)
        self.ask_btn.setEnabled(has_caps)
        self.speak_btn.setEnabled(bool(self.explanation_native.toPlainText().strip()))

    # ── file loading ─────────────────────────────────────────────────
    def _open_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open image or PDF",
            "",
            "Images & PDF (*.png *.jpg *.jpeg *.bmp *.gif *.webp *.tiff *.pdf);;All files (*.*)",
        )
        if path:
            self._load_path(path)

    def _load_path(self, path: str) -> None:
        suffix = Path(path).suffix.lower()
        self._current_path = path
        if suffix == ".pdf":
            # Render first page for the preview.
            try:
                cap = capture_mod.load_pdf(path)
                self._show_pixmap_from_bytes(cap.image_bytes)
            except Exception as exc:  # noqa: BLE001
                self.preview.setText(f"(PDF loaded: {Path(path).name})")
                self._set_status(f"PDF preview failed: {exc}", error=True)
        elif suffix in IMAGE_EXTS:
            pix = QPixmap(path)
            self._show_pixmap(pix)
        else:
            self._set_status("Unsupported file type.", error=True)
            self._current_path = None
            return
        self._set_status(f"Loaded: {Path(path).name}")
        self._refresh_state()

    def _show_pixmap_from_bytes(self, data: bytes) -> None:
        img = QImage.fromData(data)
        self._show_pixmap(QPixmap.fromImage(img))

    def _show_pixmap(self, pix: QPixmap) -> None:
        if pix.isNull():
            self.preview.setText("(Could not display image)")
            return
        scaled = pix.scaled(
            self.preview.width() or 420,
            self.preview.height() or 360,
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )
        self.preview.setPixmap(scaled)

    def _paste_clipboard(self) -> None:
        cb = QGuiApplication.clipboard()
        img = cb.image()
        if img.isNull():
            self._set_status("No image found on the clipboard.", error=True)
            return
        out = _ts_filename("clip")
        img.save(str(out), "PNG")
        self._load_path(str(out))

    # ── drag & drop ──────────────────────────────────────────────────
    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls() or event.mimeData().hasImage():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802
        md = event.mimeData()
        if md.hasUrls():
            url = md.urls()[0]
            self._load_path(url.toLocalFile())
        elif md.hasImage():
            img = md.imageData()
            out = _ts_filename("drop")
            QImage(img).save(str(out), "PNG")
            self._load_path(str(out))

    # ── actions (run on worker threads) ──────────────────────────────
    def _run(self, fn: Callable[[], object], on_ok: Callable[[object], None], busy_text: str) -> None:
        self._set_busy(True)
        self._set_status(busy_text, busy=True)
        worker = Worker(fn)
        self._workers.append(worker)

        def _done(result: object) -> None:
            self._set_busy(False)
            on_ok(result)
            self._cleanup_worker(worker)

        def _err(msg: str) -> None:
            self._set_busy(False)
            self._set_status(f"Error: {msg}", error=True)
            QMessageBox.critical(self, "InsightReader error", msg)
            self._cleanup_worker(worker)

        worker.ok.connect(_done)
        worker.failed.connect(_err)
        worker.start()

    def _cleanup_worker(self, worker: Worker) -> None:
        if worker in self._workers:
            self._workers.remove(worker)

    def _explain(self) -> None:
        if not self._current_path:
            return
        path = self._current_path

        def task() -> ExplainResult:
            return self.controller.explain_file(path)

        def done(res: object) -> None:
            assert isinstance(res, ExplainResult)
            self.insight_label.setText(res.insight or "—")
            self.explanation_en.setPlainText(res.explanation_en)
            self.explanation_native.setPlainText(res.explanation_native)
            self._set_status(f"Explained ({res.source_type}).")
            self._refresh_state()
            if self.autospeak.isChecked():
                self._speak_native()

        self._run(task, done, "Reading and understanding the image…")

    def _ask(self) -> None:
        question = self.question_input.text().strip()
        if not question:
            return
        if not self.controller.has_captures():
            self._set_status("Upload and explain an image first.", error=True)
            return

        def task() -> tuple[str, str]:
            return self.controller.ask(question)

        def done(res: object) -> None:
            answer_en, answer_native = res  # type: ignore[misc]
            self.answer_box.setPlainText(f"Q: {question}\n\nA: {answer_en}\n\n{answer_native}")
            self._set_status("Answered.")
            self.question_input.clear()
            if self.autospeak.isChecked():
                self._speak_text(answer_native)

        self._run(task, done, "Thinking about your question…")

    def _summarize(self) -> None:
        def task() -> tuple[str, str]:
            return self.controller.summarize()

        def done(res: object) -> None:
            summary_en, summary_native = res  # type: ignore[misc]
            self.answer_box.setPlainText(f"Session summary:\n\n{summary_en}\n\n{summary_native}")
            self._set_status("Summary ready.")
            if self.autospeak.isChecked():
                self._speak_text(summary_native)

        self._run(task, done, "Summarizing the session…")

    def _speak_native(self) -> None:
        text = self.explanation_native.toPlainText().strip()
        if text:
            self._speak_text(text)

    def _speak_text(self, text: str) -> None:
        def task() -> None:
            self.controller.speak(text)
            return None

        self._run(task, lambda _r: self._set_status("Done speaking."), "Speaking…")

    def _on_lang_changed(self) -> None:
        code = self.lang_combo.currentData()
        self.controller.set_language(code)
        self._set_status(f"Language set to {self.lang_combo.currentText()}.")

    # ── lifecycle ────────────────────────────────────────────────────
    def closeEvent(self, event) -> None:  # noqa: N802
        for w in list(self._workers):
            w.wait(3000)
        self.controller.close()
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    problems = CONFIG.validate()
    if problems:
        print("Configuration problems:")
        for p in problems:
            print(f"  - {p}")
    win = InsightWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
