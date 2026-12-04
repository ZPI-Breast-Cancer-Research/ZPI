"""Q1 (docs/architecture-drivers.md): no PESEL, name or report text in the worker's logs.

The task runs on a report with a name and a PESEL in its body, and everything it logs (also
what Celery logs from its return value) is checked: on success, on an LLM error and on an
unexpected exception. MLflow is not written to here: the app uses it only as the model registry.
"""

import json
import logging

import pytest
from django.conf import settings

if not settings.configured:  # e.g. pytest -p no:django
    pytest.skip("needs Django settings and a database", allow_module_level=True)

from common.log_redaction import RedactPesel  # noqa: E402
from extraction.models import ExtractionResult as ExtractionRow  # noqa: E402
from extraction.models import StatusChoices  # noqa: E402

from workers.extraction import tasks  # noqa: E402
from workers.extraction.errors import LLMError  # noqa: E402
from workers.extraction.pipeline import Extractor  # noqa: E402
from workers.extraction.tests.factories import (  # noqa: E402
    MMG_QUOTE,
    REPORT,
    FakeLLM,
    answer_json,
)

pytestmark = pytest.mark.django_db

PESEL = "44051401359"
SURNAME = "Nowakowska"
# in the body, past the header the pipeline cuts, so the text the LLM reads has both
REPORT_WITH_PATIENT = REPORT.replace(
    MMG_QUOTE, f"{MMG_QUOTE}\nBadanie pacjentki {SURNAME} Joanna, PESEL {PESEL}."
)
KEY = "reports/abc/report.txt"
SECRETS = (PESEL, SURNAME, MMG_QUOTE[:40])


@pytest.fixture
def storage(monkeypatch):
    def download_file(bucket, key, path):
        path.write_text(REPORT_WITH_PATIENT, encoding="utf-8")
        return path

    monkeypatch.setattr(tasks, "download_file", download_file)


@pytest.fixture
def logs(caplog):
    """Every record, as the worker's handlers print it (with the PESEL filter)."""
    caplog.set_level(logging.DEBUG)
    caplog.handler.addFilter(RedactPesel())
    yield caplog
    caplog.handler.removeFilter(caplog.handler.filters[-1])


def use_llm(monkeypatch, *answers):
    monkeypatch.setattr(tasks, "_extractor", lambda ocr, ext: Extractor(FakeLLM(answers)))


def run():
    row = ExtractionRow.objects.create(report_path=KEY, status=StatusChoices.PENDING)
    returned = tasks.run(keys=[KEY], extraction_id=row.id)
    row.refresh_from_db()
    return row, returned


def assert_no_patient_data(logs, returned):
    printed = logs.text + json.dumps(returned, ensure_ascii=False)
    for secret in SECRETS:
        assert secret not in printed


def test_a_successful_run_logs_no_patient_data(monkeypatch, storage, logs):
    use_llm(monkeypatch, answer_json())

    row, returned = run()

    assert row.status == StatusChoices.COMPLETED
    assert PESEL in row.ocr_text  # the text is kept, in the database only
    assert_no_patient_data(logs, returned)


def test_an_llm_error_logs_no_patient_data(monkeypatch, storage, logs):
    use_llm(monkeypatch, LLMError("POST http://llm/v1/chat/completions -> HTTP 400"))

    row, returned = run()

    assert row.status == StatusChoices.FAILED
    assert_no_patient_data(logs, returned)


def test_an_unexpected_error_quoting_the_report_logs_no_pesel(monkeypatch, storage, logs):
    # Arrange: a bug whose message quotes a PESEL; the traceback is logged
    def broken(ocr, ext):
        raise ValueError(f"cannot parse {PESEL}")

    monkeypatch.setattr(tasks, "_extractor", broken)

    # Act
    row, returned = run()

    # Assert
    assert row.status == StatusChoices.FAILED
    assert "Extraction" in logs.text  # it was logged, with the number masked
    assert PESEL not in logs.text
    assert PESEL not in json.dumps(returned)
