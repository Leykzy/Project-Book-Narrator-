"""Command line entry point for the processing engine.

    book-narrator inspect  <file>    what is in this book, and what will it cost
    book-narrator process  <file>    run the pipeline and write work/<book_id>/

'inspect' exists because the desktop UI promises it: the Add Books screen reports
"112 scanned pages -> OCR, 3 tables, no figures" before you commit to processing.
It is the same routing pass the pipeline runs, just reported instead of acted on.
"""
from __future__ import annotations

import json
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


if __name__ == "__main__":
    app()
