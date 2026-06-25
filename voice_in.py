"""
voice_in.py — microphone capture + Sarvam STT (Saarika) + intent detection.

STT endpoint: POST https://api.sarvam.ai/speech-to-text  (multipart form)
Auth header:  api-subscription-key: <SARVAM_API_KEY>

Run directly to record 5s and transcribe + classify:

    python voice_in.py
"""

from __future__ import annotations

import io
import wave

import numpy as np

import requests

from config import CONFIG

STT_URL = "https://api.sarvam.ai/speech-to-text"

# ── intent vocabulary (keyword rules first; LLM classifier is a later upgrade)
_INTENT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "SUMMARIZE": ("summary", "summarize", "summarise", "wrap up", "recap", "overall"),
    "STOP": ("stop", "quit", "exit", "goodbye", "shut down", "close"),
    "SETTINGS": ("settings", "language", "change language", "configure", "preferences"),
    "CAPTURE": (
        "capture", "explain my screen", "explain this", "read my screen",
        "what's on screen", "what is on screen", "describe", "read this",
        "look at", "scan",
    ),
}

# Question words strongly imply ASK_QUESTION when no other intent matched.
_QUESTION_HINTS = ("what", "why", "how", "when", "which", "who", "was", "did", "tell me", "?")


def detect_intent(text: str) -> str:
    """Classify text into CAPTURE | ASK_QUESTION | SUMMARIZE | STOP | SETTINGS."""
    t = (text or "").strip().lower()
    if not t:
        return "ASK_QUESTION"
    # Priority order matters: STOP/SUMMARIZE/SETTINGS before generic capture.
    for intent in ("STOP", "SUMMARIZE", "SETTINGS", "CAPTURE"):
        if any(kw in t for kw in _INTENT_KEYWORDS[intent]):
            return intent
    if any(h in t for h in _QUESTION_HINTS):
        return "ASK_QUESTION"
    return "ASK_QUESTION"


def record_audio(seconds: float = 5.0, sample_rate: int = 16000) -> bytes:
    """Record mono 16kHz audio from the default mic and return WAV bytes."""
    import sounddevice as sd  # lazy import for headless environments

    frames = sd.rec(
        int(seconds * sample_rate),
        samplerate=sample_rate,
        channels=1,
        dtype="int16",
    )
    sd.wait()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)  # int16
        wf.setframerate(sample_rate)
        wf.writeframes(frames.tobytes())
    return buf.getvalue()


def transcribe(wav_bytes: bytes, language_code: str | None = None) -> str:
    """Send WAV audio to Sarvam STT and return the transcript text.

    Defaults to CONFIG.stt_language (the INPUT recognition language), NOT the
    output/target language — so an English wake word and commands transcribe
    correctly even when spoken answers are in another language.
    """
    language_code = language_code or CONFIG.stt_language
    headers = {"api-subscription-key": CONFIG.sarvam_api_key}
    files = {"file": ("audio.wav", wav_bytes, "audio/wav")}
    data = {"model": CONFIG.sarvam_stt_model, "language_code": language_code}
    try:
        resp = requests.post(STT_URL, headers=headers, files=files, data=data, timeout=60)
        resp.raise_for_status()
        return resp.json().get("transcript", "").strip()
    except (requests.RequestException, ValueError) as exc:
        print(f"[voice_in] STT failed ({exc}).")
        return ""


def listen(seconds: float = 5.0) -> str:
    """Record from mic → transcribe → return text."""
    wav = record_audio(seconds)
    return transcribe(wav)


if __name__ == "__main__":
    print("Recording 5 seconds… speak now.")
    text = listen(5.0)
    print("Transcript:", text)
    print("Intent:", detect_intent(text))
