"""
config.py — central configuration and secrets loader.

Loads `.env` and exposes typed settings used across every module.
Run directly to print the resolved (non-secret) configuration:

    python config.py
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# Load .env from the project root (next to this file).
_PROJECT_ROOT = Path(__file__).resolve().parent
load_dotenv(_PROJECT_ROOT / ".env")

# Local, privacy-guarded storage for captures + session DB.
DATA_DIR = _PROJECT_ROOT / "data"
CAPTURES_DIR = DATA_DIR / "captures"
DB_PATH = DATA_DIR / "sessions.db"
EXEMPLARS_DIR = _PROJECT_ROOT / "exemplars"


def _get_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _get_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    try:
        return int(raw) if raw is not None else default
    except ValueError:
        return default


@dataclass(frozen=True)
class Config:
    # Secrets
    openai_api_key: str = field(default_factory=lambda: os.getenv("OPENAI_API_KEY", ""))
    sarvam_api_key: str = field(default_factory=lambda: os.getenv("SARVAM_API_KEY", ""))

    # Localization
    target_language: str = field(default_factory=lambda: os.getenv("TARGET_LANGUAGE", "hi-IN"))

    # Voice service
    wake_word: str = field(default_factory=lambda: os.getenv("WAKE_WORD", "alex"))
    # Language Sarvam STT uses to TRANSCRIBE your speech (input). This is
    # separate from target_language (the spoken OUTPUT language). Use
    # "unknown" to auto-detect, or e.g. "en-IN" if you give commands in English.
    stt_language: str = field(default_factory=lambda: os.getenv("STT_LANGUAGE", "en-IN"))

    # OpenAI
    openai_model: str = field(default_factory=lambda: os.getenv("OPENAI_MODEL", "gpt-4o"))

    # Sarvam
    sarvam_stt_model: str = field(default_factory=lambda: os.getenv("SARVAM_STT_MODEL", "saarika:v2.5"))
    sarvam_tts_model: str = field(default_factory=lambda: os.getenv("SARVAM_TTS_MODEL", "bulbul:v2"))
    sarvam_tts_speaker: str = field(default_factory=lambda: os.getenv("SARVAM_TTS_SPEAKER", "anushka"))
    sarvam_translate_model: str = field(default_factory=lambda: os.getenv("SARVAM_TRANSLATE_MODEL", "mayura:v1"))

    # Watcher
    capture_interval_seconds: int = field(default_factory=lambda: _get_int("CAPTURE_INTERVAL_SECONDS", 5))
    change_diff_threshold: int = field(default_factory=lambda: _get_int("CHANGE_DIFF_THRESHOLD", 12))
    auto_explain: bool = field(default_factory=lambda: _get_bool("AUTO_EXPLAIN", False))

    # Capture / preprocessing
    max_image_edge: int = field(default_factory=lambda: _get_int("MAX_IMAGE_EDGE", 1568))

    # Tesseract
    tesseract_cmd: str = field(default_factory=lambda: os.getenv("TESSERACT_CMD", ""))

    def validate(self) -> list[str]:
        """Return a list of human-readable problems (empty == OK)."""
        problems: list[str] = []
        if not self.openai_api_key or self.openai_api_key.startswith("sk-your-"):
            problems.append("OPENAI_API_KEY is missing or still the placeholder.")
        if not self.sarvam_api_key or self.sarvam_api_key.startswith("your-"):
            problems.append("SARVAM_API_KEY is missing or still the placeholder.")
        return problems


# Single shared instance.
CONFIG = Config()

# Ensure local data directories exist (privacy-guarded local storage).
CAPTURES_DIR.mkdir(parents=True, exist_ok=True)


if __name__ == "__main__":
    print("InsightReader configuration")
    print("-" * 40)
    print(f"target_language       : {CONFIG.target_language}")
    print(f"openai_model          : {CONFIG.openai_model}")
    print(f"sarvam_stt_model      : {CONFIG.sarvam_stt_model}")
    print(f"sarvam_tts_model      : {CONFIG.sarvam_tts_model}")
    print(f"sarvam_tts_speaker    : {CONFIG.sarvam_tts_speaker}")
    print(f"sarvam_translate_model: {CONFIG.sarvam_translate_model}")
    print(f"capture_interval (s)  : {CONFIG.capture_interval_seconds}")
    print(f"change_diff_threshold : {CONFIG.change_diff_threshold}")
    print(f"auto_explain          : {CONFIG.auto_explain}")
    print(f"max_image_edge        : {CONFIG.max_image_edge}")
    print(f"data_dir              : {DATA_DIR}")
    print(f"openai_api_key set    : {bool(CONFIG.openai_api_key)}")
    print(f"sarvam_api_key set    : {bool(CONFIG.sarvam_api_key)}")
    issues = CONFIG.validate()
    if issues:
        print("\nProblems:")
        for p in issues:
            print(f"  - {p}")
    else:
        print("\nAll required keys present.")
