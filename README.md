# Book Narrator

A personal read-aloud app for books. The **PC** does all the heavy work once per book: text extraction, OCR, figure descriptions and voice synthesis. The **Android phone** downloads the finished book and plays it with the current sentence highlighted, so you never lose your place.

> Status: architecture draft, v0.2. Review it, mark corrections, then start Phase 1.

![System architecture](docs/system-architecture.png)

---

## 1. Goals and constraints

| | |
|---|---|
| **Goal** | Listen to any book (EPUB, digital PDF, scanned PDF, page photos) in a natural voice, with figures and diagrams explained aloud |
| **PC** | Windows, 16 GB RAM, **no dedicated GPU**, so everything must run on CPU |
| **Phone** | Android, 4 GB RAM, so no heavy models; it is mainly a player |
| **Voice** | No Android built-in TTS. Use Kokoro (default) and Chatterbox (premium/cloning) |
| **Sync** | Home Wi-Fi first, Google Drive as a second option |
| **UI** | Flutter, one codebase for Windows desktop and Android, with built-in Flutter animations (no Rive) |
| **Users** | Just me, personal use only |

**Core principle: process once, play anywhere.** Processing a book is slow on CPU, but it only happens once, in the background or overnight. Playback is then instant on any device.

---

## 2. Components at a glance

| # | Component | Runs on | Tech | Responsibility |
|---|---|---|---|---|
| A | Flutter Desktop App | PC | Flutter (Windows) | Library, import, processing queue + progress, voice picker, player, sync settings |
| B | Processing Engine | PC | Python 3.11, FastAPI | Runs the 6-stage pipeline, owns the models |
| C | Job Queue + Model Manager | PC | Python, SQLite | Orders work, resumes after crashes, keeps only one heavy model in RAM |
| D | Library DB + Book Store | PC | SQLite + folders | Books, jobs, voices, devices, progress; originals, cache, packages |
| E | LAN Sync Server | PC | FastAPI + zeroconf | Serves packages to the phone over home Wi-Fi |
| F | Drive Uploader *(later)* | PC | Google Drive API | Mirrors packages + progress to Google Drive |
| G | Flutter Mobile App | Phone | Flutter (Android) | Library, reader with highlight, background audio player |
| H | Sync Client | Phone | Dart (`nsd`, `dio`) | Discovers the PC, pairs, downloads, pushes progress |
| I | Local Storage | Phone | `drift` (SQLite) + app files | Library, progress, unzipped packages |
| J | Offline Lite Engine *(later)* | Phone | sherpa-onnx, Paddle Lite | Basic reading when away from the PC |

---

## 3. What communicates with what

```
Flutter Desktop App  ⇄  Processing Engine        HTTP REST + WebSocket, 127.0.0.1:8765 (localhost only)
Processing Engine    →  Job Queue / Model Mgr    in-process Python calls
Processing Engine    ⇄  Library DB + Book Store  SQLite + filesystem
LAN Sync Server      ⇄  Library DB + Book Store  reads packages, writes progress / incoming raw books
Phone Sync Client    ⇄  LAN Sync Server          HTTP over home Wi-Fi, 0.0.0.0:8766, mDNS "_booknarrator._tcp"
Drive Uploader       →  Google Drive             HTTPS, OAuth (later phase)
Phone Sync Client    ⇄  Google Drive             HTTPS, OAuth (later phase)
Phone Player         ⇄  Local Storage            reads package files + timings, writes progress
```

Rules:

- The **desktop app never touches models or files directly**. It only talks to the engine's API, so the UI stays responsive and the engine can run without the UI open.
- The **phone never talks to the engine's internal API**. It only talks to the LAN Sync Server, which exposes a small, separate, token-protected API.
- **Everything is local.** Nothing is exposed to the internet. Google Drive is the only cloud piece, and it is optional.

---

## 4. Processing pipeline (PC engine)

![Processing pipeline](docs/processing-pipeline.png)

Every stage writes its output to `work/<book_id>/`. If the PC shuts down mid-book, the job resumes from the last finished stage.

