"""Training runs: start, stop, progress and stale runs (ADR 0006)."""

from datetime import timedelta
from unittest import mock

import pytest
from audit.models import AuditLog
from django.db import IntegrityError
from django.urls import reverse
from django.utils import timezone
from mlops import training_runs
from mlops.models import ModelVersion, TrainingRun
from rest_framework import status


@pytest.fixture
def celery():
    """send_task and revoke of the Celery app the runs use."""
    with (
        mock.patch.object(training_runs.current_app, "send_task") as send_task,
        mock.patch.object(training_runs.current_app.control, "revoke") as revoke,
    ):
        yield send_task, revoke


@pytest.fixture(autouse=True)
def no_orthanc(monkeypatch):
    """Roles are assigned in test_training_data; here the studies have theirs already."""
    from mlops import training_data

    monkeypatch.setattr(training_data, "patient_ids", lambda: {})


@pytest.fixture
def enough_corrections(settings, study):
    from segmentation.models import SegmentationResult

    settings.RETRAIN_THRESHOLD = 1
    study.training_role = "train"
    study.save()
    SegmentationResult.objects.create(
        study=study,
        status="CORRECTED",
        accepted_at=timezone.localdate(),
        accepted_path=f"{study.id}/corrected.nii.gz",
    )
    return study


def _start(client, capture):
    with capture(execute=True):
        return client.post(reverse("start-training"))


def _overview(client):
    return client.get(reverse("segmentation-overview")).json()["training"]


def _running(**fields):
    now = timezone.now()
    return TrainingRun.objects.create(
        version="1.0-r1", status="running", started_at=now, heartbeat_at=now, **fields
    )


# --- start ---


@pytest.mark.django_db
def test_start_queues_a_run_and_sends_its_task_after_commit(
    authenticated_client,
    user,
    production_model,
    enough_corrections,
    celery,
    django_capture_on_commit_callbacks,
):
    # Arrange
    send_task, _ = celery

    # Act
    response = _start(authenticated_client, django_capture_on_commit_callbacks)

    # Assert
    assert response.status_code == status.HTTP_202_ACCEPTED
    run = TrainingRun.objects.get()
    assert (run.status, run.base_version, run.requested_by) == ("queued", production_model, user)
    assert run.version == f"1.0-r{run.pk}"
    send_task.assert_called_once_with(
        "training.run", kwargs={"training_run_id": run.pk}, task_id=run.celery_task_id
    )
    assert list(run.cases.values_list("study", "role")) == [(enough_corrections.id, "train")]
    entry = AuditLog.objects.get(kind="training_started")
    assert entry.object == f"seg v{run.version}"


@pytest.mark.django_db
def test_start_without_corrections_is_refused(
    authenticated_client, settings, celery, django_capture_on_commit_callbacks
):
    # Arrange
    send_task, _ = celery
    settings.RETRAIN_THRESHOLD = 5

    # Act
    response = _start(authenticated_client, django_capture_on_commit_callbacks)

    # Assert
    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json()["code"] == "not_enough_data"
    assert "0 z 5" in response.json()["detail"]
    assert not TrainingRun.objects.exists()
    send_task.assert_not_called()


@pytest.mark.django_db
def test_start_while_a_run_is_active_is_refused(
    authenticated_client, enough_corrections, celery, django_capture_on_commit_callbacks
):
    # Arrange
    _running()

    # Act
    response = _start(authenticated_client, django_capture_on_commit_callbacks)

    # Assert
    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json()["code"] == "busy"
    assert TrainingRun.objects.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("waiting", ["new", "candidate"])
def test_start_while_a_version_waits_for_a_decision_is_refused(
    authenticated_client,
    candidate_model,
    enough_corrections,
    celery,
    django_capture_on_commit_callbacks,
    waiting,
):
    # Arrange
    candidate_model.status = waiting
    candidate_model.save()

    # Act
    response = _start(authenticated_client, django_capture_on_commit_callbacks)

    # Assert
    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json()["code"] == "candidate_waiting"
    assert not TrainingRun.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("module, version_status", [("seg", "rejected"), ("ext", "new")])
def test_start_is_allowed_when_no_segmentation_version_waits(
    authenticated_client,
    candidate_model,
    enough_corrections,
    celery,
    django_capture_on_commit_callbacks,
    module,
    version_status,
):
    # Arrange
    candidate_model.module = module
    candidate_model.status = version_status
    candidate_model.save()

    # Act
    response = _start(authenticated_client, django_capture_on_commit_callbacks)

    # Assert
    assert response.status_code == status.HTTP_202_ACCEPTED


@pytest.mark.django_db
def test_the_database_allows_one_active_run_per_module():
    # Arrange
    TrainingRun.objects.create(version="a", status="queued")

    # Act / Assert
    with pytest.raises(IntegrityError):
        TrainingRun.objects.create(version="b", status="running")


