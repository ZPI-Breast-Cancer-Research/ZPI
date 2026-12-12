"""The models baked into the worker image are the ones the worker loads: without internet in
production, a model missing from the image would fail the first OCR."""

import sys
import types

from workers.extraction import fetch_models
from workers.extraction.config import Settings
from workers.extraction.orientation.paddle import MODEL_NAME


def test_fetches_the_default_language_and_orientation_model():
    assert fetch_models.LANG == Settings().ocr_lang
    assert fetch_models.ORIENTATION_MODEL == MODEL_NAME


def test_fetches_every_optional_model(monkeypatch):
    calls = []
    fake = types.SimpleNamespace(
        PaddleOCR=lambda **kw: calls.append(("ocr", kw)),
        DocImgOrientationClassification=lambda **kw: calls.append(("orientation", kw)),
    )
    monkeypatch.setitem(sys.modules, "paddleocr", fake)

    fetch_models.main("pl")

    assert calls == [
        (
            "ocr",
            {
                "lang": "pl",
                "use_doc_orientation_classify": True,
                "use_doc_unwarping": True,
                "use_textline_orientation": True,
            },
        ),
        ("orientation", {"model_name": MODEL_NAME}),
    ]
