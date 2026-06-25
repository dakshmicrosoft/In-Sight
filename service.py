"""
service.py — InsightReader background voice service with overlay.

No window. Runs in the background and listens for the wake word ("alex" by
default). On hearing it, a small translucent **overlay** appears showing the
mic is on; it records your query, auto-stops when you stop speaking, takes a
screenshot, analyzes it, and speaks the answer in your language. You can keep
asking follow-up questions, then it goes back to sleep.

Run:

    python service.py

Say:  "Alex, explain my screen."   ·   "Alex, what does this chart show?"
      "Alex, summarize."           ·   "Alex, stop."
"""

from __future__ import annotations

import difflib
import re
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QApplication

import capture as capture_mod
import preprocess
import understanding
import voice_in
from config import CONFIG, CAPTURES_DIR
from interrupt import InterruptController
from localize import to_native
from overlay import ListeningOverlay, OverlayController, StopButton
from session import CaptureRecord, SessionStore
from speech_out import speak as tts_speak

_PUNCT = " ,.!?-—:;\"'"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ts_filename(prefix: str = "voice") -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    return CAPTURES_DIR / f"{prefix}_{stamp}.png"


def split_on_wake(text: str, wake: str) -> tuple[bool, str]:
    """Return (heard, remainder_command). Tolerant of mis-hearings of the
    wake word (e.g. 'alexa', 'elex') via fuzzy matching."""
    if not text:
        return False, ""
    low = text.lower()
    wake = wake.lower()

    raw_words = re.findall(r"[^\s]+", text)
    words = [w.lower() for w in raw_words]

    # Word-level match first (handles 'alexa', trailing punctuation cleanly).
    for i, w in enumerate(words):
        token = w.strip(_PUNCT)
        if not token:
            continue
        ratio = difflib.SequenceMatcher(None, token, wake).ratio()
        starts = token.startswith(wake) and len(token) - len(wake) <= 2
        if token == wake or starts or ratio >= 0.72:
            remainder = " ".join(raw_words[i + 1:]).strip(_PUNCT)
            return True, remainder

    # Fallback: raw substring (e.g. wake word glued to next word).
    idx = low.find(wake)
    if idx >= 0:
        return True, text[idx + len(wake):].strip(_PUNCT)
    return False, ""


class BargeInListener(threading.Thread):
    """Listens for the wake word WHILE the assistant is speaking, so the user
    can cut it off by saying "alex". Active only during speech; otherwise it
    sleeps. On a hit, it fires the shared interrupt (with any trailing command).
    """

    def __init__(self, wake: str, controller: InterruptController, log) -> None:
        super().__init__(daemon=True)
        self._wake = wake
        self._controller = controller
        self._log = log
        self._active = threading.Event()
        self._shutdown = threading.Event()

    def activate(self) -> None:
        self._active.set()

    def deactivate(self) -> None:
        self._active.clear()

    def shutdown(self) -> None:
        self._shutdown.set()
        self._active.set()  # unblock the wait

    def run(self) -> None:
        from vad import record_utterance

        while not self._shutdown.is_set():
            self._active.wait()
            if self._shutdown.is_set():
                break
            if not self._active.is_set():
                continue
            # High min_energy so the assistant's own audio doesn't self-trigger;
            # the user simply needs to speak up to barge in.
            wav = record_utterance(
                start_timeout=1.0, silence_seconds=0.5, max_seconds=4.0,
                min_energy=1100, energy_factor=3.5,
            )
            if self._shutdown.is_set() or not self._active.is_set():
                continue
            if wav is None:
                continue
            try:
                text = voice_in.transcribe(wav, CONFIG.stt_language)
            except Exception:  # noqa: BLE001
                continue
            if not text:
                continue
            heard, command = split_on_wake(text, self._wake)
            if heard:
                self._log(f"🛑 barge-in! heard {text!r}")
                self._active.clear()
                self._controller.trigger(command or None)


