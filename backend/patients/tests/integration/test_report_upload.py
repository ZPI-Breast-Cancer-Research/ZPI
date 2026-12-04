"""Report files the extractor cannot read are refused at upload; a failed extraction shows on the
dashboard."""

from unittest import mock

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from extraction.models import ExtractionResult, StatusChoices

# the start of each kind of file: the upload checks it against the extension
CONTENT = {
    ".jpg": b"\xff\xd8\xff\xe0 scan",
    ".jpeg": b"\xff\xd8\xff\xe0 scan",
    ".png": b"\x89PNG\r\n\x1a\n scan",
}


def report(name: str, content: bytes | None = None) -> SimpleUploadedFile:
    suffix = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    data = content if content is not None else CONTENT.get(suffix, b"Opis badania: zmiana 5 mm")
    return SimpleUploadedFile(name, data, content_type="application/octet-stream")


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["opis.pdf", "opis.docx", "opis"])
@mock.patch("patients.views.put_bytes")
def test_import_refuses_unsupported_report_type(put_bytes, authenticated_client, name):
    # Act
    response = authenticated_client.post(
        reverse("study-import"), {"report": report(name)}, format="multipart"
    )

    # Assert
    assert response.status_code == 400
    assert response.data["code"] == "unsupported_report_type"
    assert ExtractionResult.objects.count() == 0
    put_bytes.assert_not_called()


@pytest.mark.django_db
@mock.patch("patients.views.OrthancClient")
@mock.patch("patients.views._check_archive", return_value=None)
def test_import_refuses_bad_report_before_the_archive_goes_to_orthanc(
    check_archive, orthanc_client, authenticated_client
):
    # Act
    response = authenticated_client.post(
        reverse("study-import"),
        {"archives": SimpleUploadedFile("study.zip", b"zip"), "report": report("opis.pdf")},
        format="multipart",
    )

    # Assert
    assert response.status_code == 400
    orthanc_client.return_value.upload_dicom_zip.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["opis.txt", "skan.JPG", "skan.jpeg", "skan.png"])
@mock.patch("patients.views.current_app.send_task")
@mock.patch("patients.views.put_bytes")
def test_import_accepts_supported_report_types(
    put_bytes, send_task, authenticated_client, django_capture_on_commit_callbacks, name
):
    # Act
    with django_capture_on_commit_callbacks(execute=True):
        response = authenticated_client.post(
            reverse("study-import"), {"report": report(name)}, format="multipart"
        )

    # Assert
    assert response.status_code in (200, 201)
    assert ExtractionResult.objects.get().status == StatusChoices.UPLOADED
    send_task.assert_not_called()


@pytest.mark.django_db
@mock.patch("patients.views.put_bytes")
def test_attach_refuses_unsupported_report_type(put_bytes, authenticated_client, study):
    # Act
    response = authenticated_client.post(
        f"/api/studies/{study.orthanc_path}/attach-report/",
        {"report": report("opis.pdf")},
        format="multipart",
    )

    # Assert
    assert response.status_code == 400
    assert response.data["code"] == "unsupported_report_type"
    assert not ExtractionResult.objects.filter(study=study).exists()
    put_bytes.assert_not_called()


@pytest.mark.django_db
@mock.patch("patients.views._orthanc_studies")
def test_dashboard_lists_failed_extraction_as_processing_error(
    orthanc_studies, authenticated_client, study
):
    # Arrange
    orthanc_studies.return_value = [{"orthanc_id": study.orthanc_path}]
    ExtractionResult.objects.create(study=study, status=StatusChoices.FAILED, error="LLM: down")

    # Act
    response = authenticated_client.get(reverse("dashboard-view"))

    # Assert
    assert response.status_code == 200
    number = str(study.id).zfill(4)  # the study number of the review screens
    assert {"kind": "processing_error", "subject": number, "href": "/badania"} in response.data[
        "attention"
    ]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "name, source", [("opis.txt", "text"), ("skan.JPG", "scan"), ("skan.png", "scan")]
)
@mock.patch("patients.views.current_app.send_task")
@mock.patch("patients.views.put_bytes")
def test_uploaded_report_knows_its_source(
    put_bytes, send_task, authenticated_client, user, name, source
):
    # Act
    response = authenticated_client.post(
        reverse("study-import"), {"report": report(name), "source": "manual"}, format="multipart"
    )

    # Assert: the source comes from the file, not from the request
    assert response.status_code in (200, 201)
    stored = ExtractionResult.objects.get()
    assert stored.source == source
    # nobody ordered the processing yet
    assert stored.requested_by is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("skan.jpg", b"%PDF-1.7 not an image"),
        ("skan.png", b"\xff\xd8\xff\xe0 a jpeg called png"),
        ("opis.txt", b"MZ\x90\x00\x03 a program"),
    ],
    ids=["pdf-as-jpg", "jpeg-as-png", "binary-as-txt"],
)
@mock.patch("patients.views.put_bytes")
def test_import_refuses_a_report_whose_content_is_not_its_type(
    put_bytes, authenticated_client, name, content
):
    # Act
    response = authenticated_client.post(
        reverse("study-import"), {"report": report(name, content)}, format="multipart"
    )

    # Assert
    assert response.status_code == 400
    assert response.data["code"] == "report_content_mismatch"
    put_bytes.assert_not_called()


@pytest.mark.django_db
@mock.patch("patients.views.REPORT_MAX_BYTES", 10)
@mock.patch("patients.views.put_bytes")
def test_import_refuses_a_report_over_the_limit(put_bytes, authenticated_client):
    # Act
    response = authenticated_client.post(
        reverse("study-import"), {"report": report("opis.txt")}, format="multipart"
    )

    # Assert
    assert response.status_code == 413
    assert response.data["code"] == "too_large"
    put_bytes.assert_not_called()


@pytest.mark.django_db
@mock.patch("patients.views.ARCHIVE_MAX_BYTES", 10)
@mock.patch("patients.views.OrthancClient")
def test_import_refuses_an_archive_over_the_limit(orthanc_client, authenticated_client):
    # Act
    response = authenticated_client.post(
        reverse("study-import"),
        {"archives": SimpleUploadedFile("study.zip", b"PK\x03\x04 a big study")},
        format="multipart",
    )

    # Assert
    assert response.status_code == 413
    orthanc_client.return_value.upload_dicom_zip.assert_not_called()