@pytest.mark.django_db
def test_finished_runs_do_not_block_a_new_one():
    TrainingRun.objects.create(version="a", status="failed")
    TrainingRun.objects.create(version="b", status="cancelled")
    TrainingRun.objects.create(version="c", status="queued")


# --- stop ---


@pytest.mark.django_db
def test_stop_cancels_the_run_and_revokes_its_task(authenticated_client, celery):
    # Arrange
    _, revoke = celery
    run = _running(celery_task_id="task-1")

    # Act
    response = authenticated_client.post(reverse("stop-training"))

    # Assert
    assert response.status_code == status.HTTP_200_OK
    run.refresh_from_db()
    assert run.status == "cancelled"
    assert run.finished_at is not None
    revoke.assert_called_once_with("task-1", terminate=True)
    assert AuditLog.objects.get(kind="training_stopped").object == "seg v1.0-r1"


@pytest.mark.django_db
def test_stop_without_a_run_is_refused(authenticated_client, celery):
    # Act
    response = authenticated_client.post(reverse("stop-training"))

    # Assert
    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json()["code"] == "no_run"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "role, expected",
    [("admin", status.HTTP_200_OK), ("radiologist", status.HTTP_403_FORBIDDEN)],
)
def test_training_is_stopped_by_roles_that_propose_models(client_as, celery, role, expected):
    # Arrange
    _running()

    # Act
    response = client_as(role).post(reverse("stop-training"))

    # Assert
    assert response.status_code == expected


# --- the worker's side and the models screen ---


@pytest.mark.django_db
def test_progress_shows_on_the_models_screen_with_an_eta(authenticated_client):
    # Arrange: 10 of 50 epochs in 2 hours -> 8 hours left
    run = TrainingRun.objects.create(version="1.0-r1")
    training_runs.begin(run.pk)
    TrainingRun.objects.filter(pk=run.pk).update(started_at=timezone.now() - timedelta(hours=2))

    # Act
    training_runs.progress(run.pk, epoch=10, epochs=50)
    training = _overview(authenticated_client)

    # Assert
    assert training["run"] == {
        "version": "1.0-r1",
        "status": "running",
        "epoch": 10,
        "epochs": 50,
        "etaHours": 8.0,
        "canStop": True,
    }
    assert training["canStart"] is False


@pytest.mark.django_db
def test_a_failed_run_shows_its_reason_and_training_can_start_again(
    authenticated_client, enough_corrections
):
    # Arrange
    run = TrainingRun.objects.create(version="1.0-r1")
    training_runs.begin(run.pk)

    # Act
    training_runs.fail(run.pk, "CUDA out of memory")
    training = _overview(authenticated_client)

    # Assert
    assert training["run"] is None
    assert training["lastFailure"]["error"] == "CUDA out of memory"
    assert training["lastFailure"]["version"] == "1.0-r1"
    assert training["canStart"] is True


@pytest.mark.django_db
def test_a_run_without_heartbeat_fails_when_the_models_screen_is_read(
    authenticated_client, settings, enough_corrections
):
    # Arrange
    settings.RETRAIN_STALE_MINUTES = 60
    long_ago = timezone.now() - timedelta(minutes=61)
    run = TrainingRun.objects.create(
        version="1.0-r1", status="running", started_at=long_ago, heartbeat_at=long_ago
    )

    # Act
    training = _overview(authenticated_client)

    # Assert
    run.refresh_from_db()
    assert run.status == "failed"
    assert "heartbeatu" in run.error
    assert training["run"] is None
    assert training["canStart"] is True


@pytest.mark.django_db
def test_a_run_with_a_recent_heartbeat_is_kept(authenticated_client):
    # Arrange
    run = _running()

    # Act
    _overview(authenticated_client)

    # Assert
    run.refresh_from_db()
    assert run.status == "running"


@pytest.mark.django_db
def test_the_worker_learns_that_its_run_was_stopped():
    # Arrange
    run = _running()
    TrainingRun.objects.filter(pk=run.pk).update(status="cancelled")

    # Act / Assert
    with pytest.raises(training_runs.RunEnded):
        training_runs.progress(run.pk, epoch=3)
    with pytest.raises(training_runs.RunEnded):
        training_runs.begin(run.pk)


@pytest.mark.django_db
def test_fail_leaves_a_cancelled_run_cancelled():
    # Arrange
    run = TrainingRun.objects.create(version="1.0-r1", status="cancelled")

    # Act
    training_runs.fail(run.pk, "killed by revoke")

    # Assert
    run.refresh_from_db()
    assert (run.status, run.error) == ("cancelled", "")


@pytest.mark.django_db
def test_finish_records_the_published_version():
    # Arrange
    run = TrainingRun.objects.create(version="1.0-r1")
    training_runs.begin(run.pk)
    published = ModelVersion.objects.create(module="seg", name="x", version="1.0-r1")

    # Act
    training_runs.finish(run.pk, published)

    # Assert
    run.refresh_from_db()
    assert (run.status, run.result_version) == ("succeeded", published)
    assert published.trained_by == run
