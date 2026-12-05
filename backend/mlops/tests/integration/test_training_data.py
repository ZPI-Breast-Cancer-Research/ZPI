"""Which studies a training run trains and is tested on (ADR 0007)."""

import pytest
from audit.models import AuditLog
from django.urls import reverse
from mlops import training_data
from mlops.models import TrainingRun
from patients.models import Study
from rest_framework import status
from segmentation.models import SegmentationResult


def _patient(test: bool) -> str:
    """A PatientID that lands in the test set (or not) at the default 20%."""
    for n in range(1000):
        patient = f"P-{n}"
        if (training_data.holdout_bucket(patient) < 20) == test:
            return patient
    raise AssertionError("no such patient")


TRAIN_PATIENT = _patient(test=False)
TEST_PATIENT = _patient(test=True)


class Orthanc:
    """patient_ids() over a dict: Orthanc study id -> PatientID; None = Orthanc is down."""

    def __init__(self, monkeypatch):
        self.patients: dict[str, str] | None = {}
        monkeypatch.setattr(training_data, "patient_ids", lambda: dict(self.patients or {}))

    def add(self, study, patient):
        self.patients[study.orthanc_path] = patient


@pytest.fixture
def orthanc(monkeypatch):
    return Orthanc(monkeypatch)


def _verified(number, status="CORRECTED", accepted_path="mask.nii.gz", role=None):
    study = Study.objects.create(orthanc_path=f"orthanc-{number}", training_role=role)
    SegmentationResult.objects.create(study=study, status=status, accepted_path=accepted_path)
    return study


def _run(status="queued"):
    return TrainingRun.objects.create(version=f"r-{TrainingRun.objects.count()}", status=status)


def _freeze(run=None):
    run = run or _run()
    counts = training_data.freeze(run, training_data.patient_ids())
    return run, counts


def _role(study):
    study.refresh_from_db()
    return study.training_role


# --- roles ---


@pytest.mark.django_db
def test_a_run_gives_verified_studies_a_role_and_freezes_them(orthanc):
    # Arrange
    a, b = _verified(1), _verified(2, status="APPROVED")
    orthanc.add(a, TRAIN_PATIENT)
    orthanc.add(b, TEST_PATIENT)

    # Act
    run, counts = _freeze()

    # Assert
    assert (_role(a), _role(b)) == ("train", "test")
    assert counts == {"train": 1, "test": 1}
    assert set(run.cases.values_list("study", "role", "mask_status")) == {
        (a.id, "train", "CORRECTED"),
        (b.id, "test", "APPROVED"),
    }


@pytest.mark.django_db
def test_studies_of_one_patient_share_the_role_across_runs(orthanc):
    # Arrange: the patient's first study went to the test set in an earlier run
    first = _verified(1)
    orthanc.add(first, TEST_PATIENT)
    _freeze(_run(status="succeeded"))

    # the next study of the same patient, verified later; her PatientID would also say test,
    # so give her first study the other role to see that the stored one wins
    Study.objects.filter(pk=first.pk).update(training_role="train")
    later = _verified(2)
    orthanc.add(later, TEST_PATIENT)

    # Act
    _freeze()

    # Assert
    assert _role(later) == "train"


@pytest.mark.django_db
def test_changing_the_holdout_share_moves_no_study(orthanc, settings):
    # Arrange
    study = _verified(1)
    orthanc.add(study, TRAIN_PATIENT)
    _freeze(_run(status="succeeded"))

    # Act
    settings.RETRAIN_HOLDOUT_PCT = 100
    _freeze()

    # Assert
    assert _role(study) == "train"


@pytest.mark.django_db
def test_a_study_orthanc_does_not_list_waits_without_a_role(orthanc):
    # Arrange: Orthanc down, or the study not in it
    study = _verified(1)

    # Act
    run, counts = _freeze()

    # Assert
    assert _role(study) is None
    assert counts == {"train": 0, "test": 0}
    assert not run.cases.exists()


@pytest.mark.django_db
def test_a_study_without_a_patient_id_is_its_own_patient(orthanc):
    # Arrange
    study = _verified(1)
    orthanc.add(study, "")

    # Act
    _freeze()

    # Assert
    assert _role(study) in ("train", "test")


