"""
speech_out.py — Sarvam TTS (Bulbul): native-language text → spoken audio.

Endpoint: POST https://api.sarvam.ai/text-to-speech
Auth header: api-subscription-key: <SARVAM_API_KEY>
Response: { "audios": ["<base64 WAV>", ...] }

Run directly to speak a phrase:

    python speech_out.py "नमस्ते, यह एक परीक्षण है।" hi-IN
"""

from __future__ import annotations

import base64
import io
import sys
import time
import wave

import numpy as np

import requests

from config import CONFIG

TTS_URL = "https://api.sarvam.ai/text-to-speech"

# bulbul:v2 caps at 1500 chars; v3 at 2500. Stay safely under.
_CHAR_LIMIT = 1400


def _chunk(text: str, limit: int = _CHAR_LIMIT) -> list[str]:
    """Split long text into <=limit chunks on sentence boundaries."""
    text = text.strip()
    if len(text) <= limit:
        return [text] if text else []
    chunks: list[str] = []
    current = ""
    for sentence in text.replace("। ", "।|").replace(". ", ".|").split("|"):
        if len(current) + len(sentence) + 1 > limit and current:
            chunks.append(current.strip())
            current = sentence
        else:
            current += (" " if current else "") + sentence
    if current.strip():
        chunks.append(current.strip())
    return chunks


def _synthesize(text: str, lang: str) -> list[bytes]:
    """Call Sarvam TTS and return a list of decoded WAV byte blobs."""
    headers = {
        "api-subscription-key": CONFIG.sarvam_api_key,
        "Content-Type": "application/json",
    }
    payload = {
        "text": text,
        "target_language_code": lang,
        "model": CONFIG.sarvam_tts_model,
        "speaker": CONFIG.sarvam_tts_speaker,
    }
    resp = requests.post(TTS_URL, json=payload, headers=headers, timeout=60)
    resp.raise_for_status()
    audios = resp.json().get("audios", [])
    return [base64.b64decode(a) for a in audios]


def _play_wav(wav_bytes: bytes, should_stop=None) -> bool:
    """Decode WAV bytes and play through the default output device.

    If `should_stop` (a callable returning bool) becomes true during playback,
    stops immediately. Returns True if it was interrupted, else False.
    """
    import sounddevice as sd  # imported lazily so headless tests don't fail

    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sample_rate = wf.getframerate()
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        frames = wf.readframes(wf.getnframes())

    dtype = {1: np.int8, 2: np.int16, 4: np.int32}.get(sampwidth, np.int16)
    audio = np.frombuffer(frames, dtype=dtype)
    if n_channels > 1:
        audio = audio.reshape(-1, n_channels)
    sd.play(audio, samplerate=sample_rate)
    if should_stop is None:
        sd.wait()
        return False
    # Poll so we can cut off the moment an interrupt is requested.
    while True:
        try:
            stream = sd.get_stream()
            active = stream.active
        except Exception:  # noqa: BLE001
            active = False
        if not active:
            return False
        if should_stop():
            sd.stop()
            return True
        time.sleep(0.05)


def speak(text: str, lang: str | None = None, should_stop=None) -> bool:
    """Synthesize and play `text` in the given language. Degrades gracefully:
    prints the text if audio can't be produced/played.

    `should_stop` (optional callable) lets a barge-in cut playback short.
    Returns True if playback was interrupted, else False.
    """
    lang = lang or CONFIG.target_language
    chunks = _chunk(text)
    if not chunks:
        return False
    try:
        for chunk in chunks:
            if should_stop is not None and should_stop():
                return True
            for wav in _synthesize(chunk, lang):
                if _play_wav(wav, should_stop):
                    return True
    except (requests.RequestException, ValueError, OSError) as exc:
        print(f"[speech_out] TTS/playback failed ({exc}). Text was:\n{text}")
    return False


if __name__ == "__main__":
    text = sys.argv[1] if len(sys.argv) > 1 else "Hello, this is a test."
    lang = sys.argv[2] if len(sys.argv) > 2 else CONFIG.target_language
    speak(text, lang)
