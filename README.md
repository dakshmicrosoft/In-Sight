# InsightReader — AI Screen Reader for the Blind

A voice-activated desktop assistant for blind and low-vision users. On a spoken
command it **captures the screen, understands it (dashboards, charts, PDFs,
images, documents), explains the _insight_ — not just the text — and speaks the
explanation back in the user's native Indian language.** It remembers the
session for follow-up questions and produces a session summary.

- **Reasoning:** OpenAI GPT-4o (vision), grounded on Tesseract OCR so numbers are never hallucinated.
- **Voice:** Sarvam STT (Saarika), Translate (Mayura), TTS (Bulbul).
- **Memory:** SQLite session store + local image files (privacy-guarded).
- **Privacy:** explicit spoken + visual consent before any capture.

---

## 1. Prerequisites

- **Python 3.10+**
- **Tesseract OCR** (for grounding text)
  - Windows: install from <https://github.com/UB-Mannheim/tesseract/wiki>, then either add it to `PATH` or set `TESSERACT_CMD` in `.env` (e.g. `C:\Program Files\Tesseract-OCR\tesseract.exe`).
  - macOS: `brew install tesseract`
  - Linux: `sudo apt install tesseract-ocr`
- A working **microphone** and **speakers**.
- API keys:
  - `OPENAI_API_KEY` — <https://platform.openai.com>
  - `SARVAM_API_KEY` — <https://dashboard.sarvam.ai> (used as the `api-subscription-key` header)

---

## 2. Setup

```powershell
# from the project root
python -m venv .venv
.\.venv\Scripts\Activate.ps1        # PowerShell

pip install -r requirements.txt

copy .env.example .env              # then edit .env and add your keys
```

Edit `.env`:

```
OPENAI_API_KEY=sk-...
SARVAM_API_KEY=...
TARGET_LANGUAGE=hi-IN               # hi-IN, te-IN, ta-IN, kn-IN, mr-IN, bn-IN, ...
# TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe   # if not on PATH
```

Verify configuration:

```powershell
python config.py
```

---

## 3. Run

**Background voice service with overlay (recommended — no window):**

```powershell
python service.py
```

- Runs in the background and listens for the wake word **"alex"** (set `WAKE_WORD` in `.env`).
- Say **"Alex"** → a small translucent **overlay** appears at the top of the screen showing the mic is on.
- Speak your query; when you **stop talking, the mic auto-stops** (voice-activity detection), it
  **takes a screenshot automatically**, analyzes it, and **speaks the answer** in your language.
- It stays awake briefly for natural **follow-up questions** (no need to repeat the wake word).
- Example commands:
  - "Alex, explain my screen."
  - "Alex, what does this chart show?"
  - "Alex, what's the revenue trend?"
  - "Alex, summarize."  ·  "Alex, change language to Tamil."  ·  "Alex, stop."
- The overlay is click-through and has **no taskbar entry** — it's an overlay, not a window.
- Press **Ctrl+C** in the terminal to quit the service.

**Image frontend (optional — manually upload an image or PDF):**

```powershell
python app_gui.py
```

- **Open Image / PDF**, **paste from clipboard**, or **drag & drop** a file onto the window.
- Pick a **language**, then click **Explain This Image**.
- See the **key insight**, full **English explanation**, and the **native-language**
  translation — and hear it spoken (toggle **Auto-speak**).
- Ask **follow-up questions** and generate a **session summary** over everything you uploaded.

**Full app (floating mic + voice + screen capture):**

```powershell
python main.py
```

- A **floating mic icon** appears (always on top, bottom-right; drag to move).
- **Click it** or press **Ctrl+Alt+I** to wake.
- On first run you must grant **privacy consent** (spoken + visual).
- Then say a command (examples below).

**Console mode (no UI, easier for first tests):**

```powershell
python orchestrator.py
# press Enter to "wake" and speak; type q + Enter to quit
```

---

## 4. Voice commands (intents)

