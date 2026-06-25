"""
localize.py — Sarvam Translate (Mayura): English insight → native language.

Endpoint: POST https://api.sarvam.ai/translate
Auth header: api-subscription-key: <SARVAM_API_KEY>

Run directly to translate a phrase:

    python localize.py "Revenue grew 15% in Q3." hi-IN
"""

from __future__ import annotations

import sys

import requests

from config import CONFIG

TRANSLATE_URL = "https://api.sarvam.ai/translate"

# mayura:v1 rejects input longer than 1000 characters.
_CHAR_LIMIT = 950


def _chunk(text: str, limit: int = _CHAR_LIMIT) -> list[str]:
    """Split text into <=limit pieces on sentence/space boundaries."""
    text = text.strip()
    if len(text) <= limit:
        return [text] if text else []
    chunks: list[str] = []
    current = ""
    # Split on sentence enders first, falling back to spaces.
    for sentence in text.replace("। ", "।|").replace(". ", ".|").split("|"):
        while len(sentence) > limit:
            # Hard-wrap an over-long sentence on the last space before limit.
            cut = sentence.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            piece, sentence = sentence[:cut], sentence[cut:].lstrip()
            if current:
                chunks.append(current.strip())
                current = ""
            chunks.append(piece.strip())
        if len(current) + len(sentence) + 1 > limit and current:
            chunks.append(current.strip())
            current = sentence
        else:
            current += (" " if current else "") + sentence
    if current.strip():
        chunks.append(current.strip())
    return chunks


def _translate_chunk(text: str, lang: str, source_lang: str) -> str:
    headers = {
        "api-subscription-key": CONFIG.sarvam_api_key,
        "Content-Type": "application/json",
    }
    payload = {
        "input": text,
        "source_language_code": source_lang,
        "target_language_code": lang,
        "model": CONFIG.sarvam_translate_model,
        "mode": "formal",
    }
    resp = requests.post(TRANSLATE_URL, json=payload, headers=headers, timeout=30)
    resp.raise_for_status()
    return resp.json().get("translated_text", text)


def to_native(text: str, lang: str | None = None, source_lang: str = "en-IN") -> str:
    """Translate English text to the target Indian language.

    Long text is chunked to respect Mayura's 1000-character limit. Falls back
    to the original English text on any failure so the pipeline never
    hard-stops on a translation hiccup.
    """
    lang = lang or CONFIG.target_language
    if not text.strip():
        return text
    # No-op if target is already English.
    if lang.startswith("en"):
        return text

    try:
        parts = [_translate_chunk(c, lang, source_lang) for c in _chunk(text)]
        return " ".join(p for p in parts if p)
    except (requests.RequestException, ValueError) as exc:
        print(f"[localize] translation failed, using English. ({exc})")
        return text


if __name__ == "__main__":
    text = sys.argv[1] if len(sys.argv) > 1 else "Revenue grew 15% in Q3."
    lang = sys.argv[2] if len(sys.argv) > 2 else CONFIG.target_language
    print(to_native(text, lang))