### Stage 1: Ingest & Route
- **Tools:** PyMuPDF, ebooklib
- Detect the format. `book_id` = SHA-256 of the file, so the same book is never processed twice.
- **EPUB:** always text, never OCR.
- **PDF, per page:** does it have a real text layer? Check the character count and the ratio of "garbage" characters. A good layer goes to **Extract**; an empty or garbage layer goes to **OCR**.
- **Images:** go straight to OCR.
- **Watch folder:** any book dropped into the watch folder (e.g. `Documents/Book Narrator Inbox/`) is **queued and processed automatically**, with no click needed. The engine waits until the file has stopped changing (copy finished) before starting, then moves the original into `originals/`.
- **Output:** `pages.json` (the route for each page)

### Stage 2: Extract / OCR
- **2a Extract (digital pages):** PyMuPDF gives text, font size (used to detect headings) and the bounding box of each line.
- **2b OCR (scanned pages):** **PaddleOCR PP-StructureV3** finds the layout (headings, paragraphs, tables, figures) and reading order. **PP-OCRv5** reads the text.
- Pages with low OCR confidence can be retried with **PaddleOCR-VL** (optional, slow on CPU).
- Figure regions are cropped to PNG. For EPUB, embedded images and their `alt` text and captions are taken directly.
- **Output:** `blocks.json`, `figures/*.png`

### Stage 3: Clean & Segment
- Remove running headers, footers and page numbers. These are text that repeats at the same position across pages.
- Re-join words split by hyphens and merge lines into paragraphs.
- Split chapters → blocks → **sentences**, and give each one a stable ID (`s1`, `s2`, …). Sentence IDs are what tie the text, audio and highlight together.
- **TTS normalisation:** expand things a voice reads badly ("1984" as a year vs. a number, "Dr.", "IV", "%", "e.g.", URLs).
- **Footnotes are read aloud by default.** Each one is read once, right after the sentence that references it, with a short cue ("Footnote:"). A setting can switch this to skip.
- **Tables are read row by row.** The header row gives the column names, and each row is read as "Row 1. Protocol: TCP. Layer: Transport. Reliable: Yes." Every row is its own sentence ID, so the highlight moves row by row. Tables come from PP-StructureV3 (scanned pages), from PyMuPDF `find_tables()` (digital PDFs), or from HTML `<table>` (EPUB).
- **Output:** `content/ch_NNN.json`

### Stage 4: Describe Figures
- **Model:** Qwen3-VL 2B or 4B (quantised GGUF) through **Ollama** (or llama.cpp)
- Skip tiny or decorative images (size threshold, solid-colour check).
- **Prompt** = the image + its caption + the paragraph that references it ("as shown in Figure 3.2…"). This is what makes the description *about the book's point*, not just "a diagram with boxes".
- Ask for a short **spoken** description of 2–4 sentences, with no markdown and no "this image shows" filler.
- Results are cached by image hash.
- **Output:** `figures.json` (`caption`, `description`, `model`, `status: done | pending`)

### Stage 5: Synthesize Voice
- **Kokoro-82M (ONNX)** is the default. It's fast on CPU and has British voices (`bm_george`, `bm_lewis`, `bm_fable`, `bm_daniel`, `bf_emma`, `bf_isabella`, `bf_alice`, `bf_lily`) as well as American ones. The default voice is chosen in the app's **voice preview screen**, where every voice reads the same sample paragraph.
- **Chatterbox** is optional for expressive reading and **voice cloning** from a short clip (~10 s). It has one built-in voice and an "exaggeration" (emotion) control; every other voice comes from a reference clip, and a Kokoro sample can be used as the clip. Audio quality was confirmed clean in the official demo. It is slower, so it is meant for overnight jobs.
- The voice is chosen **per book**.
- Synthesis runs **sentence by sentence**, and the timings come from the running sum of clip lengths. This gives exact `start_ms` / `end_ms` per sentence, so the highlight is perfectly in sync.
- Figure descriptions are voiced too, introduced with a short cue ("Figure 3.2.").
- Each chapter is encoded to **Opus (~48 kbps)**, small enough to sync quickly.
- **Output:** `audio/ch_NNN.opus`, `audio/ch_NNN.timings.json`

