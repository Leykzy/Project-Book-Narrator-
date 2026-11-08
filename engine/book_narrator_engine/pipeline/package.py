"""Stage 6: Package.

Writes manifest.json and zips the book into packages/<book_id>.narr — the only
thing that crosses from PC to phone.

Progress is deliberately NOT in here. It syncs separately, so re-processing a book
with a different voice never costs you your place. That is the whole reason
sentence ids are the anchor rather than timestamps.
"""
from __future__ import annotations

import hashlib
import json
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ..contracts import (
    Chapter,
    ChapterRef,
    Cover,
    Manifest,
    Models,
    Options,
    Source,
    Voice,
)

FORMAT_VERSION = 1

# Stored, not deflated, for the audio: Opus is already compressed and re-packing it
# wastes time on both sides for well under a percent. JSON still deflates well.
_AUDIO_SUFFIXES = {".opus", ".ogg", ".m4a", ".mp3", ".png", ".jpg", ".jpeg"}


@dataclass
class PackageResult:
    path: Path
    book_id: str
    size_bytes: int
    chapters: int
    duration_ms: int
    package_version: int


def palette_seed(book_id: str) -> int:
    """A stable 0-255 colour seed for a generated cover.

    The UI designs draw typographic covers rather than artwork, so the colour has
    to come from somewhere repeatable: the same book must look the same on the
    phone, on the desktop, and after re-processing.
    """
    return int(hashlib.sha256(book_id.encode()).hexdigest()[:2], 16)


def _duration_of(timings_path: Path) -> int:
    """Chapter length taken from the timings, which were measured on the encoded
    audio - so this agrees with what the player will actually report."""
    if not timings_path.is_file():
        return 0
    try:
        entries = json.loads(timings_path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return 0
    return max((int(e.get("end_ms", 0)) for e in entries), default=0)


def build_manifest(
    book_id: str,
    title: str,
    chapters: list[Chapter],
    work_dir: Path,
    *,
    author: str | None = None,
    source: Source,
    voice: Voice,
    options: Options | None = None,
    models: Models | None = None,
    segmenter_version: str,
    kinds: dict[str, str] | None = None,
    package_version: int = 1,
    cover_file: str | None = None,
) -> Manifest:
    """Assemble the manifest from what is actually on disk in work_dir."""
    kinds = kinds or {}
    audio_dir = work_dir / "audio"

    refs: list[ChapterRef] = []
    for chapter in chapters:
        sentences = sum(
            len(b.sentences) for b in chapter.blocks if hasattr(b, "sentences")
        )
        refs.append(
            ChapterRef(
                n=chapter.chapter,
                id=chapter.id,
                title=chapter.title,
                kind=kinds.get(chapter.id, "body"),
                duration_ms=_duration_of(audio_dir / f"{chapter.id}.timings.json"),
                sentence_count=sentences,
            )
        )

    figures_json = work_dir / "figures" / "figures.json"
    figure_count = 0
    if figures_json.is_file():
        try:
            figure_count = len(
                json.loads(figures_json.read_text(encoding="utf-8")).get("figures", [])
            )
        except (ValueError, OSError):
            figure_count = 0

    cover = (
        Cover(type="extracted", file=cover_file)
        if cover_file
        else Cover(type="generated", palette_seed=palette_seed(book_id))
    )

    return Manifest(
        format_version=FORMAT_VERSION,
        book_id=book_id,
        title=title,
        author=author,
        cover=cover,
        source=source,
        voice=voice,
        options=options or Options(),
        chapters=refs,
        figure_count=figure_count,
        models=models or Models(),
        segmenter_version=segmenter_version,
        created_at=datetime.now(timezone.utc),
        package_version=package_version,
    )


def write_package(
    manifest: Manifest, work_dir: Path, out_dir: Path
) -> PackageResult:
    """Zip the manifest plus everything in work_dir into <book_id>.narr.

    Only the directories the format defines are included, so stray intermediates
    in work_dir - pages.json, cached renders - never reach the phone.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{manifest.book_id}.narr"

    payload = manifest.model_dump_json(exclude_none=True, indent=2)

    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", payload)

        if manifest.cover and manifest.cover.file:
            cover = work_dir / manifest.cover.file
            if cover.is_file():
                zf.write(cover, manifest.cover.file)

        for folder in ("content", "figures", "audio"):
            source_dir = work_dir / folder
            if not source_dir.is_dir():
                continue
            for item in sorted(source_dir.rglob("*")):
                if not item.is_file():
                    continue
                arcname = f"{folder}/{item.relative_to(source_dir).as_posix()}"
                compress = (
                    zipfile.ZIP_STORED
                    if item.suffix.lower() in _AUDIO_SUFFIXES
                    else zipfile.ZIP_DEFLATED
                )
                zf.write(item, arcname, compress_type=compress)

    return PackageResult(
        path=out_path,
        book_id=manifest.book_id,
        size_bytes=out_path.stat().st_size,
        chapters=len(manifest.chapters),
        duration_ms=sum(c.duration_ms for c in manifest.chapters),
        package_version=manifest.package_version,
    )


def read_manifest(package: Path) -> Manifest:
    """Read a .narr's manifest without unpacking it."""
    with zipfile.ZipFile(package) as zf:
        return Manifest.model_validate_json(zf.read("manifest.json"))


def verify_package(package: Path) -> list[str]:
    """Check a package is internally consistent. Returns a list of problems.

    Worth doing before a package ever reaches the phone: every failure here is one
    the player would otherwise hit as a missing file or a silent chapter.
    """
    problems: list[str] = []
    with zipfile.ZipFile(package) as zf:
        names = set(zf.namelist())
        if "manifest.json" not in names:
            return ["manifest.json is missing"]
        try:
            manifest = Manifest.model_validate_json(zf.read("manifest.json"))
        except Exception as exc:  # noqa: BLE001 - surfaced to the caller as text
            return [f"manifest.json does not validate: {exc}"]

        for ref in manifest.chapters:
            content = f"content/{ref.id}.json"
            audio = f"audio/{ref.id}.opus"
            timings = f"audio/{ref.id}.timings.json"
            if content not in names:
                problems.append(f"{ref.id}: {content} missing")
            if audio not in names:
                problems.append(f"{ref.id}: {audio} missing")
            elif timings not in names:
                problems.append(f"{ref.id}: has audio but no timings")
            elif ref.duration_ms == 0:
                problems.append(f"{ref.id}: duration is zero")

        if manifest.cover and manifest.cover.type == "extracted":
            if not manifest.cover.file or manifest.cover.file not in names:
                problems.append("cover claims to be extracted but is not in the package")

    return problems
