"""
orchestrator.py — the main loop that wires every module together.

Flow:  privacy gate → listen → detect intent → route
       (CAPTURE / ASK_QUESTION / SUMMARIZE / STOP / SETTINGS) → store → speak.

It also hosts the background screen watcher. The orchestrator is UI-agnostic:
`status_fn(state)` is an optional callback (the floating mic uses it).

Run headless (no UI) for a console/voice loop:

    python orchestrator.py
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import capture as capture_mod
import preprocess
import understanding
import voice_in
from config import CONFIG, CAPTURES_DIR
from localize import to_native
from privacy import consent_required, show_consent
from session import CaptureRecord, SessionStore
from speech_out import speak as tts_speak
from watcher import ScreenWatcher


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ts_filename(prefix: str = "cap") -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    return CAPTURES_DIR / f"{prefix}_{stamp}.png"


class Orchestrator:
    def __init__(self, status_fn: Optional[Callable[[str], None]] = None):
        self.status_fn = status_fn or (lambda _state: None)
        self.store = SessionStore()
        self.store.start_session(language=CONFIG.target_language)
        self.lang = CONFIG.target_language
        self._busy = threading.Lock()  # serialize pipeline runs
        self._running = True
        self.watcher = ScreenWatcher(on_change=self._on_screen_changed)

    # ── helpers ──────────────────────────────────────────────────────
    def _status(self, state: str) -> None:
        self.status_fn(state)

    def _say(self, text_en: str) -> None:
        """Translate English → native and speak it."""
        self._status("speaking")
        native = to_native(text_en, self.lang)
        tts_speak(native, self.lang)
        self._status("idle")

    def _say_native(self, text_native: str) -> None:
        self._status("speaking")
        tts_speak(text_native, self.lang)
        self._status("idle")

    # ── lifecycle ────────────────────────────────────────────────────
    def ensure_consent(self) -> bool:
        if consent_required(self.store):
            granted = show_consent(
                self.store,
                speak_fn=tts_speak,
                listen_fn=lambda: voice_in.listen(4.0),
            )
            return granted
        # Prior consent on record → carry it into this session.
        self.store.set_consent(_now())
        return True

    def start_watcher(self) -> None:
        self.watcher.start()

    def shutdown(self) -> None:
        self._running = False
        self.watcher.stop()
        self.store.end_session()
        self.store.close()

    # ── intent routing ───────────────────────────────────────────────
    def handle_wake(self) -> None:
        """One full interaction triggered by the mic icon or wake word."""
        if not self._busy.acquire(blocking=False):
            return  # already processing
        try:
            self._status("listening")
            text = voice_in.listen(5.0)
            print(f"[heard] {text!r}")
            if not text:
                self._say("I didn't catch that. Please try again.")
                return
            intent = voice_in.detect_intent(text)
            print(f"[intent] {intent}")
            self.route(intent, text)
        finally:
            self._busy.release()

    def route(self, intent: str, text: str) -> None:
        if intent == "CAPTURE":
            self.do_capture()
        elif intent == "ASK_QUESTION":
            self.do_question(text)
        elif intent == "SUMMARIZE":
            self.do_summarize()
        elif intent == "SETTINGS":
            self.do_settings(text)
        elif intent == "STOP":
            self._say("Goodbye.")
            self.shutdown()

    # ── CAPTURE ──────────────────────────────────────────────────────
    def do_capture(self, source_path: Optional[str] = None) -> None:
        self.watcher.pause()
        try:
            self._status("capturing")
            if source_path:
                cap = capture_mod.load_source(source_path)
            else:
                cap = capture_mod.grab_screen()

            self._status("thinking")
            img = preprocess.resize_for_api(cap.image_bytes)

            # Prefer a PDF's embedded text layer when available; else OCR.
            if cap.source_type == "pdf" and source_path:
                ocr_text = capture_mod.extract_pdf_text(source_path) or preprocess.ocr(img)
            else:
                ocr_text = preprocess.ocr(img)

            explanation_en, insight = understanding.explain(img, ocr_text)

            # Persist the image locally (privacy-guarded) + the record.
            img_path = _ts_filename(cap.source_type)
            img_path.write_bytes(img)
            explanation_native = to_native(explanation_en, self.lang)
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
            print(f"[insight] {insight}")
            self._say_native(explanation_native)
        except Exception as exc:  # noqa: BLE001
            print(f"[capture] error: {exc}")
            self._say("Sorry, I couldn't read the screen just now.")
        finally:
            self.watcher.resume()

    # ── ASK_QUESTION ─────────────────────────────────────────────────
    def do_question(self, question: str) -> None:
        self._status("thinking")
        context = self.store.get_context(k=6)
        answer_en = understanding.answer(question, context)
        answer_native = to_native(answer_en, self.lang)
        self.store.add_interaction("question", question, answer_en, answer_native)
        print(f"[answer] {answer_en}")
        self._say_native(answer_native)

    # ── SUMMARIZE ────────────────────────────────────────────────────
    def do_summarize(self) -> None:
        self._status("thinking")
        context = self.store.get_context(k=20)
        summary_en = understanding.summarize(context)
        summary_native = to_native(summary_en, self.lang)
        self.store.add_interaction("summary", "(session summary)", summary_en, summary_native)
        print(f"[summary] {summary_en}")
        self._say_native(summary_native)

    # ── SETTINGS ─────────────────────────────────────────────────────
    def do_settings(self, text: str) -> None:
        """Minimal voice settings: switch target language by name/code."""
        lang_map = {
            "hindi": "hi-IN", "telugu": "te-IN", "tamil": "ta-IN",
            "kannada": "kn-IN", "marathi": "mr-IN", "bengali": "bn-IN",
            "malayalam": "ml-IN", "gujarati": "gu-IN", "punjabi": "pa-IN",
            "english": "en-IN",
        }
        t = text.lower()
        for name, code in lang_map.items():
            if name in t or code.lower() in t:
                self.lang = code
                self._say(f"Language set to {name}.")
                return
        self._say("Tell me a language like Hindi, Tamil, or Telugu.")

    # ── watcher callback ─────────────────────────────────────────────
    def _on_screen_changed(self) -> None:
        if not self._running:
            return
        if CONFIG.auto_explain:
            # Auto-explain mode: run the pipeline directly.
            if self._busy.acquire(blocking=False):
                try:
                    self.do_capture()
                finally:
                    self._busy.release()
            return
        # Otherwise announce and ask for confirmation by voice.
        if not self._busy.acquire(blocking=False):
            return
        try:
            self._say("The screen has changed. Would you like me to explain it?")
            self._status("listening")
            reply = voice_in.listen(4.0)
            from privacy import is_affirmative

            if is_affirmative(reply):
                self.do_capture()
        finally:
            self._busy.release()


def run_console() -> None:
    """Headless loop: press Enter to 'wake', type 'q' to quit."""
    orch = Orchestrator()
    if not orch.ensure_consent():
        print("No consent — exiting.")
        orch.shutdown()
        return
    orch.start_watcher()
    print("\nInsightReader (console mode). Press Enter to speak, 'q' + Enter to quit.")
    try:
        while orch._running:
            cmd = input("> ").strip().lower()
            if cmd == "q":
                break
            orch.handle_wake()
    except KeyboardInterrupt:
        pass
    finally:
        orch.shutdown()
        print("Stopped.")


if __name__ == "__main__":
    run_console()
