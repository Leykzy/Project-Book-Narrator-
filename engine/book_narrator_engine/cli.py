"""Command line entry point for the processing engine.

    book-narrator inspect  <file>    what is in this book, and what will it cost
    book-narrator process  <file>    run the pipeline and write work/<book_id>/

'inspect' exists because the desktop UI promises it: the Add Books screen reports
"112 scanned pages -> OCR, 3 tables, no figures" before you commit to processing.
It is the same routing pass the pipeline runs, just reported instead of acted on.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
from pathlib import Path

import pymupdf
import typer
from ebooklib import epub
from rich.console import Console
from rich.table import Table

from .pipeline import chapters as chapter_detect
from .pipeline import extract as extract_epub_mod
from .pipeline import extract_pdf as extract_pdf_mod
from .pipeline import ingest as ingest_mod
from .pipeline import segment as segment_mod

# Book text is full of characters the Windows console's default code page cannot
# encode. Without this, printing a chapter title raises UnicodeEncodeError.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

app = typer.Typer(add_completion=False, help="Turn a book into text, audio and timings.")
console = Console()


def _plan_for(path: Path, fmt: str) -> chapter_detect.ChapterPlan:
    """Walk down the chapter-detection ladder until a rung produces something."""
    if fmt == "epub":
        return chapter_detect.detect_epub(epub.read_epub(str(path)))
    with pymupdf.open(str(path)) as doc:
        plan = chapter_detect.detect_pdf_toc(doc)
        if plan.method == "fallback":
            plan = chapter_detect.fallback(doc.page_count)
        return plan


def _extract(path: Path, fmt: str, plan, detect_tables: bool):
    if fmt == "epub":
        return extract_epub_mod.extract_epub(path, plan)
    return extract_pdf_mod.extract_pdf(path, plan, detect_tables=detect_tables)


@app.command()
def inspect(
    source: Path = typer.Argument(..., exists=True, readable=True),
    tables: bool = typer.Option(
        False, "--tables", help="Also count tables. Slow: ~500ms per page."
    ),
) -> None:
    """Report what is in a book without processing it."""
    started = time.time()
    fmt = ingest_mod.detect_format(source)
    result = ingest_mod.ingest(source, Path("work"))
    plan = _plan_for(source, fmt)
    chapters = segment_mod.segment_book(_extract(source, fmt, plan, tables))

    body = [c for c in chapters if True]
    sentences = sum(
        len(b.sentences) for c in chapters for b in c.blocks if hasattr(b, "sentences")
    )
    counts: dict[str, int] = {}
    for c in chapters:
        for b in c.blocks:
            counts[b.type] = counts.get(b.type, 0) + 1

    grid = Table(show_header=False, box=None, padding=(0, 2))
    grid.add_row("file", source.name)
    grid.add_row("book_id", result.book_id[:16] + "…")
    grid.add_row("format", fmt)
    if result.pages:
        grid.add_row(
            "pages",
            f"{len(result.pages)}  "
            f"({result.extract_pages} text, {result.ocr_pages} need OCR, "
            f"{result.blank_pages} blank)",
        )
    grid.add_row("chapters", f"{len(body)}  (detected via {plan.method})")
    grid.add_row("sentences", f"{sentences:,}")
    grid.add_row("headings", str(counts.get("heading", 0)))
    grid.add_row("figures", str(counts.get("figure", 0)))
    grid.add_row("tables", str(counts.get("table", 0)) if tables else "not counted (--tables)")
    grid.add_row("took", f"{time.time() - started:.1f}s")
    console.print(grid)

    if plan.method == "fallback":
        console.print(
            "\n[yellow]No chapter structure found.[/] Chapters are fixed page spans, "
            "so the chapter list will not match the book."
        )


@app.command()
def process(
    source: Path = typer.Argument(..., exists=True, readable=True),
    work: Path = typer.Option(Path("work"), help="Where intermediate output is written."),
    no_tables: bool = typer.Option(False, "--no-tables", help="Skip table detection."),
) -> None:
    """Run the pipeline over one book, writing work/<book_id>/content/."""
    started = time.time()

    console.print(f"[bold]{source.name}[/]")
    fmt = ingest_mod.detect_format(source)
    result = ingest_mod.ingest(source, work)
    console.print(f"  1 ingest    {fmt}, book_id {result.book_id[:12]}…")
    if result.pages:
        console.print(
            f"              {result.extract_pages} text pages, "
            f"{result.ocr_pages} need OCR, {result.blank_pages} blank"
        )
    if result.ocr_pages:
        console.print(
            f"  [yellow]note[/]        {result.ocr_pages} page(s) need OCR, "
            "which is Phase 2. Their text will be missing for now."
        )

    plan = _plan_for(source, fmt)
    console.print(f"  2 chapters  {len(plan.chapters)} found via {plan.method}")

    raw = _extract(source, fmt, plan, detect_tables=not no_tables)
    console.print(f"  3 extract   {sum(len(c.blocks) for c in raw):,} blocks")

    chapters = segment_mod.segment_book(raw)
    sentences = sum(
        len(b.sentences) for c in chapters for b in c.blocks if hasattr(b, "sentences")
    )
    console.print(f"  4 segment   {len(chapters)} chapters, {sentences:,} sentences")

    out = work / result.book_id / "content"
    out.mkdir(parents=True, exist_ok=True)
    for chapter in chapters:
        (out / f"{chapter.id}.json").write_text(
            chapter.model_dump_json(exclude_none=True, indent=2), encoding="utf-8"
        )
    (work / result.book_id / "chapters.json").write_text(
        json.dumps(
            [
                {"n": c.chapter, "id": c.id, "title": c.title, "sentences": len(
                    [s for b in c.blocks if hasattr(b, "sentences") for s in b.sentences]
                )}
                for c in chapters
            ],
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    console.print(f"  5 write     {out}")
    console.print(
        f"\n[green]done[/] in {time.time() - started:.1f}s  "
        "[dim](voice synthesis is Stage 5, not built yet)[/]"
    )


@app.command()
def speak(
    source: Path = typer.Argument(..., exists=True, readable=True),
    voice: str = typer.Option("bm_daniel", help="Kokoro voice id, e.g. bm_daniel."),
    commentary_voice: str = typer.Option(
        "", "--commentary-voice",
        help="Second voice for bracketed editorial asides, e.g. bm_lewis. "
             "Half of Giles's Art of War is his commentary, not Sun Tzu.",
    ),
    chapters: str = typer.Option(
        "", help="Which chapters, e.g. '3' or '1-5'. Default: all of them."
    ),
    work: Path = typer.Option(Path("work")),
    workers: int = typer.Option(0, help="Parallel synthesis threads. 0 = half your cores."),
) -> None:
    """Synthesise chapters to Opus plus timings.

    Roughly 1.7x realtime on this machine, so a full book is an overnight job.
    Pass --chapters to render just one and listen before committing to all of it.
    """
    from .engines.tts import KokoroEngine
    from .pipeline.synthesize import synthesize_chapter

    fmt = ingest_mod.detect_format(source)
    result = ingest_mod.ingest(source, work)
    plan = _plan_for(source, fmt)
    all_chapters = segment_mod.segment_book(_extract(source, fmt, plan, detect_tables=True))

    wanted = all_chapters
    if chapters:
        lo, _, hi = chapters.partition("-")
        lo_n, hi_n = int(lo), int(hi or lo)
        wanted = [c for c in all_chapters if lo_n <= c.chapter <= hi_n]
    if not wanted:
        console.print(f"[red]No chapters matched {chapters!r}.[/]")
        raise typer.Exit(1)

    out = work / result.book_id / "audio"
    out.mkdir(parents=True, exist_ok=True)

    console.print(f"[bold]{source.name}[/]  voice {voice}  {len(wanted)} chapter(s)")
    engine = KokoroEngine()  # loaded once and reused across chapters
    total_audio = total_wall = 0.0
    for chapter in wanted:
        started = time.time()
        res = synthesize_chapter(
            chapter, out, voice=voice, engine=engine,
            workers=workers or None,
            commentary_voice=commentary_voice or None,
        )
        wall = time.time() - started
        total_audio += res.duration_ms / 1000
        total_wall += wall
        note = f"  [yellow]{len(res.skipped)} skipped[/]" if res.skipped else ""
        console.print(
            f"  {chapter.id}  {res.units:>4} units  "
            f"{res.duration_ms / 1000 / 60:5.1f} min audio  "
            f"in {wall / 60:4.1f} min  ({res.duration_ms / 1000 / wall:.2f}x){note}"
        )

    console.print(
        f"\n[green]done[/] {total_audio / 60:.1f} min of audio in "
        f"{total_wall / 60:.1f} min  ({total_audio / max(total_wall, 1):.2f}x realtime)"
    )
    console.print(f"  {out}")


@app.command()
def package(
    source: Path = typer.Argument(..., exists=True, readable=True),
    voice: str = typer.Option("bm_daniel", help="Voice the audio was rendered with."),
    work: Path = typer.Option(Path("work")),
    out: Path = typer.Option(Path("packages"), help="Where the .narr is written."),
    version: int = typer.Option(1, help="package_version; raise it when re-issuing."),
) -> None:
    """Write manifest.json and zip the book into packages/<book_id>.narr.

    Reads whatever Stages 1-5 have already produced under work/<book_id>/, so run
    'process' and 'speak' first. Afterwards it verifies the package and reports
    anything the player would trip over.
    """
    from .contracts import Models, Options, Source, Voice
    from .pipeline.package import build_manifest, verify_package, write_package
    from .pipeline.segment import SEGMENTER_VERSION

    fmt = ingest_mod.detect_format(source)
    result = ingest_mod.ingest(source, work)
    plan = _plan_for(source, fmt)
    raw = _extract(source, fmt, plan, detect_tables=True)
    chapters = segment_mod.segment_book(raw)
    kinds = {c.id: r.kind for c, r in zip(chapters, raw)}

    book_dir = work / result.book_id
    manifest = build_manifest(
        book_id=result.book_id,
        title=source.stem.replace("-", " ").title(),
        chapters=chapters,
        work_dir=book_dir,
        source=Source(
            type=fmt,
            pages=len(result.pages) or None,
            ocr_pages=result.ocr_pages,
            # EPUBs have no pages; the reader hides page chrome when this is false
            # rather than inventing a number.
            has_page_numbers=fmt != "epub",
            chapter_detection=plan.method,
        ),
        voice=Voice(engine="kokoro", id=voice),
        options=Options(),
        models=Models(tts="kokoro-82m", ocr="PP-OCRv5" if result.ocr_pages else None),
        segmenter_version=SEGMENTER_VERSION,
        kinds=kinds,
        package_version=version,
    )

    res = write_package(manifest, book_dir, out)
    body = sum(1 for c in manifest.chapters if c.kind == "body")
    console.print(f"[bold]{res.path}[/]")
    console.print(f"  {res.size_bytes / 1e6:.1f} MB   {res.chapters} chapters "
                  f"({body} body)   {res.duration_ms / 3_600_000:.1f} h audio")

    problems = verify_package(res.path)
    if problems:
        console.print(f"\n[yellow]{len(problems)} problem(s):[/]")
        for p in problems[:10]:
            console.print(f"  {p}")
        if len(problems) > 10:
            console.print(f"  … and {len(problems) - 10} more")
        console.print("\n[dim]Run 'speak' for the missing chapters, then package again.[/]")
    else:
        console.print("\n[green]verified[/] - every chapter has content, audio and timings")


@app.command()
def serve(
    packages: Path = typer.Option(Path("packages"), help="Where the .narr files live."),
    db: Path = typer.Option(Path("work/sync.db"), help="Devices and synced progress."),
    port: int = typer.Option(8766, help="README §3 fixes this port for the phone."),
    no_mdns: bool = typer.Option(False, "--no-mdns", help="Skip the mDNS advertisement."),
    pair_now: bool = typer.Option(
        False,
        "--pair-now",
        help="Print a pairing code at startup. Stands in for the desktop app's "
        "pairing screen until it exists.",
    ),
) -> None:
    """Serve packages to the phone over the home Wi-Fi (README §7.1).

    Listens on 0.0.0.0 so the phone can reach it, but refuses any request that
    does not come from a private address - see sync/server.py.
    """
    import contextlib

    import uvicorn

    from .sync import build
    from .sync.discovery import advertise, local_ip

    app_, store, pairing = build(packages_dir=packages, db_path=db)
    books = store.books()

    console.print(f"[bold]Book Narrator sync[/]  {len(books)} book(s) in {packages}")
    for b in books:
        console.print(
            f"  {b.title[:46]:<46} {b.chapters_with_audio}/{b.chapters} ch "
            f"{b.size_bytes / 1e6:6.1f} MB"
        )

    paired = store.devices()
    console.print()
    if paired:
        console.print(f"[dim]paired: {', '.join(d['name'] for d in paired)}[/]")
    else:
        console.print(
            "[yellow]No device paired yet.[/] Open pairing from the desktop app "
            "when it exists; until then use --pair-now to print a code."
        )

    with contextlib.ExitStack() as stack:
        address = (
            local_ip() if no_mdns else stack.enter_context(advertise(port))
        )
        console.print()
        console.print(
            f"  listening on [bold]http://{address}:{port}[/]"
            + ("" if no_mdns else "   (advertised as _booknarrator._tcp)")
        )
        if pair_now:
            console.print(f"  pairing code [bold]{pairing.open()}[/]  (3 minutes)")
        uvicorn.run(app_, host="0.0.0.0", port=port, log_level="warning")


@app.command()
def engine(
    work: Path = typer.Option(Path("work"), help="Intermediate output per book."),
    packages: Path = typer.Option(Path("packages"), help="Finished .narr files."),
    originals: Path = typer.Option(
        Path("originals"),
        help="Where source books are kept, so a job can always be re-run.",
    ),
    voices: Path = typer.Option(
        Path("voices"),
        help="Cloned Chatterbox voices and their reference clips.",
    ),
    watch: Path = typer.Option(
        Path.home() / "Documents" / "Book Narrator Inbox",
        help="Drop a book in here and it is processed on its own.",
    ),
    no_watch: bool = typer.Option(
        False, "--no-watch", help="Do not watch a folder for new books."
    ),
    db: Path = typer.Option(Path("work/jobs.db"), help="The processing queue."),
    sync_db: Path = typer.Option(Path("work/sync.db"), help="Devices and progress."),
    port: int = typer.Option(8765, help="README §3 fixes this port for the desktop app."),
    sync_port: int = typer.Option(8766, help="The phone-facing sync server."),
    no_sync: bool = typer.Option(False, "--no-sync", help="Engine only, no phone server."),
    no_mdns: bool = typer.Option(False, "--no-mdns", help="Skip the mDNS advertisement."),
) -> None:
    """Run the processing engine, its API, and the phone sync server.

    Two servers, one process, because they share the library and the pairing
    code: the engine API on 127.0.0.1 for the desktop app, and the phone's
    sync server on the home network. Settings' "keep the engine running when
    the window is closed" is this process, not the UI.
    """
    import uvicorn

    import threading

    from .jobs import Broadcaster, JobRunner, JobStore, WatchFolder, create_app
    from .jobs.pipeline import EnginePipeline
    from .sync.discovery import advertise, local_ip
    from .sync.server import PairingWindow
    from .sync.server import create_app as create_sync_app
    from .sync.store import SyncStore
    from . import service

    # Before anything else touches the queue - see `claim_port`.
    claimed = service.claim_port(port)
    if claimed is None:
        console.print(f"[yellow]An engine is already running on port {port}.[/]")
        raise typer.Exit(1)
    service.register(Path.cwd())

    jobs = JobStore(db)
    sync = SyncStore(db_path=sync_db, packages_dir=packages)
    bus = Broadcaster()
    # One pairing window shared by both servers: the desktop app shows the
    # code (design page 25) and the phone redeems it on the sync server, so
    # they have to be the same object in the same process.
    pairing = PairingWindow()

    runner = JobRunner(
        jobs,
        EnginePipeline(work=work, packages=packages, voices=voices),
        on_change=bus.publish,
    )
    api = create_app(
        jobs=jobs, runner=runner, sync_store=sync, originals=originals,
        broadcaster=bus, pairing=pairing,
        watch_folder=None if no_watch else watch,
        voices_dir=voices,
        on_shutdown=lambda: setattr(server, "should_exit", True),
    )
    # A phone or the app holding a socket open must not keep it alive.
    server = uvicorn.Server(
        uvicorn.Config(api, log_level="warning", timeout_graceful_shutdown=3)
    )

    watcher: WatchFolder | None = None
    if not no_watch:
        watcher = WatchFolder(
            watch,
            originals=originals,
            store=jobs,
            packages=packages,
            on_queued=runner.nudge,
        )
        watcher.start()

    runner.start()
    waiting = jobs.active()
    console.print("[bold]Book Narrator engine[/]")
    console.print(f"  {len(sync.books())} book(s) ready, {len(waiting)} in the queue")
    if watcher is not None:
        console.print(f"  watching [bold]{watcher.folder}[/]")
    for j in waiting:
        console.print(f"    {j.title[:44]:<44} {j.status.value} · {j.stage.label}")

    sync_server: uvicorn.Server | None = None
    sync_thread: threading.Thread | None = None
    if not no_sync:
        # The queue is handed to the sync server so a phone can send a book
        # to this PC (README §7.1's POST /books). Same process, so it is the
        # same queue the desktop app adds to and the same runner drains.
        sync_app = create_sync_app(
            sync, pairing, jobs=jobs, originals=originals, on_queued=runner.nudge
        )
        sync_server = uvicorn.Server(
            uvicorn.Config(
                sync_app, host="0.0.0.0", port=sync_port, log_level="warning"
            )
        )
        sync_thread = threading.Thread(
            target=sync_server.run, name="sync-server", daemon=True
        )
        sync_thread.start()

    console.print()
    console.print(f"  engine  [bold]http://127.0.0.1:{port}[/]   (desktop app only)")
    if not no_sync:
        console.print(
            f"  phones  [bold]http://{local_ip()}:{sync_port}[/]   "
            f"{len(sync.devices())} paired"
        )

    import contextlib

    try:
        with contextlib.ExitStack() as stack:
            if not no_sync and not no_mdns:
                stack.enter_context(advertise(sync_port))
            server.run(sockets=[claimed])
    finally:
        if sync_server is not None:
            sync_server.should_exit = True
        if sync_thread is not None:
            sync_thread.join(timeout=5)
        if watcher is not None:
            watcher.stop()
        finished = runner.stop(timeout=3)
        if not finished:
            # A book is mid-chapter, and Python would wait at exit for every
            # sentence already handed to the thread pool: minutes of a hidden
            # process still using the CPU after someone pressed Stop. The
            # chapter is recorded again whole next time, and `reclaim_running`
            # puts the job back in the queue, so there is nothing to wait for.
            # The voice worker exits when its pipe closes.
            logging.shutdown()
            sys.stdout.flush()
            os._exit(0)
        jobs.close()
        sync.close()


@app.command()
def relevel_voices(
    voices: Path = typer.Option(
        Path("voices"), help="The voice store. Same default as `engine`."
    ),
    voice: str = typer.Option(None, help="Just this one voice id. Default: all."),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Say what would change without writing anything."
    ),
) -> None:
    """Bring stored voice clips to the standard level (CONTEXT §31).

    Pocket TTS reproduces the LEVEL of its reference clip, so a quiet clip
    makes a quiet audiobook. Clips imported before levelling existed sit at
    whatever level they arrived at; this brings them into line.

    Safe to run repeatedly - a clip already at target is left untouched.
    """
    from .store.voices import VoiceStore

    store = VoiceStore(voices)
    if not store.all():
        console.print(f"[yellow]No voices in {voices}[/]")
        return

    if dry_run:
        from . import loudness as L

        console.print(f"Target is {L.TARGET_LUFS:.0f} LUFS.\n")
        for stored in store.all():
            path = store.root / stored.file
            if not path.is_file():
                console.print(f"  {stored.id}: [red]clip missing[/]")
                continue
            measured = L.measure(path)
            if measured is None:
                console.print(f"  {stored.id}: [yellow]cannot measure[/]")
                continue
            gain = L.gain_db(measured)
            verdict = (
                "already level" if abs(gain) < L.MIN_GAIN_DB else f"would move {gain:+.1f} dB"
            )
            console.print(
                f"  {stored.id}: {measured.lufs:6.1f} LUFS · {verdict}"
            )
        return

    changed = store.relevel(voice)
    if not changed:
        console.print("[green]Nothing to do[/] - every clip is already at level.")
        return
    for voice_id, gain in changed:
        note = (
            "  [yellow](large - re-importing the original would be cleaner)[/]"
            if abs(gain) > 12.0
            else ""
        )
        console.print(f"  {voice_id}: {gain:+.1f} dB{note}")
    console.print(f"\n[green]Relevelled {len(changed)} clip(s)[/]")


if __name__ == "__main__":
    app()
