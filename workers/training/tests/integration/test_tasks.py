"""training.run with the database (ADR 0006)."""

import pytest


def _run(status="queued"):
    from mlops.models import TrainingRun

    return TrainingRun.objects.create(version="502-v1-r1", status=status)


@pytest.mark.django_db
def test_a_queued_run_ends_failed_with_the_reason_until_fine_tuning_exists():
    # Arrange
    from workers.training import tasks

    run = _run()

    # Act
    tasks.run(run.pk)

    # Assert
    run.refresh_from_db()
    assert run.status == "failed"
    assert "nie jest jeszcze zaimplementowane" in run.error
    assert run.started_at and run.finished_at


@pytest.mark.django_db
def test_a_run_cancelled_in_the_queue_is_not_started():
    # Arrange
    from workers.training import tasks

    run = _run(status="cancelled")

    # Act
    tasks.run(run.pk)

    # Assert
    run.refresh_from_db()
    assert run.status == "cancelled"
    assert run.started_at is None