class VoiceWorker(QThread):
    """Background listen/think/speak loop. Emits overlay state changes."""

    state = Signal(str, str)   # (overlay_state, caption)
    finished_service = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._running = True
        self.lang = CONFIG.target_language
        self.wake = CONFIG.wake_word
        self.store = SessionStore()
        self.store.start_session(language=self.lang)
        self.store.set_consent(_now())  # running the service implies consent
        self.interrupt = InterruptController()
        self.barge = BargeInListener(self.wake, self.interrupt, self._log)

    # ── helpers ──────────────────────────────────────────────────────
    def _log(self, msg: str) -> None:
        """Print a timestamped log line so the terminal shows live progress."""
        ts = datetime.now().strftime("%H:%M:%S")
        print(f"[{ts}] {msg}", flush=True)

    def _set(self, state: str, caption: str = "") -> None:
        self.state.emit(state, caption)

    def _speak(self, text_native: str, caption: str = "Speaking…") -> bool:
        """Speak, allowing the user to barge in (say wake word) or click Stop.
        Returns True if interrupted."""
        self._set("speaking", caption)
        self._log(f"speaking ({len(text_native)} chars)… (say \"{self.wake}\" or click ■ to stop)")
        self.barge.activate()
        interrupted = tts_speak(text_native, self.lang, should_stop=self.interrupt.is_set)
        self.barge.deactivate()
        if interrupted:
            self._log("⏹ interrupted")
        else:
            self._log("done speaking")
        return interrupted

    def stop(self) -> None:
        self._running = False
        self.interrupt.trigger()  # break any in-progress speech
        self.barge.shutdown()

    # ── main loop ────────────────────────────────────────────────────
    def run(self) -> None:  # noqa: D401
        from vad import record_utterance

        self._log("voice worker started")
        self._log(f'wake word = "{self.wake}"  ·  input STT = {CONFIG.stt_language}  ·  output = {self.lang}')
        self.barge.start()

        # Greet so the user knows it's live (best-effort).
        try:
            tts_speak(to_native(f"Assistant ready. Say {self.wake} to wake me.", self.lang), self.lang)
        except Exception as exc:  # noqa: BLE001
            self._log(f"(greeting skipped: {exc})")

        while self._running:
            # ── STAGE 1: sleep, wait for the wake word only ──────────
            self.interrupt.clear()
            self._set("idle")
            self._log(f'😴 sleeping · listening for wake word "{self.wake}"…')
            wav = record_utterance(start_timeout=3600, silence_seconds=0.7, log=self._log)
            if not self._running:
                break
            if wav is None:
                continue

            self._log(f"heard audio ({len(wav)} bytes) · transcribing for wake word…")
            transcript = voice_in.transcribe(wav, CONFIG.stt_language)
            if not transcript:
                self._log("empty transcript · back to sleep")
                continue
            print(f"[heard] {transcript!r}", flush=True)

            heard, command = split_on_wake(transcript, self.wake)
            if not heard:
                self._log(f'no wake word in "{transcript}" · ignoring')
                continue

            # ── Wake confirmed ───────────────────────────────────────
            self._log("✅ WAKE WORD detected!")
            if command:
                # User said wake + command in one breath → honor it directly.
                self._log(f"bundled command in same breath: {command!r}")
                self._set("wake", "Got it…")
                self._handle_and_drain(command)
            else:
                # STAGE 2: Siri-style — confirm, then listen fresh.
                self._log("acknowledging · then listening for your command")
                self._set("wake", "Yes? I'm listening…")
                try:
                    tts_speak(to_native("Yes?", self.lang), self.lang)
                except Exception as exc:  # noqa: BLE001
                    self._log(f"(ack skipped: {exc})")
                self._listen_and_handle()

            # Stay awake briefly for natural follow-ups (no wake word needed).
            self._followup_window()

    def _handle_and_drain(self, text: str) -> None:
        """Handle a command, then service any barge-in interrupts that fired
        while the assistant was speaking — so 'alex' / Stop chains naturally."""
        from vad import record_utterance

        self._handle(text)
        while self._running and self.interrupt.is_set():
            cmd = self.interrupt.take_command()
            self.interrupt.clear()
            if cmd is None:
                # Stop button or wake-only barge-in → capture a fresh command.
                self._set("listening", "Listening…")
                self._log("🎤 interrupted — listening for new command…")
                wav = record_utterance(start_timeout=6, silence_seconds=0.8, log=self._log)
                if wav is None:
                    self._log("nothing said after interrupt · returning to sleep")
                    break
                cmd = voice_in.transcribe(wav, CONFIG.stt_language)
                print(f"[command] {cmd!r}", flush=True)
                if not cmd.strip():
                    break
            else:
                self._log(f"handling barge-in command: {cmd!r}")
            self._handle(cmd)

    def _listen_and_handle(self) -> bool:
        """Record one command utterance and handle it. Returns False if nothing
        was said."""
        from vad import record_utterance

        self._set("listening", "Listening…")
        self._log("🎤 listening for your command (auto-stops on silence)…")
        wav = record_utterance(start_timeout=7, silence_seconds=0.8, log=self._log)
        if wav is None:
            self._log("heard nothing · going back to sleep")
            return False
        self._log(f"got command audio ({len(wav)} bytes) · transcribing…")
        text = voice_in.transcribe(wav, CONFIG.stt_language)
        print(f"[command] {text!r}", flush=True)
        if not text.strip():
            self._log("blank command · ignoring")
            return False
        self._handle_and_drain(text)
        return True

    def _followup_window(self, rounds: int = 3) -> None:
        for i in range(rounds):
            if not self._running:
                return
            self._log(f"follow-up window {i + 1}/{rounds} · ask again (no wake word needed)")
            self._set("listening", "Anything else?")
            spoke = self._listen_and_handle()
            if not spoke:
                self._log("no follow-up · returning to sleep")
                return

    # ── command routing ──────────────────────────────────────────────
    def _handle(self, text: str) -> None:
        intent = voice_in.detect_intent(text)
        print(f"[intent] {intent}", flush=True)

        if intent == "STOP":
            self._log("intent STOP · shutting down")
            self._speak(to_native("Goodbye.", self.lang), "Goodbye")
            self._running = False
            return

        if intent == "SUMMARIZE":
            self._do_summary()
            return

        if intent == "SETTINGS":
            self._do_settings(text)
            return

        # CAPTURE or ASK_QUESTION → screenshot + analyze.
        self._do_screen_query(text, intent)

    def _do_screen_query(self, text: str, intent: str) -> None:
        try:
            self._set("processing", "Capturing screen…")
            self._log("📸 capturing screenshot…")
            cap = capture_mod.grab_screen()
            img = preprocess.resize_for_api(cap.image_bytes)
            self._log(f"screenshot ready ({len(img)} bytes)")

            self._set("processing", "Reading the screen…")
            self._log("running OCR on screenshot…")
            ocr_text = preprocess.ocr(img)
            self._log(f"OCR extracted {len(ocr_text)} chars")

            # ChatGPT-style memory: feed prior turns so it stays in context.
            history = self.store.get_conversation(k=10)
            if history:
                self._log(f"recalling {history.count(chr(10)) + 1} lines of prior conversation")

            self._set("processing", "Thinking…")
            if intent == "CAPTURE":
                self._log("asking GPT-4o to explain the screen…")
                answer_en, insight = understanding.explain(img, ocr_text, history)
                user_turn = "Explain my screen"
            else:
                self._log(f"asking GPT-4o your question: {text!r}")
                answer_en = understanding.answer_about_image(text, img, ocr_text, history)
                insight = answer_en.split("\n", 1)[0][:120]
                user_turn = text
            self._log(f"GPT-4o replied ({len(answer_en)} chars)")

            img_path = _ts_filename()
            img_path.write_bytes(img)
            self._log(f"translating answer to {self.lang}…")
            answer_native = to_native(answer_en, self.lang)
            self.store.add_capture(
                CaptureRecord(
                    timestamp=_now(),
                    source_type="screenshot",
                    image_path=str(img_path),
                    ocr_text=ocr_text,
                    explanation_en=answer_en,
                    explanation_native=answer_native,
                    insight_oneline=insight,
                )
            )
            # Always record the turn so future questions can refer back to it.
            self.store.add_interaction(
                "question" if intent != "CAPTURE" else "explain",
                user_turn, answer_en, answer_native,
            )

            print(f"[answer] {answer_en}", flush=True)
            self._speak(answer_native, insight[:60] or "Speaking…")
        except Exception as exc:  # noqa: BLE001
            print(f"[service] screen query error: {exc}", flush=True)
            self._speak(to_native("Sorry, I couldn't read the screen.", self.lang), "Error")

    def _do_summary(self) -> None:
        try:
            self._set("processing", "Summarizing…")
            context = self.store.get_context(k=30)
            convo = self.store.get_conversation(k=20)
            if convo:
                context = f"{context}\n\nDialogue so far:\n{convo}"
            summary_en = understanding.summarize(context)
            summary_native = to_native(summary_en, self.lang)
            self.store.add_interaction("summary", "Summarize the session", summary_en, summary_native)
            print(f"[summary] {summary_en}", flush=True)
            self._speak(summary_native, "Summary")
        except Exception as exc:  # noqa: BLE001
            print(f"[service] summary error: {exc}", flush=True)
            self._speak(to_native("Sorry, I couldn't summarize.", self.lang), "Error")

    def _do_settings(self, text: str) -> None:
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
                self._speak(to_native(f"Language set to {name}.", code), f"Language: {name}")
                return
        self._speak(to_native("Tell me a language like Hindi, Tamil, or Telugu.", self.lang), "Settings")

    def cleanup(self) -> None:
        try:
            self.store.end_session()
            self.store.close()
        except Exception:  # noqa: BLE001
            pass


