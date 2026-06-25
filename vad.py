"""
vad.py — energy-based Voice Activity Detection recorder.

`record_utterance()` opens the mic, waits for you to start speaking, records
until you stop (trailing silence), and returns WAV bytes — so the mic shuts
off automatically when you finish, with no fixed time limit.

Run directly to test (speak, then pause):

    python vad.py
"""

from __future__ import annotations

import io
import queue
import wave

import numpy as np

SAMPLE_RATE = 16000
FRAME_MS = 30
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000  # 480


def _rms(frame: np.ndarray) -> float:
    if frame.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(frame.astype(np.float64) ** 2)))


def record_utterance(
    *,
    start_timeout: float = 10.0,
    max_seconds: float = 20.0,
    silence_seconds: float = 0.9,
    calibration_seconds: float = 0.4,
    energy_factor: float = 3.0,
    min_energy: float = 350.0,
    on_speech_start=None,
    log=None,
) -> bytes | None:
    """Record one spoken utterance using energy-based VAD.

    Returns WAV bytes, or None if no speech began within `start_timeout`.
    `on_speech_start` (optional) is called once when speech is first detected.
    `log` (optional) is a callable(msg) for verbose status output.
    """
    import sounddevice as sd  # lazy import

    def _log(msg: str) -> None:
        if log:
            log(msg)

    q: "queue.Queue[np.ndarray]" = queue.Queue()

    def _cb(indata, _frames, _time, _status):
        q.put(indata[:, 0].copy())

    collected: list[np.ndarray] = []
    noise_frames: list[float] = []
    speaking = False
    speech_started = False
    silence_run = 0.0
    elapsed = 0.0
    wait_elapsed = 0.0
    frame_dt = FRAME_MS / 1000.0
    threshold = min_energy

    with sd.InputStream(
        samplerate=SAMPLE_RATE,
        channels=1,
        dtype="int16",
        blocksize=FRAME_SAMPLES,
        callback=_cb,
    ):
        while True:
            try:
                frame = q.get(timeout=1.0)
            except queue.Empty:
                if not speaking:
                    wait_elapsed += 1.0
                    if wait_elapsed >= start_timeout:
                        return None
                continue

            energy = _rms(frame)

            # Calibrate ambient noise before any speech.
            if not speaking and len(noise_frames) * frame_dt < calibration_seconds:
                noise_frames.append(energy)
                if len(noise_frames) * frame_dt >= calibration_seconds:
                    noise = float(np.mean(noise_frames)) if noise_frames else 0.0
                    threshold = max(min_energy, noise * energy_factor)
                    _log(f"mic calibrated · noise={noise:.0f} threshold={threshold:.0f}")
                continue

            if not speaking:
                wait_elapsed += frame_dt
                if energy >= threshold:
                    speaking = True
                    speech_started = True
                    collected.append(frame)
                    _log(f"speech started · energy={energy:.0f} >= {threshold:.0f}")
                    if on_speech_start:
                        on_speech_start()
                elif wait_elapsed >= start_timeout:
                    _log(f"no speech within {start_timeout:.0f}s · giving up")
                    return None
            else:
                collected.append(frame)
                elapsed += frame_dt
                if energy < threshold:
                    silence_run += frame_dt
                    if silence_run >= silence_seconds:
                        _log(f"silence {silence_seconds:.1f}s · stopping · spoke {elapsed:.1f}s")
                        break
                else:
                    silence_run = 0.0
                if elapsed >= max_seconds:
                    _log(f"max {max_seconds:.0f}s reached · stopping")
                    break

    if not speech_started or not collected:
        return None

    audio = np.concatenate(collected)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(audio.tobytes())
    return buf.getvalue()


if __name__ == "__main__":
    print("Listening… speak, then pause to finish.")
    wav = record_utterance()
    if wav is None:
        print("No speech detected.")
    else:
        print(f"Captured {len(wav)} bytes of audio.")
        # Optionally transcribe if Sarvam key is present.
        try:
            from voice_in import transcribe

            print("Transcript:", transcribe(wav))
        except Exception as exc:  # noqa: BLE001
            print("(transcription skipped):", exc)
