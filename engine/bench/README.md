# TTS benchmark — Phase 6

> **Settled: Kyutai Pocket TTS won.** RTF 0.49 here against Chatterbox Nano's
> 2.97, on 1.5 GB instead of 4.2, and it won the blind listening test too.
>
> But 0.49 is a *median over these five sentences* and does **not** predict a
> book. Driven through the real `PocketEngine` on sustained narrative prose it
> is ~1.1, because RTF scales with sentence length. Use CONTEXT §30, not the
> table below, for any number that leaves this directory. Kept as the record
> of how the choice was made.

Chatterbox full / Turbo / Nano against Kyutai Pocket TTS, on this machine
(i7-1265U, 12 logical cores, no GPU, 16 GB shared with Ollama).

## Why

The first Chatterbox measurement was **13.0× slower than realtime**: a
12-minute chapter in ~2.6 hours, a 23-chapter book in ~60 hours. That is not
an overnight job, and 60 hours pinned at 100% on a 15 W laptop part is a
thermal question as much as a scheduling one. Kokoro stays the default
either way; what is being chosen here is the *expressive* engine, the one
used when a book wants a particular voice.

## What is measured

| | |
|---|---|
| **RTF** | compute seconds ÷ audio seconds, per sentence. Below 1.0 is faster than realtime. Reported as a median, so one slow sentence does not set the figure. |
| **load** | model load, timed on its own. Weights are pre-downloaded so this is load, not download. |
| **voice prep** | conditioning on the reference clip, timed on its own — see below. |
| **peak RSS** | whole worker process tree, sampled from outside by `psutil`, so a model cannot under-report itself. |
| **CPU** | median and peak percent across the same tree. |
| **quality** | *not* measured here. The script cannot judge a voice. |

## Three things that make the comparison fair

**Conditioning is hoisted out of the loop.** Both `ChatterboxTTS.generate`
and `ChatterboxTurboTTS.generate` re-run `prepare_conditionals` on *every*
call when handed an `audio_prompt_path`. Paying that per sentence would be
measuring the wrong thing, and would be the wrong way to record a book. The
worker calls `prepare_conditionals` once and then generates with no clip.
Pocket TTS splits this the same way by design (`get_state_for_audio_prompt`
once, then `generate_audio`), so the two line up.

*The original 13.0× figure did not do this*, so part of that number was
per-sentence re-conditioning rather than synthesis.

**Each variant keeps its own intended defaults.** Turbo and Nano default to
`exaggeration=0.0, cfg_weight=0.0` — they do not use classifier-free
guidance, which is most of why they are quicker. Forcing the full model's
`0.5/0.5` onto them would benchmark a configuration nobody ships.

**One reference clip for all of them**, produced by Kokoro
(`make_reference.py`). None of the three models under test made it, so none
starts with an advantage.

## The passage

Five sentences in `passage.py`, each probing something different: plain
narration, a question, emotional emphasis, two speakers in one line, and a
long clause-heavy sentence. Flat prose would tell us nothing — Kokoro
already handles that. Per-sentence timings are kept so a model that is fast
on narration and collapses on the long sentence is visible rather than
averaged away.

The text is original, not quoted from a book, so recordings can be shared
without a licensing question.

## Running it

```bash
cd engine
uv run python bench/make_reference.py                    # once
uv run python bench/tts_bench.py --clip bench/results/reference.wav
uv run python bench/tts_bench.py --only pocket --clip ... # stages merge
```

Results land in `bench/results/`: `results.json`, per-model worker logs, and
`audio/` with recordings named by an opaque letter. `KEY.txt` says which
letter is which model — **listen before opening it.** Letters are stable per
model, so staged runs do not overwrite each other and `results.json` merges.

## Known limits

- **A synthetic reference is the easy case.** Cloning a clean Kokoro clip is
  easier than cloning a room-recorded human voice. These numbers say which
  model clones *this* clip best. Re-run with `--clip` on a real recording to
  answer the harder question.
- **Package temperature is best-effort.** Most consumer Windows machines
  refuse `MSAcpi_ThermalZoneTemperature`; when it is unavailable the
  sustained CPU percent and total wall time are the proxy.
- **Nothing else may be running.** A concurrent Ollama inference starves the
  CPU and moves every number here. CONTEXT §22 records a test that failed
  exactly once, for exactly this reason.
- **Chatterbox is retired.** Resemble retired it in August 2026; the MIT
  weights and code stay public as an archive, with no further updates. That
  is not a reason to reject it, but it is a reason not to build the only
  expressive path on it without knowing the alternative works.
