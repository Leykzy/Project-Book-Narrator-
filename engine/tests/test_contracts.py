"""The Pydantic models and the JSON Schemas must describe the same thing.

Each example fixture is parsed by the model, dumped back out, and the result is
validated against the schema. If either side drifts, this fails.
"""
import json
from datetime import datetime
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from book_narrator_engine import contracts as c

SCHEMAS = Path(__file__).resolve().parents[2] / "shared" / "schemas"
EXAMPLES = SCHEMAS / "examples"

CASES = [
    ("manifest", c.Manifest, None),
    ("chapter", c.Chapter, None),
    ("figures", c.Figures, None),
    ("progress", c.Progress, None),
    ("timings", None, c.Timing),  # a bare array, so validate item by item
]


def _schema(name):
    return json.loads((SCHEMAS / f"{name}.schema.json").read_text(encoding="utf-8"))


def _example(name):
    return json.loads((EXAMPLES / f"{name}.example.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name,model,item_model", CASES)
def test_example_roundtrips_through_model_and_still_validates(name, model, item_model):
    raw = _example(name)
    if model is not None:
        dumped = json.loads(model.model_validate(raw).model_dump_json(exclude_none=True))
    else:
        dumped = [
            json.loads(item_model.model_validate(i).model_dump_json(exclude_none=True))
            for i in raw
        ]
    errors = list(Draft202012Validator(_schema(name)).iter_errors(dumped))
    assert not errors, "\n".join(f"/{'/'.join(map(str, e.path))}: {e.message}" for e in errors)


def test_unknown_field_is_rejected():
    """Schemas set additionalProperties:false; the models must be just as strict."""
    bad = _example("progress") | {"typo_field": 1}
    with pytest.raises(ValidationError):
        c.Progress.model_validate(bad)


def test_sentence_id_namespace_is_enforced():
    with pytest.raises(ValidationError):
        c.Sentence(id="b1", text="wrong namespace")


def test_block_discriminator_rejects_unknown_type():
    with pytest.raises(ValidationError):
        c.Chapter.model_validate(
            {"chapter": 1, "id": "ch_001", "title": "x",
             "blocks": [{"type": "sidebar", "id": "b1"}]}
        )


def test_footnote_requires_marker():
    with pytest.raises(ValidationError):
        c.FootnoteBlock.model_validate(
            {"type": "footnote", "id": "b1",
             "sentences": [{"id": "s1", "text": "x"}]}
        )


def test_table_row_requires_spoken_text():
    with pytest.raises(ValidationError):
        c.TableRow.model_validate({"id": "s1", "cells": ["a", "b"]})


def test_manifest_requires_segmenter_version():
    bad = _example("manifest")
    del bad["segmenter_version"]
    with pytest.raises(ValidationError):
        c.Manifest.model_validate(bad)