### Stage 6: Package
- Write `manifest.json`, then zip everything into `packages/<book_id>.narr`.
- Mark the book ready in the Library DB.
- Send a WebSocket event to the desktop app. Phones see the book on their next sync.

### Re-running a single stage
Changing the voice re-runs only Stage 5 and Stage 6. Upgrading the figure model re-runs Stage 4 → 6. OCR is never redone unless you ask.

---

## 5. Memory plan (16 GB PC, CPU only)

The **Model Manager** loads one heavy model, runs the stage for the whole book, and unloads it before the next stage.

| Stage | Model | Approx. RAM |
|---|---|---|
| OCR | PaddleOCR PP-OCRv5 + PP-StructureV3 | ~1–2 GB |
| Figures | Qwen3-VL 2B / 4B (Q4) | ~3–5 GB |
| Voice | Kokoro-82M | ~0.5 GB |
| Voice (opt.) | Chatterbox | ~3–4 GB |

Peak usage is about 4–6 GB, leaving plenty of room for Windows and the apps. These figures are estimates to verify in Phase 1.

Each model sits behind an interface so it can be swapped without touching the rest of the code:

```python
class OcrEngine(Protocol):
    def recognise(self, page_image) -> list[Block]: ...

class FigureDescriber(Protocol):
    def describe(self, image, caption: str, context: str) -> str: ...

class TtsEngine(Protocol):
    def synth(self, text: str, voice: str) -> AudioClip: ...
```

---

## 6. Book package format: `<book_id>.narr`

A plain zip file. It is the **only thing that crosses from PC to phone**.

```
<book_id>.narr
├── manifest.json          title, author, voice, chapters, engine + model versions
├── cover.jpg
├── content/
│   ├── ch_001.json        blocks + sentences (+ page and bbox)
│   └── ch_002.json …
├── figures/
│   ├── fig_0001.png
│   └── figures.json       caption, description, status: done | pending
└── audio/
    ├── ch_001.opus
    ├── ch_001.timings.json
    └── …
```

### manifest.json
```json
{
  "format_version": 1,
  "book_id": "9f3a…",
  "title": "Computer Networks",
  "author": "A. Tanenbaum",
  "source": { "type": "pdf", "pages": 812, "ocr_pages": 37 },
  "voice": { "engine": "kokoro", "id": "bm_george", "speed": 1.0 },
  "chapters": [ { "n": 1, "title": "Introduction", "duration_ms": 1843200 } ],
  "models": { "ocr": "PP-OCRv5", "figures": "qwen3-vl-4b-q4", "tts": "kokoro-82m" },
  "created_at": "2026-10-23T20:02:11Z",
  "package_version": 3
}
```

### content/ch_001.json
```json
{ "chapter": 1, "title": "Introduction",
  "blocks": [
    { "type": "heading",   "id": "b1", "text": "Introduction", "page": 3 },
    { "type": "paragraph", "id": "b2", "page": 3,
      "sentences": [ { "id": "s1", "text": "Networks are…", "bbox": [72, 140, 520, 168] } ] },
    { "type": "figure",    "id": "b3", "figure_id": "fig_0001" } ] }
```

### audio/ch_001.timings.json
```json
[ { "sid": "b1",       "start_ms": 0,    "end_ms": 1240 },
  { "sid": "s1",       "start_ms": 1600, "end_ms": 5210 },
  { "sid": "fig_0001", "start_ms": 5600, "end_ms": 14900 } ]
```

### Progress (synced separately, never inside the package)
```json
{ "book_id": "9f3a…", "chapter": 4, "sid": "s212", "position_ms": 812300,
  "updated_at": "2026-10-23T21:14:05Z", "device": "phone" }
```