@pytest.mark.django_db
def test_a_correction_being_saved_is_not_frozen(orthanc):
    # Arrange: corrected in the viewer, not converted yet
    study = _verified(1, accepted_path="")
    orthanc.add(study, TRAIN_PATIENT)

    # Act
    run, _ = _freeze()

    # Assert
    assert not run.cases.exists()


@pytest.mark.django_db
def test_an_excluded_study_is_never_frozen(orthanc):
    # Arrange
    study = _verified(1, role="excluded")
    orthanc.add(study, TRAIN_PATIENT)

    # Act
    run, _ = _freeze()

    # Assert
    assert not run.cases.exists()
    assert _role(study) == "excluded"


# --- the counter of new corrections ---


@pytest.mark.django_db
def test_test_studies_do_not_count_as_new_corrections():
    _verified(1, role="test")
    _verified(2, role="train")
    _verified(3)  # no role yet: it may still go to training

    assert training_data.new_corrections() == 2


@pytest.mark.django_db
def test_corrections_a_successful_run_used_no_longer_count(orthanc):
    # Arrange
    _verified(1, role="train")

    # Act
    _freeze(_run(status="succeeded"))

    # Assert
    assert training_data.new_corrections() == 0


@pytest.mark.django_db
@pytest.mark.parametrize("run_status", ["failed", "cancelled"])
def test_a_run_that_did_not_succeed_does_not_use_up_its_corrections(orthanc, run_status):
    # Arrange: P2 2a, the training can be retried
    _verified(1, role="train")

    # Act
    _freeze(_run(status=run_status))

    # Assert
    assert training_data.new_corrections() == 1


@pytest.mark.django_db
def test_approved_masks_and_corrections_being_saved_do_not_count():
    _verified(1, status="APPROVED", role="train")
    _verified(2, accepted_path="", role="train")

    assert training_data.new_corrections() == 0


# --- excluding a study ---


@pytest.mark.django_db
def test_excluding_a_study_is_final_and_logged(authenticated_client):
    # Arrange
    study = _verified(1, role="test")
    url = reverse("training-exclude-study", kwargs={"study_id": study.orthanc_path})

    # Act
    first = authenticated_client.post(url, {"reason": "zła seria"}, format="json")
    again = authenticated_client.post(url, {"reason": "jeszcze raz"}, format="json")

    # Assert
    assert first.status_code == status.HTTP_200_OK
    assert _role(study) == "excluded"
    assert again.status_code == status.HTTP_409_CONFLICT
    entry = AuditLog.objects.get(kind="study_excluded")
    assert (entry.object, entry.detail) == (f"Badanie {str(study.id).zfill(4)}", "zła seria")


@pytest.mark.django_db
def test_excluding_needs_a_reason(authenticated_client):
    # Arrange
    study = _verified(1)
    url = reverse("training-exclude-study", kwargs={"study_id": study.orthanc_path})

    # Act
    response = authenticated_client.post(url, {"reason": " "}, format="json")

    # Assert
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert _role(study) is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    "role, expected", [("admin", status.HTTP_200_OK), ("radiologist", status.HTTP_403_FORBIDDEN)]
)
def test_studies_are_excluded_by_roles_that_propose_models(client_as, role, expected):
    # Arrange
    study = _verified(1)
    url = reverse("training-exclude-study", kwargs={"study_id": study.orthanc_path})

    # Act
    response = client_as(role).post(url, {"reason": "zgoda wycofana"}, format="json")

    # Assert
    assert response.status_code == expected


# --- the start of a run ---


@pytest.mark.django_db
def test_a_start_where_every_new_case_goes_to_test_keeps_no_role(
    authenticated_client, orthanc, settings, django_capture_on_commit_callbacks
):
    # Arrange
    from unittest import mock

    from mlops import training_runs

    settings.RETRAIN_THRESHOLD = 1
    study = _verified(1)
    orthanc.add(study, TEST_PATIENT)

    # Act
    with mock.patch.object(training_runs.current_app, "send_task") as send_task:
        with django_capture_on_commit_callbacks(execute=True):
            response = authenticated_client.post(reverse("start-training"))

    # Assert
    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json()["code"] == "not_enough_data"
    assert not TrainingRun.objects.exists()
    assert _role(study) is None
    send_task.assert_not_called()
