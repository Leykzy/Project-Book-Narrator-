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

## Phase 3 — the player. COMPLETE. See CONTEXT.md §13.

| # | Screen | Needs | Status |
|---|---|---|---|
| 1, 19 | Library, light + dark | UI | **built.** Covers drawn from `palette_seed` |
| 2, 20 | Book detail | UI | **built** from the manifest |
| 3, 21 | Player | UI | **built** |
| 4, 7 | Reader + highlight | UI | **built.** `has_page_numbers` hides page chrome for EPUB |
| 6 | Chapters list | UI | **built** |
| 14 | Speed + sleep timer | UI | **built** |
| 16 | Downloads & storage | UI | **built.** Sizes measured off disk |
| 1, 19 | Mini player (the bar above the nav) | UI | **built.** Missing from this table until the first review caught it — see CONTEXT.md §14 |
| 18, 22 | Settings | **PKG** | **built.** `shared_preferences`, held above MaterialApp so theme/size/skip act on the app |
| — | Background playback, lock screen, headset | **PKG** | **built and measured.** `audio_service` foreground service; see CONTEXT.md §13 |
| — | Skip sentence / paragraph | UI | **built and unit-tested.** `UnitSteps` in narr.dart; see CONTEXT.md §16 |
| — | Import a `.narr` copied onto the phone | **PKG** | **built.** `file_picker`; the `+` in the Library header. This is the Phase 3 acceptance criterion — see CONTEXT.md §15 |
| 13 | Voice picker | — | **moved to Phase 4.** Corrected: a package carries the one voice it was recorded with and the audio is baked, so a phone-side picker cannot change anything. The choice belongs on the PC before synthesis. Preview still needs on-device TTS (Phase 7) |
| 5, 17 | Figure card and detail | **ENGINE** | **built in Phase 5.** The card is inline in the Reader and shows the description Stage 5 speaks; the detail screen adds pinch-to-zoom and the model credit. See CONTEXT.md §28 |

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
| — | (figure descriptions arrived in Phase 5) | — |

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

- **figure descriptions** — Stage 4, **done in Phase 5**
- **live processing status on the phone** (screen 12) — the sync API has to report
  stage and percent; Phase 4
- **per-figure regenerate** (screens 17, 24) — still open. The phone cannot do it at all: the description is recorded into the audio at Stage 5, so a redo means describing again on the PC, re-recording that passage and re-packaging. Design 17's button says so rather than pretending

---

## Packages to add for Phase 3

| Package | For | Why now |
|---|---|---|
| `audio_service` | background playback, lock screen, headset, notification | README Phase 3 explicitly says background |
| `drift` + `sqlite3_flutter_libs` | library, progress, later the FTS5 search index | progress must survive app restarts; the designs show progress everywhere |
| `shared_preferences` | theme, font, size, default voice and speed | screen 18 |
| `file_picker` | importing a `.narr` from device storage | the only way a book gets onto the phone until sync exists |

Already installed: `just_audio`, `archive`, `path_provider`.

Deliberately **not** yet: `nsd` and `dio` (Phase 4 sync), `flutter_local_notifications`
(Phase 4, fires when a book finishes on the PC).

---

## Two asset questions

- **Torus** — SETTLED on Nunito. The demo Torus files map 28 codepoints,
  including `%`, `-`, `4` and the apostrophe, to a shared "DEMO" watermark
  outline; because they are mapped, `fontFamilyFallback` cannot rescue them.
- The icon set in `assets/book-narrator-icon/` is wired in: adaptive launcher
  icon, `roundIcon`, and the monochrome layer as the notification icon.