def main() -> int:
    print("=" * 60, flush=True)
    print("InsightReader · starting up… (loading models & audio)", flush=True)
    print("=" * 60, flush=True)
    problems = CONFIG.validate()
    if problems:
        print("Configuration problems:", flush=True)
        for p in problems:
            print(f"  - {p}", flush=True)
        print("Fill in .env before running.\n", flush=True)

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)  # overlay hides itself; don't quit

    worker = VoiceWorker()

    overlay = ListeningOverlay()
    # Clicking the Stop button fires the same interrupt as saying the wake word.
    stop_button = StopButton(on_click=worker.interrupt.trigger)
    controller = OverlayController(overlay, stop_button)

    worker.state.connect(controller.set)

    def _on_finished() -> None:
        worker.cleanup()
        app.quit()

    worker.finished.connect(_on_finished)
    worker.start()

    print(f'InsightReader service running. Say "{CONFIG.wake_word}" to wake. Ctrl+C to quit.', flush=True)
    print('While it speaks, say the wake word or click the red ■ button to interrupt.', flush=True)

    # Allow Ctrl+C to stop cleanly.
    def _sigint(*_a):
        worker.stop()
    try:
        import signal
        signal.signal(signal.SIGINT, _sigint)
    except Exception:  # noqa: BLE001
        pass

    code = app.exec()
    worker.stop()
    worker.wait(3000)
    worker.cleanup()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
