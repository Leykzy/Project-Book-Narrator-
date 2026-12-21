"""The real pipeline behind the queue.

Implements the [Pipeline] protocol by calling the same stage functions the CLI
calls, so there is one pipeline rather than two that drift.

Two things worth knowing:

* **Heavy imports are inside the methods.** Importing `synthesize` pulls in
  kokoro-onnx and numpy, which costs seconds and a few hundred megabytes. The
  API has to start instantly and should only pay that when a book actually
  reaches stage 5.
* **Stages 2 and 3 both need the extracted chapters**, and extraction is
  cheap relative to synthesis, so it is simply redone rather than carried
  between stages in memory. That keeps each stage independently re-runnable,
  which is what makes a crashed job safe to requeue from the top.
"""

from __future__ import annotations

import json
import logging
import statistics
from pathlib import Path

from .runner import Report, StageResult
from .store import Job

log = logging.getLogger(__name__)


class _RecordedLedger:
    """Which chapters are already recorded, and in WHICH VOICE.

    Resuming a part-finished book is the point of stage 5 being re-runnable,
    and the first version decided it with `(out / f"{c.id}.opus").exists()`.
    A real end-to-end run found both ways that is wrong:

    * **A zero-byte file counts as done.** Three `ch_00*.opus` of 0 bytes,
      left by a run that died mid-encode, were about to be packaged and
      shipped as finished chapters.
    * **A chapter recorded in ANOTHER VOICE counts as done.** Re-queuing the
      same book with a different voice skipped every chapter the old voice
      had finished, so the audiobook would have been read by two different
      narrators with no warning. That is the bug that matters: it is silent,
      and you only find it by listening.

    So the ledger records the voice beside each chapter and a chapter is
    reused only when the voice matches, the Opus is non-empty, and its
    timings exist - a chapter without timings cannot be highlighted, which
    is the whole point of the package.

    A chapter recorded before this file existed has no entry, so it is
    re-recorded. That is the safe direction: the alternative is trusting
    audio whose voice nobody knows.
    """

    NAME = "recorded.json"

    #: Bumped whenever the way a chapter is LEVELLED changes, because a
    #: chapter mastered under an old rule is stale in exactly the way a
    #: chapter in another voice is: the book would mix two levels. 1 was the
    #: peak-capped gain of §31; 2 is gain-to-target plus limiter (§33).
    MASTERING = 2

    def __init__(self, audio_dir: Path) -> None:
        self._dir = Path(audio_dir)
        self._path = self._dir / self.NAME
        self._entries: dict[str, dict] = {}
        if self._path.is_file():
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                entries = raw.get("chapters")
                if isinstance(entries, dict):
                    self._entries = {
                        k: v for k, v in entries.items() if isinstance(v, dict)
                    }
            except (ValueError, OSError):
                self._entries = {}  # damaged: re-record rather than guess

    def is_usable(self, chapter_id: str, voice: str) -> bool:
        entry = self._entries.get(chapter_id)
        if not entry or entry.get("voice") != voice:
            return False
        if entry.get("mastering") != self.MASTERING:
            return False
        audio = self._dir / f"{chapter_id}.opus"
        timings = self._dir / f"{chapter_id}.timings.json"
        try:
            if audio.stat().st_size <= 0 or not timings.is_file():
                return False
        except OSError:
            return False
        return True

    def record(self, chapter_id: str, voice: str, audio_path: Path) -> None:
        try:
            size = audio_path.stat().st_size
        except OSError:
            size = 0
        self._entries[chapter_id] = {
            "voice": voice,
            "bytes": size,
            "mastering": self.MASTERING,
        }
        # Written after every chapter, not once at the end, so a run that is
        # killed between chapters still resumes correctly.
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            self._path.write_text(
                json.dumps({"chapters": self._entries}, indent=1),
                encoding="utf-8",
            )
        except OSError:
            pass  # the book still records; the next run just redoes more


