"""OCR engines.

Behind an interface so the model can be swapped without touching the pipeline, as
README section 5 asks.

Two hard-won settings live here, both specific to Paddle on Windows CPU:

  enable_mkldnn=False is mandatory, not a tuning choice. With oneDNN on, Paddle
  3.3.1's PIR executor raises "ConvertPirAttribute2RuntimeAttribute not support"
  and no inference happens at all. It must be passed as a CONSTRUCTOR ARGUMENT -
  the FLAGS_use_mkldnn and FLAGS_enable_pir_api environment variables are ignored,
  because PaddleX configures oneDNN itself.

  PP-OCRv5 is named explicitly. PaddleOCR 3.7 defaults to PP-OCRv6_medium, which
  on this machine costs 2-4 seconds per text line against PP-OCRv5_mobile's 0.55 -
  seven times slower for no benefit we can use. README section 13 specified v5; it
  was right.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

# Paddle is extremely chatty on import and during inference.
os.environ.setdefault("GLOG_minloglevel", "3")

# Mobile is the default: ~0.55 s per text line against the server model's much
# higher cost. Server variants are more accurate on hard scans - mobile rendered
# "FRIDAY,MAY 24,1929" as "FRIDAYMAY24.1929" - so they are worth reaching for on a
# book that reads badly, but not as the everyday choice.
DEFAULT_DET_MODEL = "PP-OCRv5_mobile_det"
DEFAULT_REC_MODEL = "PP-OCRv5_mobile_rec"

# Below this recognition confidence a line is dropped rather than spoken. Reading
# a garbled guess aloud is worse than a short silence.
MIN_CONFIDENCE = 0.60


@dataclass(frozen=True)
class OcrLine:
    """One recognised line of text, in the coordinate space of the image given."""

    text: str
    confidence: float
    bbox: tuple[float, float, float, float]  # x0, y0, x1, y1


class OcrEngine(Protocol):
    def recognise(self, image_path: str) -> list[OcrLine]: ...


class PaddleOcrEngine:
    """PP-OCRv5 through PaddleOCR, CPU only.

    Construction is deferred until the first page: loading the models costs a few
    seconds and allocates real memory, and most books never need OCR at all.
    """

    def __init__(
        self,
        det_model: str = DEFAULT_DET_MODEL,
        rec_model: str = DEFAULT_REC_MODEL,
        lang: str = "en",
        min_confidence: float = MIN_CONFIDENCE,
    ) -> None:
        self._det_model = det_model
        self._rec_model = rec_model
        self._lang = lang
        self._min_confidence = min_confidence
        self._ocr = None

    @property
    def model_name(self) -> str:
        return self._det_model.replace("_det", "")

    def _load(self):
        if self._ocr is None:
            from paddleocr import PaddleOCR

            self._ocr = PaddleOCR(
                lang=self._lang,
                enable_mkldnn=False,  # see module docstring - not optional
                text_detection_model_name=self._det_model,
                text_recognition_model_name=self._rec_model,
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
            )
        return self._ocr

    def unload(self) -> None:
        """Drop the models. The Model Manager runs one heavy model at a time."""
        self._ocr = None

    def recognise(self, image_path: str) -> list[OcrLine]:
        results = self._load().predict(input=str(image_path))

        lines: list[OcrLine] = []
        for result in results:
            texts = result.get("rec_texts", []) or []
            scores = result.get("rec_scores", []) or []
            boxes = result.get("rec_polys", None) or result.get("dt_polys", []) or []
            for i, text in enumerate(texts):
                text = (text or "").strip()
                if not text:
                    continue
                score = float(scores[i]) if i < len(scores) else 0.0
                if score < self._min_confidence:
                    continue
                lines.append(OcrLine(text, score, _bbox_of(boxes[i] if i < len(boxes) else None)))
        return lines


def _bbox_of(poly) -> tuple[float, float, float, float]:
    """Paddle returns a quadrilateral; the pipeline wants an axis-aligned box."""
    if poly is None or len(poly) == 0:
        return (0.0, 0.0, 0.0, 0.0)
    xs = [float(p[0]) for p in poly]
    ys = [float(p[1]) for p in poly]
    return (min(xs), min(ys), max(xs), max(ys))