Conflict rule: **newest `updated_at` wins.** Progress is stored by **sentence ID**, not just milliseconds, so your place survives re-processing with a different voice (where every timestamp changes).

---

## 7. Sync

### 7.1 Home Wi-Fi (v1)

1. **Discovery:** the PC advertises `_booknarrator._tcp` over mDNS. The phone finds it automatically (manual IP entry is the fallback).
2. **Pairing (once):** the desktop app shows a 6-digit code. The phone sends it and receives a long-lived device token. All later calls send `Authorization: Bearer <token>`.
3. **Sync:** the phone lists books, downloads new or changed packages (`package_version` higher than local), and exchanges progress.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/v1/info` | Server name, version (no auth) |
| POST | `/api/v1/pair` | `{code, device_name}` → `{token}` |
| GET | `/api/v1/books` | List: id, title, `package_version`, size, status |
| GET | `/api/v1/books/{id}/package` | Download `.narr`; supports HTTP `Range` (resume) |
| GET / PUT | `/api/v1/books/{id}/progress` | Read / update reading position |
| POST | `/api/v1/books` | Upload a raw book from the phone ("Send to PC") |
| GET | `/api/v1/books/{id}/status` | Processing status of an uploaded book |

The server listens on the home network only. Requests from outside private IP ranges are rejected.

### 7.2 Google Drive (later phase)
- One-time Google sign-in on each device, using the Drive API with a `BookNarrator/` folder.
- The PC uploads `.narr` files plus `progress/<book_id>.json`. The phone downloads them and writes progress back.
- Settings: **Wi-Fi only · Drive only · Both**. The same package and progress formats are used, so it is just another transport.

---

## 8. Phone app

- **Library:** covers, progress rings, per-book voice and speed. Simple built-in Flutter animations (Hero cover transitions, animated highlight, play/pause morph).
- **Reader:** shows the text with the **current sentence highlighted** (found by binary search on `timings.json` using the player position) and auto-scrolls. Figure cards show the image and its description. Tap any sentence to jump to it.
- **Player:** `just_audio` + `audio_service` for background playback, lock-screen and notification controls, headset buttons, speed (0.75×–2×), sleep timer, and skip sentence or paragraph.
- **Storage:** packages are unzipped into app storage, with library and progress in `drift` (SQLite). A finished book can be deleted to free space and re-downloaded later.

### Offline Lite Engine (later phase, away from the PC)
- EPUB / digital PDF: text is extracted on the phone (Dart EPUB parser, `pdfrx` for PDF text).
- Scanned pages: PP-OCRv5 mobile (Paddle Lite via a platform channel).
- Voice: **Kokoro through sherpa-onnx**, generated live, a little at a time. No Android TTS.
- Figures: caption or alt text only, marked `pending`. The book is queued so the PC adds full descriptions on the next sync. Optional: Moondream 0.5B quick captions.

---

## 9. Tech stack

| Area | Choice |
|---|---|
| UI (desktop + phone) | Flutter 3.x, Riverpod (state), go_router, flutter_animate (built-in animations; Rive only if ever needed) |
| Audio (phone) | just_audio, audio_service |
| Phone storage | drift (SQLite), path_provider, archive (unzip) |
| Phone sync | nsd (mDNS), dio (HTTP, resumable downloads) |
| Engine | Python 3.11, FastAPI + uvicorn, Pydantic models |
| PDF / EPUB | PyMuPDF, ebooklib, BeautifulSoup |
| OCR | PaddleOCR 3.x (PP-OCRv5, PP-StructureV3), optional PaddleOCR-VL |
| Figures | Qwen3-VL 2B/4B via Ollama |
| TTS | kokoro-onnx (default), Chatterbox (optional) |
| Audio encode | ffmpeg (Opus) |
| PC storage | SQLite (SQLModel), plain folders |
| Discovery | python-zeroconf |
| Packaging the engine | PyInstaller, started by the desktop app as a background process |

---

## 10. Repository layout

```
book-narrator/
├── README.md
├── docs/
│   ├── system-architecture.png / .svg
│   └── processing-pipeline.png / .svg
├── engine/                      # Python, PC only
│   ├── pyproject.toml
│   └── book_narrator_engine/
│       ├── api/                 # FastAPI: local API (8765) + LAN sync API (8766)
│       ├── pipeline/            # ingest.py, extract.py, ocr.py, clean.py, figures.py, tts.py, package.py
│       ├── engines/             # interfaces + implementations (paddle, qwen_vl, kokoro, pocket, nano)
│       ├── jobs/                # queue, model manager
│       ├── store/               # SQLite models, file layout
│       └── sync/                # zeroconf, pairing, drive (later)
├── app/                         # Flutter, one project, targets windows + android
│   └── lib/
│       ├── core/                # package models (manifest, chapter, timings), shared by both
│       ├── features/library/
│       ├── features/reader/
│       ├── features/player/
│       ├── features/sync/
│       ├── features/processing/ # desktop only
│       └── platform/            # desktop vs mobile wiring
└── shared/
    └── schemas/                 # JSON Schemas for manifest, chapter, timings, progress