| Say something like…                          | Intent         | Action |
|----------------------------------------------|----------------|--------|
| "Explain my screen", "read this", "describe" | **CAPTURE**    | Screenshot → grounded insight → native speech |
| "What was the takeaway?", "why did it drop?" | **ASK_QUESTION** | Answers from session history |
| "Give me a summary", "recap"                 | **SUMMARIZE**  | Summarizes the whole session |
| "Change language to Tamil"                   | **SETTINGS**   | Switches the target language |
| "Stop", "quit", "goodbye"                    | **STOP**       | Ends the session |

**Automatic capture:** a background watcher detects meaningful screen changes
and asks _"The screen has changed — would you like me to explain it?"_
Set `AUTO_EXPLAIN=true` in `.env` to explain automatically without asking.

---

## 5. Test each module independently

Every module has a `__main__` self-test:

```powershell
python config.py                       # show resolved config
python session.py                      # SQLite self-test
python capture.py                      # save a screenshot to _capture_test.png
python preprocess.py _capture_test.png # OCR an image
python understanding.py _capture_test.png   # OpenAI explain (needs OPENAI key)
python localize.py "Revenue grew 15%." hi-IN  # Sarvam translate (needs key)
python speech_out.py "Hello" en-IN     # Sarvam TTS playback (needs key)
python voice_in.py                     # record 5s, transcribe + classify (needs key)
python watcher.py                      # print screen-change events
python ui.py                           # preview the floating mic
```

**Suggested first end-to-end test (Phase 0 spine):**

```powershell
python capture.py                      # creates _capture_test.png
python understanding.py _capture_test.png
```

---

## 6. Privacy

- **No capture without consent** (spoken + visual on first run).
- **Local storage only** — images live in `data/captures/`, history in
  `data/sessions.db`. Both are git-ignored.
- Captured images/text **are sent to OpenAI and Sarvam** for processing; this is
  stated in the consent message.
- **User control:** `SessionStore.delete_session_data()` and
  `privacy.revoke_consent()` remove the current session's data and image files.
- **No silent auto-capture** unless you knowingly set `AUTO_EXPLAIN=true`.

---

## 7. Project structure

```
insight-reader/
├── .env / .env.example   # keys + settings
├── requirements.txt
├── main.py               # entry point → floating mic UI + orchestrator
├── service.py            # background voice service + overlay (wake word "alex")
├── overlay.py            # frameless translucent listening overlay
├── vad.py                # voice-activity-detection utterance recorder
├── app_gui.py            # image-upload desktop frontend (browse / drop / paste)
├── config.py             # settings + secrets
├── privacy.py            # consent gate
├── voice_in.py           # Sarvam STT + intent
├── capture.py            # mss screenshot + PyMuPDF PDF
├── preprocess.py         # resize + Tesseract OCR (grounding)
├── watcher.py            # perceptual-hash change detection
├── understanding.py      # OpenAI vision: explain / answer / summarize
├── localize.py           # Sarvam translate
├── speech_out.py         # Sarvam TTS playback
├── session.py            # SQLite session memory
├── orchestrator.py       # main loop + routing
├── ui.py                 # floating mic icon (PySide6)
├── exemplars/            # business-insight style examples (grounding)
└── data/                 # local captures + sessions.db (privacy-guarded)
```

---

## 8. Troubleshooting

- **`TesseractNotFoundError` / empty OCR** → install Tesseract and set
  `TESSERACT_CMD` in `.env`.
- **No audio output** → check default playback device; `speech_out.py` prints the
  text if playback fails.
- **Sarvam/OpenAI 401/403** → verify keys in `.env`; Sarvam uses the
  `api-subscription-key` header.
- **Mic icon not visible** → it starts bottom-right; it may be behind a
  full-screen window. Drag it where you like.
- **Wrong TTS voice/model** → `bulbul:v2` uses speakers like `anushka`;
  `bulbul:v3` uses `shubh` etc. Match `SARVAM_TTS_MODEL` and `SARVAM_TTS_SPEAKER`.

---

## 9. Roadmap (post-prototype)

Verbosity profiles, pronunciation dictionary, number/locale formatting, latency
tuning, table navigation, embeddings-based RAG over an insight library, Braille
output, and an Electron/Tauri shell.
