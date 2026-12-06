from unittest import mock

import pytest
from django.urls import reverse
from patients.views import OrthancUnavailable


@pytest.mark.django_db
@mock.patch("patients.views._orthanc_studies")
def test_study_list_returns_orthanc_studies(
    mock_orthanc,
    authenticated_client,
    study,
):
    mock_orthanc.return_value = [
        {
            "orthanc_id": study.orthanc_path,
            "study_instance_uid": "1.2.3.4.5",
            "patient_id": "P123",
            "study_date": "20250101",
            "description": "Test study",
            "modalities": ["CT"],
            "series_count": 1,
            "viewer_url": "http://orthanc/viewer",
        }
    ]

    response = authenticated_client.get(reverse("study-list"))

    assert response.status_code == 200
    assert len(response.data) >= 1


@pytest.mark.django_db
@mock.patch("patients.views._orthanc_studies", side_effect=OrthancUnavailable)
def test_study_list_returns_empty_list_when_orthanc_unavailable(
    mock_orthanc,
    authenticated_client,
):
    response = authenticated_client.get(reverse("study-list"))

    assert response.status_code == 503


@pytest.mark.django_db
@mock.patch(
    "patients.views._orthanc_studies",
    return_value=[
        {
            "orthanc_id": "unknown-study",
            "MainDicomTags": {},
        }
    ],
)
def test_study_list_does_not_return_unknown_orthanc_study(
    mock_orthanc,
    authenticated_client,
):
    response = authenticated_client.get(reverse("study-list"))

    assert response.status_code == 200
    assert not any(item.get("orthanc_path") == "unknown-study" for item in response.data)


# --- patient history (#154): BI-RADS, size and volume of a verified study ---

MEASURED = {"volume_ml": 2.4, "largest_volume_ml": 2.1, "dimensions_mm": [18.0, 12.5, 9.0]}


def _orthanc_row(orthanc_id):
    return {"orthanc_id": orthanc_id, "patient_id": "P-1", "study_date": "20261020"}


def _list(client, *orthanc_ids):
    with mock.patch(
        "patients.views._orthanc_studies", return_value=[_orthanc_row(i) for i in orthanc_ids]
    ):
        response = client.get(reverse("study-list"))
    assert response.status_code == 200
    return {row["orthanc_id"]: row for row in response.data}


def _verified_study(number, birads="4c", seg_status="APPROVED", ext_status="APPROVED"):
    from extraction.models import ExtractionResult
    from patients.models import Study
    from segmentation.models import SegmentationResult

    study = Study.objects.create(orthanc_path=f"orthanc-{number}")
    SegmentationResult.objects.create(
        study=study,
        status=seg_status,
        measurements=MEASURED,
        generated_path="g.nii.gz",
        accepted_path="a.nii.gz",
    )
    ExtractionResult.objects.create(
        study=study,
        status=ext_status,
        generated_report={"wniosek": {"birads": "5"}},
        accepted_report={"wniosek": {"birads": birads}},
    )
    return study


@pytest.mark.django_db
def test_a_verified_study_has_birads_size_and_volume(authenticated_client):
    # Arrange
    study = _verified_study(1)

    # Act
    row = _list(authenticated_client, study.orthanc_path)[study.orthanc_path]

    # Assert: the accepted report's conclusion, not the model's; the longest dimension
    assert (row["birads"], row["size_mm"], row["volume_ml"]) == ("4C", 18.0, 2.4)


@pytest.mark.django_db
def test_a_mask_not_verified_yet_has_no_numbers(authenticated_client):
    # Arrange: the model's numbers are there, but nobody approved them
    study = _verified_study(1, seg_status="COMPLETED")

    # Act
    row = _list(authenticated_client, study.orthanc_path)[study.orthanc_path]

    # Assert
    assert (row["size_mm"], row["volume_ml"]) == (None, None)


@pytest.mark.django_db
def test_a_correction_being_saved_has_no_numbers(authenticated_client):
    # Arrange: until the worker converts it, the measurements are still the model's mask's
    from segmentation.models import SegmentationResult

    study = _verified_study(1, seg_status="CORRECTED")
    SegmentationResult.objects.filter(study=study).update(accepted_path="")

    # Act
    row = _list(authenticated_client, study.orthanc_path)[study.orthanc_path]

    # Assert
    assert (row["size_mm"], row["volume_ml"]) == (None, None)


@pytest.mark.django_db
def test_a_report_not_verified_yet_has_no_birads(authenticated_client):
    # Arrange
    study = _verified_study(1, ext_status="COMPLETED")

    # Act
    row = _list(authenticated_client, study.orthanc_path)[study.orthanc_path]

    # Assert
    assert row["birads"] is None
    assert row["size_mm"] == 18.0


@pytest.mark.django_db
def test_a_study_has_the_number_of_the_review_screens(authenticated_client, study):
    # Act
    row = _list(authenticated_client, study.orthanc_path)[study.orthanc_path]

    # Assert
    assert row["number"] == str(study.id).zfill(4)


@pytest.mark.django_db
def test_a_study_without_results_has_nulls(authenticated_client, study):
    # Act
    row = _list(authenticated_client, study.orthanc_path)[study.orthanc_path]

    # Assert
    assert (row["birads"], row["size_mm"], row["volume_ml"]) == (None, None, None)


@pytest.mark.django_db
def test_the_history_numbers_cost_no_extra_queries(
    authenticated_client, django_assert_max_num_queries
):
    # Arrange: the session and user queries, plus the three of _load_state
    studies = [_verified_study(n) for n in range(1, 6)]
    ids = [s.orthanc_path for s in studies]
    _list(authenticated_client, ids[0])  # warm up the session

    # Act / Assert: as many queries for five studies as for one
    with django_assert_max_num_queries(6) as one:
        _list(authenticated_client, ids[0])
    with django_assert_max_num_queries(len(one.captured_queries)):
        rows = _list(authenticated_client, *ids)
    assert [rows[i]["birads"] for i in ids] == ["4C"] * 5
