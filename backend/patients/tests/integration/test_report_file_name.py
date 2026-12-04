"""The uploaded name of a report stays in the database, never in the storage key or the audit:
hospital file names often carry the patient's name (Q1, docs/cybersecurity.md)."""

from unittest import mock

import pytest
from audit.models import AuditLog
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from extraction.models import ExtractionResult

NAME = "Kowalska Anna 44051401359.JPG"


def _upload(client, url, name=NAME):
    # a JPEG signature: the upload checks the content against the extension (common/uploads.py)
    report = SimpleUploadedFile(name, b"\xff\xd8\xff\xe0 scan", content_type="image/jpeg")
    return client.post(url, {"report": report}, format="multipart")


@pytest.mark.django_db
@mock.patch("patients.views.put_bytes")
def test_the_storage_key_holds_no_part_of_the_uploaded_name(put_bytes, authenticated_client):
    # Act
    response = _upload(authenticated_client, reverse("study-import"))

    # Assert
    assert response.status_code in (200, 201)
    row = ExtractionResult.objects.get()
    assert row.report_path.startswith("reports/")
    assert row.report_path.endswith("/report.jpg")
    assert "Kowalska" not in row.report_path and "44051401359" not in row.report_path
    assert put_bytes.call_args.args[2] == row.report_path
    assert row.file_name == NAME


@pytest.mark.django_db
@mock.patch("patients.views.put_bytes")
def test_the_list_of_unassigned_reports_shows_the_uploaded_name(put_bytes, authenticated_client):
    # Arrange
    _upload(authenticated_client, reverse("study-import"))

    # Act
    response = authenticated_client.get(reverse("unassigned-reports-list"))

    # Assert
    [item] = response.json()
    assert (item["fileName"], item["kind"]) == (NAME, "scan")


@pytest.mark.django_db
def test_a_report_stored_before_the_column_shows_the_end_of_its_key():
    row = ExtractionResult(report_path="reports/abc/opis.txt")

    assert row.display_name == "opis.txt"


@pytest.mark.django_db
@mock.patch("patients.views.current_app.send_task")
@mock.patch("patients.views.put_bytes")
def test_attaching_a_report_audits_it_without_its_name(
    put_bytes, send_task, authenticated_client, study
):
    # Act
    response = _upload(authenticated_client, f"/api/studies/{study.orthanc_path}/attach-report/")

    # Assert
    assert response.status_code == 200
    entry = AuditLog.objects.get(kind="attach_report")
    assert "Kowalska" not in entry.detail and "44051401359" not in entry.detail
