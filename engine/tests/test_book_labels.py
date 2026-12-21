"""What the phone shows on a cover and on the voice button.

Every package the job pipeline built said no author and showed the voice as its
id ("pk:karen_savage"); only the hand-built Stage 6 sample had either.
"""
from pathlib import Path

import pytest

from book_narrator_engine.engines.tts import voice_label
from book_narrator_engine.pipeline.ingest import _tidy_author, read_author
from book_narrator_engine.store.voices import StoredVoice, VoiceStore

ART_OF_WAR = Path(__file__).resolve().parents[2] / "originals" / "art-of-war.epub"


@pytest.mark.parametrize(
    "raw, shown",
    [
        ("active 6th century B.C. Sunzi", "Sunzi"),
        ("Austen, Jane, 1775-1817", "Jane Austen"),
        ("Aurelius, Marcus, 121-180", "Marcus Aurelius"),
        ("Plato, 427? BCE-347? BCE", "Plato"),
        ("fl. 1200 Snorri", "Snorri"),
        ("Jane Austen", "Jane Austen"),
        ("Homer", "Homer"),
        ("", None),
        ("  ", None),
    ],
)
def test_gutenberg_dates_come_off_the_name(raw, shown):
    assert _tidy_author(raw) == shown


@pytest.mark.skipif(not ART_OF_WAR.is_file(), reason="sample book not present")
def test_reads_the_author_from_the_epub():
    assert read_author(ART_OF_WAR, "epub") == "Sunzi"


def test_an_unreadable_file_has_no_author(tmp_path):
    bad = tmp_path / "x.epub"
    bad.write_bytes(b"not a book")
    assert read_author(bad, "epub") is None


@pytest.mark.parametrize(
    "voice, shown",
    [
        ("bm_daniel", "Daniel"),
        ("af_heart", "Heart"),
        ("pk_alba", "Alba"),
        ("cb_default", "Nano"),
        ("pk:karen_savage", "Karen Savage"),
        ("cb:karen_savage", "Karen Savage"),
    ],
)
def test_voice_ids_become_names(voice, shown):
    assert voice_label(voice) == shown


def test_a_clone_is_named_from_the_store(tmp_path):
    # The store keeps the name as typed; the id is only its slug.
    VoiceStore(tmp_path)._save([StoredVoice(id="gran", label="Grandma Ada")])
    assert voice_label("pk:gran", voices_dir=tmp_path) == "Grandma Ada"


def test_a_deleted_clone_still_gets_a_readable_name(tmp_path):
    assert voice_label("pk:old_friend", voices_dir=tmp_path) == "Old Friend"