```

The JSON Schemas in `shared/schemas/` are the **contract** between Python and Dart. Generate Pydantic and Dart model classes from them so the two sides can't drift apart.

---

## 11. Build plan

| Phase | Deliverable | Done when |
|---|---|---|
| **1** | Engine CLI: EPUB / digital PDF → Kokoro audio + timings | `book-narrator process book.epub` produces chapter audio you enjoy listening to |
| **2** | PaddleOCR + Clean & Segment | A scanned PDF reads correctly with no page numbers or headers read aloud |
| **3** | `.narr` package + Flutter phone player | Copy a package to the phone by USB; it plays with live highlight in the background |
| **4** | LAN sync + pairing + Flutter desktop app | Add a book on the PC; it appears on the phone over Wi-Fi with progress synced |
| **5** | Figure descriptions (Qwen3-VL) | Diagrams in a textbook are explained using their surrounding context |
| **6** | Chatterbox voices + voice cloning | Choose Kokoro or Chatterbox per book; clone a voice from a clip |
| **7** | Offline Lite Engine on phone | Open an EPUB with no PC and listen with a Kokoro voice |
| **8** | Google Drive sync | Books and progress sync away from home |

---

## 12. Open questions to confirm

- [x] App name: **Book Narrator**
- [x] Footnotes: **read aloud by default**, right after the referencing sentence
- [x] Tables: **read row by row**, using header names ("Row 1. Column: value…")
- [ ] Default Kokoro voice: pick from British samples / the in-app voice preview
- [x] Watch folder: **yes**, books dropped in are processed automatically
- [ ] Qwen3-VL 2B vs 4B on the i7-1265U: benchmark in Phase 5 (start with 2B)

## 13. Target hardware notes: Intel Core i7-1265U (laptop)

- 10 cores (2 performance + 8 efficiency), 12 threads, 15 W low-power chip, Intel Iris Xe integrated graphics.
- **Kokoro:** comfortably faster than real time. In a test on a weak 2-core cloud machine it already ran at about 2× real time, so this CPU should be clearly quicker. A 10-hour book takes a few hours at most.
- **Qwen3-VL:** start with **2B**, which should take well under a minute per figure. **4B** is about 2× slower, which is still fine for overnight jobs. Only real figures are described (not decorative ones), so a typical book has tens of figures, not thousands.
- **Chatterbox:** likely **slower than real time** on this CPU, so a long book could take a day or more. Use it for special books, run overnight.
- **PaddleOCR:** about 1–3 seconds per scanned page. It's only needed for scanned pages.
- **Tips:** keep the laptop plugged in, use the Windows "Best performance" power mode, and run big jobs overnight (the job queue resumes if the laptop sleeps).
- **Optional speed-up later:** the Iris Xe iGPU can accelerate some models through OpenVINO or llama.cpp's Vulkan/SYCL backends. This is not needed for v1.
