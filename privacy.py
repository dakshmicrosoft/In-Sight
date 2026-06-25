"""
privacy.py — explicit consent gate. No capture happens without consent.

Consent is spoken (Sarvam TTS) and shown (console / UI), then persisted in
SQLite. Mandatory per the build spec §11.
"""

from __future__ import annotations

from datetime import datetime, timezone

from config import CONFIG
from session import SessionStore

CONSENT_MESSAGE_EN = (
    "Your screen will be captured and stored locally on this machine under "
    "our privacy guidelines to help explain it. Captured images and text are "
    "sent to OpenAI and Sarvam for processing. Say yes to continue, or no to cancel."
)

_AFFIRMATIVE = ("yes", "yeah", "yep", "sure", "ok", "okay", "continue", "haan", "ha", "हाँ", "हां", "जी")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_affirmative(text: str) -> bool:
    t = (text or "").strip().lower()
    return any(word in t for word in _AFFIRMATIVE)


def consent_required(store: SessionStore) -> bool:
    """True if we must prompt for consent (no prior consent on record)."""
    return not store.has_prior_consent()


def show_consent(store: SessionStore, *, speak_fn=None, listen_fn=None) -> bool:
    """Present the consent prompt (spoken + visual), capture the user's
    answer, persist it, and return whether consent was granted.

    `speak_fn(text, lang)` and `listen_fn() -> str` are injected so this
    module stays decoupled from the audio stack (and is easy to test).
    """
    # Localize + speak the consent message.
    spoken = CONSENT_MESSAGE_EN
    if speak_fn is not None:
        try:
            from localize import to_native

            spoken = to_native(CONSENT_MESSAGE_EN, CONFIG.target_language)
        except Exception:  # noqa: BLE001 - never block consent on translation
            spoken = CONSENT_MESSAGE_EN

    print("\n" + "=" * 64)
    print("PRIVACY CONSENT")
    print(CONSENT_MESSAGE_EN)
    print("=" * 64)

    if speak_fn is not None:
        speak_fn(spoken, CONFIG.target_language)

    # Gather the answer: by voice if available, else console input.
    answer = ""
    if listen_fn is not None:
        answer = listen_fn()
        print(f"(heard) {answer!r}")
    if not answer:
        try:
            answer = input("Type 'yes' to continue: ")
        except EOFError:
            answer = ""

    granted = is_affirmative(answer)
    if granted:
        store.set_consent(_now())
        print("Consent granted. Capture is enabled.")
    else:
        print("Consent NOT granted. No capture will occur.")
    return granted


def revoke_consent(store: SessionStore) -> None:
    """Revoke consent for the current session and delete its data."""
    removed = store.delete_session_data()
    store.conn.execute(
        "UPDATE sessions SET consent_at = NULL WHERE id = ?", (store.session_id,)
    )
    store.conn.commit()
    print(f"Consent revoked. Removed {len(removed)} stored file(s).")


if __name__ == "__main__":
    s = SessionStore()
    s.start_session(language=CONFIG.target_language)
    print("consent_required:", consent_required(s))
    ok = show_consent(s)  # console-only test
    print("granted:", ok)
    s.close()
