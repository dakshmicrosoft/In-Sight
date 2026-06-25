"""
understanding.py — OpenAI GPT-4o vision: explain / answer / summarize.

GROUNDING IS NON-NEGOTIABLE: every number spoken must appear in the OCR
text. The system prompt enforces this; we never post-process figures in.

Run directly to test on an image:

    python understanding.py path/to/image.png
"""

from __future__ import annotations

import base64
import sys
from pathlib import Path

from openai import OpenAI

from config import CONFIG, EXEMPLARS_DIR

_client: OpenAI | None = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(api_key=CONFIG.openai_api_key)
    return _client


SYSTEM_PROMPT = """\
You are an assistant that explains on-screen content to a blind user.
You will receive (a) a screenshot and (b) OCR-extracted text from that screenshot.

Rules:
1. Lead with ONE sentence: the single most important insight or takeaway.
2. Then give a structured explanation (what the screen is, key sections, what the data says).
3. For dashboards/charts: describe trends, comparisons, anomalies — not just numbers.
4. GROUNDING: Only state numbers, names, and figures that appear in the OCR text.
   If a value is unclear or missing, say "I can't read that clearly" — never guess.
5. Be concise and structured for listening, not reading. Use short sentences.
6. Respond in ENGLISH (translation happens downstream).
7. If you are uncertain about anything visual, say so explicitly."""

QA_SYSTEM_PROMPT = """\
You are an assistant helping a blind user recall and reason over what was
shown on their screen during this session. You are given the session context
(past insights, OCR text, and explanations). Answer the user's question.

Rules:
1. GROUNDING: Only state numbers/names/figures that appear in the provided
   context's OCR text. Never invent figures. If the answer is not in the
   context, say so plainly.
2. Be concise and structured for listening. Short sentences.
3. Respond in ENGLISH (translation happens downstream)."""

SUMMARY_SYSTEM_PROMPT = """\
You summarize a whole screen-reading session for a blind user. You are given
the session context (past insights, OCR text, explanations).

Rules:
1. Start with the single biggest takeaway of the session in one sentence.
2. Then list the key points, one short sentence each.
3. GROUNDING: only use numbers/figures present in the context. Never guess.
4. Respond in ENGLISH (translation happens downstream)."""


def _load_exemplars(max_chars: int = 4000) -> str:
    """Load business-insight style exemplars to steer insight quality."""
    if not EXEMPLARS_DIR.exists():
        return ""
    parts: list[str] = []
    for p in sorted(EXEMPLARS_DIR.glob("*.md")):
        parts.append(p.read_text(encoding="utf-8"))
    blob = "\n\n".join(parts).strip()
    return blob[:max_chars]


def _b64_image(image_bytes: bytes) -> str:
    return base64.b64encode(image_bytes).decode("ascii")


def explain(image_bytes: bytes, ocr_text: str, history: str = "") -> tuple[str, str]:
    """Return (explanation_en, insight_oneline) grounded on OCR text.
    `history` is the prior conversation transcript for continuity."""
    exemplars = _load_exemplars()
    style_hint = (
        f"\n\nHere are examples of the style and depth of insight expected:\n{exemplars}"
        if exemplars
        else ""
    )
    convo = (
        f"\n\nEarlier in this session (for continuity, refer back if relevant):\n{history}"
        if history.strip()
        else ""
    )
    user_text = (
        f"OCR text from screen:\n{ocr_text}\n\n"
        f"Explain this screen following the rules.{convo}{style_hint}"
    )
    resp = _get_client().chat.completions.create(
        model=CONFIG.openai_model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_text},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/png;base64,{_b64_image(image_bytes)}"
                        },
                    },
                ],
            },
        ],
        max_tokens=700,
        temperature=0.2,
    )
    explanation = (resp.choices[0].message.content or "").strip()
    insight = explanation.split("\n", 1)[0].split(". ")[0].strip()
    return explanation, insight


def answer(question: str, session_context: str) -> str:
    """Answer a follow-up question grounded in session history."""
    resp = _get_client().chat.completions.create(
        model=CONFIG.openai_model,
        messages=[
            {"role": "system", "content": QA_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"Session context:\n{session_context}\n\n"
                    f"Question: {question}"
                ),
            },
        ],
        max_tokens=500,
        temperature=0.2,
    )
    return (resp.choices[0].message.content or "").strip()


def answer_about_image(question: str, image_bytes: bytes, ocr_text: str, history: str = "") -> str:
    """Answer a specific question about a freshly captured screen, grounded on
    both the image and its OCR text. Used by the voice service so the user can
    ask things like "what's the revenue trend?" about the current screen.
    `history` is the prior conversation transcript so follow-ups like
    "what about the previous one?" resolve correctly."""
    convo = (
        f"Conversation so far (refer back to resolve follow-ups):\n{history}\n\n"
        if history.strip()
        else ""
    )
    user_text = (
        f"{convo}"
        f"OCR text from the current screen:\n{ocr_text}\n\n"
        f"Question about this screen: {question}\n\n"
        "Answer concisely for listening. Only use numbers/names present in the "
        "OCR text; if it's not visible, say so."
    )
    resp = _get_client().chat.completions.create(
        model=CONFIG.openai_model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_text},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/png;base64,{_b64_image(image_bytes)}"
                        },
                    },
                ],
            },
        ],
        max_tokens=500,
        temperature=0.2,
    )
    return (resp.choices[0].message.content or "").strip()


def summarize(session_context: str) -> str:
    """Summarize the whole session."""
    resp = _get_client().chat.completions.create(
        model=CONFIG.openai_model,
        messages=[
            {"role": "system", "content": SUMMARY_SYSTEM_PROMPT},
            {"role": "user", "content": f"Session context:\n{session_context}"},
        ],
        max_tokens=600,
        temperature=0.2,
    )
    return (resp.choices[0].message.content or "").strip()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python understanding.py <image_path>")
        raise SystemExit(1)
    from preprocess import ocr as _ocr, resize_for_api

    raw = Path(sys.argv[1]).read_bytes()
    img = resize_for_api(raw)
    text = _ocr(img)
    explanation, insight = explain(img, text)
    print("INSIGHT:", insight)
    print("\nEXPLANATION:\n", explanation)
