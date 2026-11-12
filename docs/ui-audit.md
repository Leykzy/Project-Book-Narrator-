# UI designs vs what exists

Every screen in `docs/ui-designs.pdf` against the data and code we actually have.
Written before building pass 2 so we install what is genuinely needed and no more.

Three kinds of gap, which get fixed in three different places:

- **UI** — Flutter widgets only. The data is already in the `.narr`.
- **PKG** — needs a Flutter package.
- **ENGINE** — needs Python, a schema change, or a stage we have not run.

And one axis that matters just as much: **which phase the screen belongs to.**
Phase 3 is "copy a package by USB, it plays with live highlight in the
background". Sync screens belong to Phase 4 and have no server to talk to yet.

---

## What a `.narr` carries today

```
manifest.json   book_id, title, author, cover, source, voice, options,
                chapters[n, id, title, kind, duration_ms, sentence_count],
                figure_count, models, segmenter_version, package_version
content/ch_NNN.json   blocks: heading | paragraph | table | figure | footnote
                      sentences with stable ids, optional bbox and page
audio/ch_NNN.opus     chapter audio
audio/ch_NNN.timings.json   sid, kind, start_ms, end_ms, in playback order
```

Not in the package, by design: **progress** (syncs separately) and **cover art**
(drawn from `cover.palette_seed`, matching the typographic covers in the designs).

---

## Phase 3 — the player. Build these now.

| # | Screen | Needs | Status |
|---|---|---|---|
| 1, 19 | Library, light + dark | UI | data present. Covers are drawn from `palette_seed`. |
| 2, 20 | Book detail | UI | title, author, chapter count, voice label, footnote setting all in manifest |
| 3, 21 | Player | UI | cover, chapter, sentence, scrubber, controls |
| 4, 7 | Reader + highlight | UI | **working in the test build.** `has_page_numbers` already tells it to hide page chrome for EPUB |
| 6 | Chapters list | UI | titles, durations, `kind`; "Done/Playing" derives from current chapter |
| 14 | Speed + sleep timer | UI | pure local state |
| 16 | Downloads & storage | UI | sizes computed from unpacked files |
| 18, 22 | Settings | **PKG** | needs somewhere to persist preferences |
| — | Background playback, lock screen, headset | **PKG** | `audio_service`. README Phase 3 says "in the background", so this is in scope |
| 13 | Voice picker | UI, partly | can list voices from the manifest; **preview** needs on-device TTS, which is Phase 7 |
| 5, 17 | Figure card and detail | **ENGINE** | schema supports figures; Stage 4 is Phase 5, so nothing to show yet |

## Phase 4 — sync. Do not build yet.

| # | Screen | Why it waits |
|---|---|---|
| 8, 9 | Onboarding, pairing | no LAN server to pair with |
| 10 | Empty library | its "Add a book" belongs to the sync flow |
| 11 | Add a book / Send to PC | uploads to the PC |
| 12 | Sync | live processing status from the PC |

Building these now means mocking a server, then rewriting against the real one.

## Later phases

| # | Screen | Phase |
|---|---|---|
| 15 | Search inside books | after the player — see the correction below |
| 13 | Voice **preview** | 7, needs Kokoro on the phone |
| 5, 17 | Figure descriptions | 5 |

---

## Correction to an earlier note

CONTEXT.md §9 listed **full-text search** as something the engine does not
provide. That was wrong. The text is already in `content/ch_NNN.json`, with
stable sentence ids — everything the search screen needs, including "Play from
here", is in the package. It is a **device-side index** built at unpack time, so
PKG not ENGINE.

Similarly, chapter "Done / Playing / Waiting" (screen 6) needs no new field: it
derives from the current chapter in the progress record.

What genuinely does need engine work is narrower than it looked:

- **figure descriptions** — Stage 4, Phase 5
- **live processing status on the phone** (screen 12) — the sync API has to report
  stage and percent; Phase 4
- **per-figure regenerate** (screens 17, 24) — Phase 5

---

## Packages to add for Phase 3

| Package | For | Why now |
|---|---|---|
| `audio_service` | background playback, lock screen, headset, notification | README Phase 3 explicitly says background |
| `drift` + `sqlite3_flutter_libs` | library, progress, later the FTS5 search index | progress must survive app restarts; the designs show progress everywhere |
| `shared_preferences` | theme, font, size, default voice and speed | screen 18 |

Already installed: `just_audio`, `archive`, `path_provider`.

Deliberately **not** yet: `nsd` and `dio` (Phase 4 sync), `flutter_local_notifications`
(Phase 4, fires when a book finishes on the PC).

---

## Two asset questions

- **Torus** is the UI font throughout the designs and is commercial. Bundling it
  needs a licence. Free alternatives with a similar rounded-geometric feel:
  Nunito, Quicksand.
- The icon set in `assets/book-narrator-icon/` is complete (adaptive, monochrome,
  play-store) and just needs wiring into the Android manifest.