def _voice_detail(
    chapters: int,
    gains: list[float],
    peak_limited: list[str],
    limits: list[float] | None = None,
    finals: list[float] | None = None,
    unsaid: int = 0,
) -> str:
    """What Stage 5 says it did, loudness included.

    A peak-limited chapter is one whose peaks were too high, relative to its
    loudness, to reach the target without clipping - so it was levelled to
    the peak ceiling instead and came out quieter than the rest. One or two
    is normal. Most of the book is a sign the voice clip wants re-levelling,
    which is why the count is named here instead of only in the log.
    """
    from ..loudness import TARGET_LUFS

    detail = f"{chapters} chapters recorded"
    if unsaid:
        # First, because it is the only part of this line that means the
        # audiobook is missing something.
        detail += f" · {unsaid} sentence(s) could not be spoken"
    if not gains:
        return detail
    detail += f" · levelled to {TARGET_LUFS:.0f} LUFS"
    detail += f" (median {statistics.median(gains):+.1f} dB)"
    if peak_limited:
        detail += f" · {len(peak_limited)} of {len(gains)} peak limited"
        if limits:
            detail += f" (limiter up to {max(limits):.1f} dB)"
    if finals and len(finals) > 1:
        # The number that says whether the book plays evenly: how far apart
        # the finished chapters actually measure. Under ~1 LU is inaudible.
        detail += f" · spread {max(finals) - min(finals):.1f} LU"
    return detail


