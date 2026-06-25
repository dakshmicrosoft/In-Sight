"""
session.py — SQLite-backed session memory.

Stores every capture and interaction locally (privacy-guarded) so the
assistant can answer follow-up questions and produce a session summary.

Run directly for a quick self-test:

    python session.py
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from config import DB_PATH


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY,
  started_at TEXT,
  ended_at TEXT,
  language TEXT,
  consent_at TEXT
);

CREATE TABLE IF NOT EXISTS captures (
  id INTEGER PRIMARY KEY,
  session_id INTEGER,
  timestamp TEXT,
  source_type TEXT,
  image_path TEXT,
  ocr_text TEXT,
  explanation_en TEXT,
  explanation_native TEXT,
  insight_oneline TEXT
);

CREATE TABLE IF NOT EXISTS interactions (
  id INTEGER PRIMARY KEY,
  session_id INTEGER,
  timestamp TEXT,
  type TEXT,
  user_query_text TEXT,
  answer_en TEXT,
  answer_native TEXT
);
"""


@dataclass
class CaptureRecord:
    timestamp: str
    source_type: str
    image_path: str
    ocr_text: str
    explanation_en: str
    explanation_native: str
    insight_oneline: str


class SessionStore:
    """Thin SQLite wrapper holding one active session at a time."""

    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False: the watcher runs on a background thread.
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(_SCHEMA)
        self.conn.commit()
        self.session_id: Optional[int] = None

    # ── session lifecycle ────────────────────────────────────────────
    def start_session(self, language: str, consent_at: Optional[str] = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO sessions (started_at, language, consent_at) VALUES (?, ?, ?)",
            (_now(), language, consent_at),
        )
        self.conn.commit()
        self.session_id = cur.lastrowid
        return self.session_id

    def set_consent(self, consent_at: Optional[str] = None) -> None:
        if self.session_id is None:
            return
        self.conn.execute(
            "UPDATE sessions SET consent_at = ? WHERE id = ?",
            (consent_at or _now(), self.session_id),
        )
        self.conn.commit()

    def has_prior_consent(self) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM sessions WHERE consent_at IS NOT NULL LIMIT 1"
        ).fetchone()
        return row is not None

    def end_session(self) -> None:
        if self.session_id is None:
            return
        self.conn.execute(
            "UPDATE sessions SET ended_at = ? WHERE id = ?",
            (_now(), self.session_id),
        )
        self.conn.commit()

    # ── writes ───────────────────────────────────────────────────────
    def add_capture(self, rec: CaptureRecord) -> int:
        cur = self.conn.execute(
            """INSERT INTO captures
               (session_id, timestamp, source_type, image_path, ocr_text,
                explanation_en, explanation_native, insight_oneline)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                self.session_id,
                rec.timestamp,
                rec.source_type,
                rec.image_path,
                rec.ocr_text,
                rec.explanation_en,
                rec.explanation_native,
                rec.insight_oneline,
            ),
        )
        self.conn.commit()
        return cur.lastrowid

    def add_interaction(
        self,
        itype: str,
        user_query_text: str,
        answer_en: str,
        answer_native: str,
    ) -> int:
        cur = self.conn.execute(
            """INSERT INTO interactions
               (session_id, timestamp, type, user_query_text, answer_en, answer_native)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (self.session_id, _now(), itype, user_query_text, answer_en, answer_native),
        )
        self.conn.commit()
        return cur.lastrowid

    # ── reads ────────────────────────────────────────────────────────
    def last_capture(self) -> Optional[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM captures WHERE session_id = ? ORDER BY id DESC LIMIT 1",
            (self.session_id,),
        ).fetchone()

    def get_context(self, k: int = 5) -> str:
        """Concatenate the last K captures (insight + OCR + explanation)
        into grounding context for Q&A / summary."""
        rows = self.conn.execute(
            """SELECT timestamp, insight_oneline, ocr_text, explanation_en
               FROM captures WHERE session_id = ? ORDER BY id DESC LIMIT ?""",
            (self.session_id, k),
        ).fetchall()
        rows = list(reversed(rows))  # chronological order
        if not rows:
            return "(No captures yet in this session.)"
        blocks = []
        for i, r in enumerate(rows, 1):
            blocks.append(
                f"[Capture {i} @ {r['timestamp']}]\n"
                f"Insight: {r['insight_oneline']}\n"
                f"OCR text: {r['ocr_text']}\n"
                f"Explanation: {r['explanation_en']}"
            )
        return "\n\n".join(blocks)

    def get_conversation(self, k: int = 10) -> str:
        """Return the recent dialogue (user turns + assistant answers) as a
        ChatGPT-style transcript so follow-ups can reference earlier requests
        and their answers. Chronological, last `k` turns."""
        rows = self.conn.execute(
            """SELECT timestamp, type, user_query_text, answer_en
               FROM interactions WHERE session_id = ? ORDER BY id DESC LIMIT ?""",
            (self.session_id, k),
        ).fetchall()
        rows = list(reversed(rows))  # chronological order
        if not rows:
            return ""
        turns: list[str] = []
        for r in rows:
            user = (r["user_query_text"] or "").strip()
            assistant = (r["answer_en"] or "").strip()
            if user:
                turns.append(f"User: {user}")
            if assistant:
                turns.append(f"Assistant: {assistant}")
        return "\n".join(turns)

    # ── privacy controls ─────────────────────────────────────────────
    def delete_session_data(self) -> list[str]:
        """Delete current session's captures + interactions and the image
        files on disk. Returns the list of removed file paths."""
        removed: list[str] = []
        if self.session_id is None:
            return removed
        rows = self.conn.execute(
            "SELECT image_path FROM captures WHERE session_id = ?",
            (self.session_id,),
        ).fetchall()
        for r in rows:
            p = r["image_path"]
            if p and Path(p).exists():
                try:
                    Path(p).unlink()
                    removed.append(p)
                except OSError:
                    pass
        self.conn.execute("DELETE FROM captures WHERE session_id = ?", (self.session_id,))
        self.conn.execute("DELETE FROM interactions WHERE session_id = ?", (self.session_id,))
        self.conn.commit()
        return removed

    def close(self) -> None:
        self.conn.close()


if __name__ == "__main__":
    store = SessionStore()
    sid = store.start_session(language="hi-IN", consent_at=_now())
    print(f"Started session {sid}")
    store.add_capture(
        CaptureRecord(
            timestamp=_now(),
            source_type="screenshot",
            image_path="(test)",
            ocr_text="Q3 revenue 1,20,000 up 15%",
            explanation_en="Revenue grew 15% in Q3.",
            explanation_native="(translated)",
            insight_oneline="Q3 revenue is up 15%.",
        )
    )
    print("Context:\n", store.get_context())
    store.end_session()
    store.close()
    print("Self-test OK.")
