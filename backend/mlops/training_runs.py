"""Training runs: start, stop, progress and end of a fine-tuning (ADR 0006).

The API (start, stop, the models screen) and the training worker (begin, progress, finish, fail)
both go through this module, so the rules and the fields stay in one place.
"""

import uuid
from datetime import timedelta

from celery import current_app
from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import training_data
from .models import ModelVersion, TrainingRun

TRAIN_TASK = "training.run"

Run = TrainingRun.StatusChoices
Version = ModelVersion.StatusChoices


def threshold() -> int:
    return getattr(settings, "RETRAIN_THRESHOLD", 50)


def stale_after() -> timedelta:
    return timedelta(minutes=getattr(settings, "RETRAIN_STALE_MINUTES", 60))


class TrainingRefused(Exception):
    """Training cannot start or stop now; ``code`` for the API, the message for the person."""

    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


# ------------------------------------------------------------------ reading


def new_corrections(module: str = ModelVersion.ModuleChoices.SEG) -> int:
    """Corrections no successful run has used yet (training_data, ADR 0007)."""
    return training_data.new_corrections()


def reap_stale(module: str = ModelVersion.ModuleChoices.SEG) -> int:
    """A running run without a heartbeat for longer than RETRAIN_STALE_MINUTES -> failed.

    The worker died or lost the database; without this the run would block every next start.
    """
    now = timezone.now()
    limit = now - stale_after()
    minutes = stale_after() // timedelta(minutes=1)
    return (
        TrainingRun.objects.filter(module=module, status=Run.RUNNING)
        .exclude(heartbeat_at__gte=limit)
        .exclude(heartbeat_at__isnull=True, started_at__gte=limit)
        .update(
            status=Run.FAILED,
            finished_at=now,
            error=f"Brak heartbeatu workera przez ponad {minutes} min.",
        )
    )


def active_run(module: str = ModelVersion.ModuleChoices.SEG) -> TrainingRun | None:
    reap_stale(module)
    return TrainingRun.objects.filter(module=module, status__in=TrainingRun.ACTIVE).first()


def last_failed(module: str = ModelVersion.ModuleChoices.SEG) -> TrainingRun | None:
    """The newest finished run, if it failed: the models screen shows its reason (P2 2a)."""
    last = (
        TrainingRun.objects.filter(module=module)
        .exclude(status__in=TrainingRun.ACTIVE)
        .order_by("-created_at")
        .first()
    )
    return last if last and last.status == Run.FAILED else None


def eta_hours(run: TrainingRun) -> float | None:
    """Remaining time at the pace of the epochs so far; None before the first epoch ends."""
    if not (run.started_at and run.epoch and run.epochs):
        return None
    per_epoch = (timezone.now() - run.started_at) / run.epoch
    remaining = per_epoch * max(run.epochs - run.epoch, 0)
    return round(remaining.total_seconds() / 3600, 1)


def refusal(module: str = ModelVersion.ModuleChoices.SEG) -> TrainingRefused | None:
    """Why a run cannot start now, or None when it can."""
    running = active_run(module)
    if running is not None:
        return TrainingRefused("busy", f"Trening wersji {running.version} już trwa.")
    # a published segmentation version waits as NEW, only extraction versions are proposed
    waiting = ModelVersion.objects.filter(
        module=module, status__in=(Version.NEW, Version.CANDIDATE)
    ).first()
    if waiting is not None:
        return TrainingRefused("candidate_waiting", f"Wersja {waiting.version} czeka na decyzję.")
    count = new_corrections(module)
    if count < threshold():
        return TrainingRefused(
            "not_enough_data", f"Zebrano {count} z {threshold()} potrzebnych nowych poprawek."
        )
    return None


# ------------------------------------------------------------------ API


def _version_name(base: ModelVersion | None, run_id: int) -> str:
    return f"{base.version if base else 'seg'}-r{run_id}"


def start(user, trigger: str = TrainingRun.TriggerChoices.MANUAL) -> TrainingRun:
    """A queued run with its frozen set of cases (ADR 0007), and its task, sent once the
    transaction commits.

    TrainingRefused when refusal() says so, when another start got in first (the database
    allows one active run per module), or when no case ends up in training (e.g. every new
    correction went to the test set); then no role and no case is kept either.
    """
    module = ModelVersion.ModuleChoices.SEG
    refused = refusal(module)
    if refused is not None:
        raise refused
    base = ModelVersion.objects.filter(module=module, status=Version.PRODUCTION).first()
    patients = training_data.patient_ids()  # Orthanc, before the transaction
    try:
        with transaction.atomic():
            run = TrainingRun.objects.create(
                module=module,
                base_version=base,
                trigger=trigger,
                requested_by=user,
                celery_task_id=str(uuid.uuid4()),
                version="",
            )
            run.version = _version_name(base, run.pk)
            run.save(update_fields=["version"])
            if training_data.freeze(run, patients)["train"] == 0:
                raise TrainingRefused(
                    "not_enough_data", "Żadne badanie nie trafiło do zbioru treningowego."
                )
    except IntegrityError as error:
        raise TrainingRefused("busy", "Inny trening właśnie wystartował.") from error

    transaction.on_commit(
        lambda: current_app.send_task(
            TRAIN_TASK, kwargs={"training_run_id": run.pk}, task_id=run.celery_task_id
        )
    )
    return run


def stop(module: str = ModelVersion.ModuleChoices.SEG) -> TrainingRun:
    """Cancel the active run and its task; TrainingRefused("no_run") when nothing runs."""
    run = active_run(module)
    if run is None:
        raise TrainingRefused("no_run", "Żaden trening nie trwa.")
    updated = TrainingRun.objects.filter(pk=run.pk, status__in=TrainingRun.ACTIVE).update(
        status=Run.CANCELLED, finished_at=timezone.now()
    )
    if not updated:  # it ended between the read and the update
        raise TrainingRefused("no_run", "Trening właśnie się zakończył.")
    if run.celery_task_id:
        current_app.control.revoke(run.celery_task_id, terminate=True)
    run.refresh_from_db()
    return run


# ------------------------------------------------------------------ worker


class RunEnded(Exception):
    """The run is no longer active (stopped, or reaped): the worker should stop training."""


def _update_active(run_id: int, **fields) -> None:
    if not TrainingRun.objects.filter(pk=run_id, status__in=TrainingRun.ACTIVE).update(**fields):
        raise RunEnded(f"Training run {run_id} is not active any more")


def begin(run_id: int) -> TrainingRun:
    """queued -> running; RunEnded when it was cancelled while waiting in the queue."""
    now = timezone.now()
    _update_active(run_id, status=Run.RUNNING, started_at=now, heartbeat_at=now)
    return TrainingRun.objects.get(pk=run_id)


def progress(run_id: int, epoch: int | None = None, epochs: int | None = None) -> None:
    """Heartbeat, and the epoch when there is one; RunEnded when the run was stopped."""
    fields = {"heartbeat_at": timezone.now()}
    if epoch is not None:
        fields["epoch"] = epoch
    if epochs is not None:
        fields["epochs"] = epochs
    _update_active(run_id, **fields)


def finish(run_id: int, result_version: ModelVersion) -> None:
    _update_active(
        run_id, status=Run.SUCCEEDED, finished_at=timezone.now(), result_version=result_version
    )


def fail(run_id: int, error: str) -> None:
    """running -> failed with the reason; a run that already ended stays as it is."""
    TrainingRun.objects.filter(pk=run_id, status__in=TrainingRun.ACTIVE).update(
        status=Run.FAILED, finished_at=timezone.now(), error=error[:2000]
    )