class EnginePipeline:
    def __init__(
        self, work: Path, packages: Path, voices: Path | None = None
    ) -> None:
        self.work = work
        self.packages = packages
        #: Cloned Chatterbox voices — README §2 lists voices beside books
        #: and jobs. Kokoro's are inside its weights file and need no store.
        self.voices = Path(voices) if voices else Path("voices")

    # ---- shared ----------------------------------------------------------

    def _plan(self, source: Path, fmt: str):
        """The chapter-detection ladder, as cli._plan_for walks it."""
        import pymupdf
        from ebooklib import epub

        from ..pipeline import chapters as chapter_detect

        if fmt == "epub":
            return chapter_detect.detect_epub(epub.read_epub(str(source)))
        with pymupdf.open(str(source)) as doc:
            plan = chapter_detect.detect_pdf_toc(doc)
            if plan.method == "fallback":
                plan = chapter_detect.fallback(doc.page_count)
            return plan

    def _raw(self, source: Path, fmt: str, plan):
        from ..pipeline import extract as extract_epub_mod
        from ..pipeline import extract_pdf as extract_pdf_mod

        if fmt == "epub":
            return extract_epub_mod.extract_epub(source, plan)
        return extract_pdf_mod.extract_pdf(source, plan, detect_tables=True)

    # ---- 1 ---------------------------------------------------------------

    def ingest(self, job: Job, report: Report) -> StageResult:
        from ..pipeline import ingest as ingest_mod

        source = Path(job.source_path)
        fmt = ingest_mod.detect_format(source)
        result = ingest_mod.ingest(source, self.work)

        detail = fmt
        if result.pages:
            detail = (
                f"{len(result.pages)} pages · {result.extract_pages} text, "
                f"{result.ocr_pages} OCR, {result.blank_pages} blank"
            )
        report(1, 1, detail)
        return StageResult(book_id=result.book_id, detail=detail)

    # ---- 2 ---------------------------------------------------------------

    def extract(self, job: Job, report: Report) -> StageResult:
        from ..pipeline import ingest as ingest_mod

        source = Path(job.source_path)
        fmt = ingest_mod.detect_format(source)
        plan = self._plan(source, fmt)
        raw = self._raw(source, fmt, plan)

        blocks = sum(len(c.blocks) for c in raw)
        detail = f"{len(raw)} chapters via {plan.method} · {blocks:,} blocks"
        report(1, 1, detail)
        return StageResult(detail=detail)

    # ---- 3 ---------------------------------------------------------------

    def segment(self, job: Job, report: Report) -> StageResult:
        from ..pipeline import ingest as ingest_mod
        from ..pipeline import segment as segment_mod

        source = Path(job.source_path)
        fmt = ingest_mod.detect_format(source)
        raw = self._raw(source, fmt, self._plan(source, fmt))
        chapters = segment_mod.segment_book(raw)

        book_id = self._book_id(job)
        out = self.work / book_id / "content"
        out.mkdir(parents=True, exist_ok=True)
        for i, chapter in enumerate(chapters, start=1):
            (out / f"{chapter.id}.json").write_text(
                chapter.model_dump_json(exclude_none=True, indent=2), encoding="utf-8"
            )
            report(i, len(chapters), f"chapter {i} of {len(chapters)}")

        sentences = sum(
            len(b.sentences)
            for c in chapters
            for b in c.blocks
            if hasattr(b, "sentences")
        )
        return StageResult(detail=f"{len(chapters)} chapters, {sentences:,} sentences")

    # ---- 4 ---------------------------------------------------------------

    def figures(self, job: Job, report: Report) -> StageResult:
        """Stage 4: crop every figure, then describe it. README §4.

        Extraction and description are separated on purpose. Cropping needs
        no model and always runs, so a book processed with Ollama switched
        off still ends up with its figures, its captions and a `figures.json`
        that says `pending` — and a later run fills those in without
        redoing anything, because the cache is keyed on the image hash.
        """
        from ..engines.vision import OllamaVision
        from ..pipeline import figures as figures_mod
        from ..pipeline import ingest as ingest_mod
        from ..pipeline import segment as segment_mod

        source = Path(job.source_path)
        fmt = ingest_mod.detect_format(source)
        raw = self._raw(source, fmt, self._plan(source, fmt))

        found: list[segment_mod.FigureSource] = []
        segment_mod.segment_book(raw, found)

        book_id = self._book_id(job)
        book_dir = self.work / book_id
        images_dir = book_dir / "figures"
        # Inside figures/, which is where package.py already looks for it and
        # which is the folder it copies into the .narr wholesale — so the
        # descriptions travel to the phone with the pictures.
        manifest = images_dir / "figures.json"

        if not found:
            figures_mod.write_figures_json([], manifest)
            detail = "No figures in this book"
            report(1, 1, detail)
            return StageResult(detail=detail)

        # Anything already described survives, so a re-run is cheap and an
        # edited description is never silently overwritten.
        previous = {f.id: f for f in figures_mod.read_figures_json(manifest)}
        records = figures_mod.extract_images(source, fmt, found, images_dir)
        for record in records:
            was = previous.get(record.id)
            if was and was.status == "done" and was.image_hash == record.image_hash:
                record.description = was.description
                record.model = was.model
                record.edited = was.edited
                record.status = "done"

        describer = OllamaVision()
        if not describer.available():
            figures_mod.write_figures_json(records, manifest)
            detail = (
                f"{len(records)} figure(s) found · descriptions need Ollama "
                f"with {describer.model_name}"
            )
            report(1, 1, detail)
            return StageResult(detail=detail)

        figures_mod.describe_all(
            records,
            {f.figure_id: f for f in found},
            images_dir,
            describer,
            report=report,
        )
        figures_mod.write_figures_json(records, manifest)

        done = sum(1 for r in records if r.status == "done")
        skipped = sum(1 for r in records if r.status == "skipped")
        detail = f"{done} described, {skipped} skipped, {len(records)} in all"
        report(len(records), len(records), detail)
        return StageResult(detail=detail)

    # ---- 5 ---------------------------------------------------------------

    def voice(self, job: Job, report: Report) -> StageResult:
        from ..engines.tts import engine_for
        from ..pipeline import ingest as ingest_mod
        from ..pipeline import segment as segment_mod
        from ..pipeline.synthesize import synthesize_chapter

        source = Path(job.source_path)
        fmt = ingest_mod.detect_format(source)
        chapters = segment_mod.segment_book(self._raw(source, fmt, self._plan(source, fmt)))

        book_id = self._book_id(job)
        out = self.work / book_id / "audio"
        out.mkdir(parents=True, exist_ok=True)

        # What Stage 4 managed to describe. A figure that is pending or
        # skipped is simply absent, and `_text_for` then says nothing where
        # it sits rather than announcing a figure it cannot describe.
        from ..pipeline import figures as figures_mod

        described = figures_mod.spoken_descriptions(
            figures_mod.read_figures_json(
                self.work / book_id / "figures" / "figures.json"
            )
        )

        ledger = _RecordedLedger(out)
        todo = [c for c in chapters if not ledger.is_usable(c.id, job.voice)]
        already = len(chapters) - len(todo)
        report(already, len(chapters), f"{len(todo)} chapter(s) to record")

        # Kokoro or Chatterbox, decided by the voice the book was queued
        # with. Loaded once and reused across chapters either way.
        engine = engine_for(job.voice, voices_dir=self.voices)
        # Stage 5 levels each chapter to one target and says what it had to
        # do to get there. Collected so the stage can report the SHAPE of the
        # book's loudness rather than one chapter's: a book where most
        # chapters needed +4 dB and three needed +14 is a book with a problem
        # upstream, and that is invisible unless the numbers are gathered.
        gains: list[float] = []
        peak_limited: list[str] = []
        limits: list[float] = []
        finals: list[float] = []
        unsaid = 0
        try:
            for i, chapter in enumerate(todo, start=1):
                recorded = synthesize_chapter(
                    chapter, out, voice=job.voice, engine=engine, figures=described
                )
                # Noted before the progress report, so a run killed at this
                # instant resumes without redoing the chapter it just wrote.
                ledger.record(chapter.id, job.voice, recorded.audio_path)
                unsaid += len(recorded.failed)
                if recorded.measured_lufs is not None:
                    gains.append(recorded.gain_db)
                    if recorded.peak_limited:
                        peak_limited.append(chapter.id)
                        limits.append(recorded.limit_db)
                    if recorded.final_lufs is not None:
                        finals.append(recorded.final_lufs)
                    log.info(
                        "%s: %.1f LUFS -> %+.2f dB%s",
                        chapter.id,
                        recorded.measured_lufs,
                        recorded.gain_db,
                        f" (limiter {recorded.limit_db:.1f} dB)"
                        if recorded.peak_limited else "",
                    )
                # Between chapters is also the pause checkpoint, which is why
                # a paused book stops cleanly rather than mid-Opus.
                detail = f"chapter {already + i} of {len(chapters)} · {job.voice}"
                if recorded.measured_lufs is not None:
                    detail += f" · {recorded.gain_db:+.1f} dB"
                    if recorded.peak_limited:
                        detail += f", limiter {recorded.limit_db:.1f} dB"
                if recorded.failed:
                    detail += f" · {len(recorded.failed)} sentence(s) not spoken"
                report(already + i, len(chapters), detail)
        finally:
            # Chatterbox holds a subprocess with a large model in it. A
            # cancelled or failed book must not leave that running, or the
            # next one starts on a machine with no memory left.
            close = getattr(engine, "close", None)
            if callable(close):
                close()

        return StageResult(
            detail=_voice_detail(
                len(chapters), gains, peak_limited, limits, finals, unsaid
            )
        )

    # ---- 6 ---------------------------------------------------------------

    def package(self, job: Job, report: Report) -> StageResult:
        from ..contracts import Models, Options, Source, Voice
        from ..engines.tts import engine_name, voice_label
        from ..pipeline import ingest as ingest_mod
        from ..pipeline import segment as segment_mod
        from ..pipeline.package import build_manifest, verify_package, write_package
        from ..pipeline.segment import SEGMENTER_VERSION

        source = Path(job.source_path)
        fmt = ingest_mod.detect_format(source)
        result = ingest_mod.ingest(source, self.work)
        plan = self._plan(source, fmt)
        raw = self._raw(source, fmt, plan)
        chapters = segment_mod.segment_book(raw)
        kinds = {c.id: r.kind for c, r in zip(chapters, raw)}

        # Written into the package for good, so it has to name the engine that
        # actually read the book. It said "kokoro" for every book until one
        # was first read by something else.
        tts_engine, tts_model = engine_name(job.voice, voices_dir=self.voices)
        label = voice_label(job.voice, voices_dir=self.voices)

        book_dir = self.work / result.book_id
        manifest = build_manifest(
            book_id=result.book_id,
            title=job.title,
            author=ingest_mod.read_author(source, fmt),
            chapters=chapters,
            work_dir=book_dir,
            source=Source(
                type=fmt,
                pages=len(result.pages) or None,
                ocr_pages=result.ocr_pages,
                has_page_numbers=fmt != "epub",
                chapter_detection=plan.method,
            ),
            voice=Voice(engine=tts_engine, id=job.voice, label=label),
            options=Options(),
            models=Models(
                tts=tts_model, ocr="PP-OCRv5" if result.ocr_pages else None
            ),
            segmenter_version=SEGMENTER_VERSION,
            kinds=kinds,
            package_version=self._next_version(result.book_id),
        )

        res = write_package(manifest, book_dir, self.packages)
        problems = verify_package(res.path)
        detail = (
            f"{res.size_bytes / 1e6:.0f} MB · verified"
            if not problems
            # Not a failure. A part-synthesised book is legitimate and the
            # phone is told which chapters have audio - but say so.
            else f"{res.size_bytes / 1e6:.0f} MB · {len(problems)} gap(s)"
        )
        report(1, 1, detail)
        return StageResult(detail=detail)

    # ---- helpers ---------------------------------------------------------

    def _book_id(self, job: Job) -> str:
        if job.book_id:
            return job.book_id
        # Only reachable if a stage ran out of order; recompute rather than
        # crash, since ingest is cheap and deterministic.
        from ..pipeline import ingest as ingest_mod

        return ingest_mod.ingest(Path(job.source_path), self.work).book_id

    def _next_version(self, book_id: str) -> int:
        """Bump package_version when re-packaging a book that already shipped.

        This is the whole update rule on the phone: it re-downloads when the
        PC's number is higher. Re-voicing a book and leaving the version at 1
        would leave the phone holding the old audio forever.
        """
        from ..pipeline.package import read_manifest

        existing = self.packages / f"{book_id}.narr"
        if not existing.is_file():
            return 1
        try:
            return read_manifest(existing).package_version + 1
        except Exception:  # noqa: BLE001 - a corrupt package should not block
            return 1
