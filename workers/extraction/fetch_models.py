"""Download the PaddleOCR models into PADDLE_PDX_CACHE_HOME ahead of time.

The worker image runs this at build time, so the worker needs no internet when it runs (the
production profile gives it none). It needs only paddleocr, not the worker's code, so the image
layer with the models is not rebuilt on every code change; tests/unit/test_fetch_models.py keeps
it in step with the code. The optional models an extraction version may switch on (document
orientation, unwarping, text line orientation) are fetched too.

    python workers/extraction/fetch_models.py [lang]
"""

import os
import sys

LANG = "pl"
ORIENTATION_MODEL = "PP-LCNet_x1_0_doc_ori"


def main(lang: str = LANG) -> None:
    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
    import paddleocr

    paddleocr.PaddleOCR(
        lang=lang,
        use_doc_orientation_classify=True,
        use_doc_unwarping=True,
        use_textline_orientation=True,
    )
    paddleocr.DocImgOrientationClassification(model_name=ORIENTATION_MODEL)


if __name__ == "__main__":
    main(*sys.argv[1:2])
