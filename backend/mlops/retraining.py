"""When a new segmentation version is trained, and on what (docs/active-learning.md).

The nightly check (training.check) and the "start training" button go through ``start``, so both
obey the same rules: enough new corrections, nothing training or waiting for a decision, no
failed run in the last hours. ``start`` freezes the data in TrainingCase rows and queues
training.run; the worker does the rest and ends with a CANDIDATE (or a REJECTED with the reason).
"""

import hashlib
import re
import uuid
from datetime import datetime, timedelta

from audit.utils import record_audit
from celery import current_app
from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone
from segmentation.models import SegmentationResult
from segmentation.models import StatusChoices as SegStatus

from .models import ModelVersion, TrainingCase

TRAIN_TASK = "training.run"
VERSION_NAME = "dce3-al"
# pg_advisory_xact_lock key: one start at a time, also when no version row exists yet to lock
_LOCK_KEY = 0x5E6A1


def _setting(name: str, default):
    return getattr(settings, name, default)


def threshold() -> int:
    return _setting("RETRAIN_THRESHOLD", 100)


class TrainingRefused(Exception):
    """Training cannot start now; ``code`` for the API, the message for the person."""

    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def role(study_id: int) -> str:
    """Train or holdout, from the study alone, so a study never changes sides between versions."""
    digest = hashlib.sha256(f"study-{study_id}".encode()).digest()
    bucket = int.from_bytes(digest[:4], "big") % 100
    holdout = bucket < _setting("RETRAIN_HOLDOUT_PCT", 20)
    return TrainingCase.RoleChoices.HOLDOUT if holdout else TrainingCase.RoleChoices.TRAIN


def verified_masks():
    """Masks a radiologist verified whose file is ready (a correction waits for its conversion)."""
    return (
        SegmentationResult.objects.filter(
            status__in=(SegStatus.APPROVED, SegStatus.CORRECTED), accepted_path__isnull=False
        )
        .exclude(accepted_path="")
        .select_related("study")
    )


def new_corrections():
    """Corrections no version has trained on or been judged by yet: the number that counts."""
    return verified_masks().filter(status=SegStatus.CORRECTED, training_uses__isnull=True)


def _busy() -> ModelVersion | None:
    return (
        ModelVersion.objects.filter(
            module=ModelVersion.ModuleChoices.SEG,
            status__in=(ModelVersion.StatusChoices.TRAINING, ModelVersion.StatusChoices.CANDIDATE),
        )
        .order_by("-created_at")
        .first()
    )


def _recent_failure() -> ModelVersion | None:
    """A run that broke (no trained_at) within RETRAIN_RETRY_HOURS: wait before the next one."""
    since = timezone.now() - timedelta(hours=_setting("RETRAIN_RETRY_HOURS", 24))
    return ModelVersion.objects.filter(
        module=ModelVersion.ModuleChoices.SEG,
        name=VERSION_NAME,
        status=ModelVersion.StatusChoices.REJECTED,
        trained_at__isnull=True,
        created_at__gte=since,
    ).first()


def refusal() -> TrainingRefused | None:
    """Why training cannot start now, or None when it can."""
    busy = _busy()
    if busy is not None:
        what = (
            "trenuje" if busy.status == ModelVersion.StatusChoices.TRAINING else "czeka na decyzję"
        )
        return TrainingRefused("busy", f"Wersja {busy.version} {what}.")
    count = new_corrections().count()
    if count < threshold():
        return TrainingRefused(
            "not_enough_data", f"Zebrano {count} z {threshold()} potrzebnych nowych poprawek."
        )
    failed = _recent_failure()
    if failed is not None:
        return TrainingRefused(
            "recent_failure",
            f"Trening wersji {failed.version} przerwał się niedawno; "
            f"następna próba po {_setting('RETRAIN_RETRY_HOURS', 24)} h.",
        )
    return None


def _production() -> ModelVersion | None:
    return ModelVersion.objects.filter(
        module=ModelVersion.ModuleChoices.SEG, status=ModelVersion.StatusChoices.PRODUCTION
    ).first()


def full_run_due(production: ModelVersion | None) -> bool:
    """Every RETRAIN_FULL_EVERY-th version is trained from scratch, so fine-tunes do not pile up."""
    if production is None:
        return True
    every = _setting("RETRAIN_FULL_EVERY", 3)
    if every <= 1:
        return True
    chain, version = 0, production
    while version is not None and version.base_version_id is not None:
        chain += 1
        version = version.base_version
    return chain + 1 >= every


def next_version(production: ModelVersion | None) -> str:
    """1.0.0 → 1.1.0; a free number when that one is taken (a rejected run keeps its number)."""
    taken = set(
        ModelVersion.objects.filter(module=ModelVersion.ModuleChoices.SEG).values_list(
            "version", flat=True
        )
    )
    match = re.fullmatch(r"(\d+)\.(\d+)(?:\.\d+)?", production.version if production else "")
    major, minor = (int(match[1]), int(match[2])) if match else (1, 0)
    while True:
        minor += 1
        candidate = f"{major}.{minor}.0"
        if candidate not in taken:
            return candidate


def start(request=None) -> ModelVersion:
    """Freeze the data, create the TRAINING version and queue training.run after the commit.

    ``request`` is None for the nightly check; the audit entry then has no user.
    Raises TrainingRefused when ``refusal`` says so.
    """
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [_LOCK_KEY])
        refused = refusal()
        if refused is not None:
            raise refused

        production = _production()
        full = full_run_due(production)
        masks = list(verified_masks())
        cases = [
            TrainingCase(
                segmentation=mask,
                role=role(mask.study_id),
                label_path=mask.accepted_path,
                corrected=mask.status == SegStatus.CORRECTED,
            )
            for mask in masks
        ]
        new = new_corrections().count()
        task_id = str(uuid.uuid4())
        version = ModelVersion.objects.create(
            module=ModelVersion.ModuleChoices.SEG,
            name=VERSION_NAME,
            version=next_version(production),
            status=ModelVersion.StatusChoices.TRAINING,
            base_version=None if full else production,
            proposed_by=request.user if request and request.user.is_authenticated else None,
            reason=(
                f"{'Pełny trening' if full else 'Dostrajanie'} po {new} nowych poprawkach"
                f" ({'ręcznie' if request else 'automatycznie'})"
            ),
            training_cases=sum(c.role == TrainingCase.RoleChoices.TRAIN for c in cases),
            celery_task_id=task_id,
        )
        for case in cases:
            case.model_version = version
        TrainingCase.objects.bulk_create(cases)

        record_audit(
            request,
            kind="training_started",
            object=version.version,
            detail=version.reason,
            fallback_name=None if request else "system",
        )
        version_id = version.pk
        transaction.on_commit(
            lambda: current_app.send_task(
                TRAIN_TASK, kwargs={"version_id": version_id}, task_id=task_id
            )
        )
    return version


def reap_stale() -> list[str]:
    """End TRAINING runs whose worker stopped reporting (killed, restarted), so the loop goes on.

    The worker writes ``training_progress["at"]`` at every stage and epoch; an epoch lasts
    minutes, so RETRAIN_STALE_HOURS of silence means the run is gone.
    """
    limit = timezone.now() - timedelta(hours=_setting("RETRAIN_STALE_HOURS", 12))
    ended = []
    for version in ModelVersion.objects.filter(
        module=ModelVersion.ModuleChoices.SEG, status=ModelVersion.StatusChoices.TRAINING
    ):
        at = (version.training_progress or {}).get("at")
        last = datetime.fromisoformat(at) if at else version.created_at
        if last < limit:
            broke(version, "worker przestał raportować postęp")
            ended.append(version.version)
    return ended


def maybe_start() -> ModelVersion | None:
    """The nightly check: start when allowed and RETRAIN_AUTO is on, otherwise do nothing."""
    reap_stale()
    if not _setting("RETRAIN_AUTO", True):
        return None
    try:
        return start()
    except TrainingRefused:
        return None


def broke(version: ModelVersion, reason: str) -> None:
    """A run that could not finish: its data goes back to the pool for the next attempt."""
    with transaction.atomic():
        version.training_set.all().delete()
        version.status = ModelVersion.StatusChoices.REJECTED
        version.reason = f"Trening przerwany: {reason}"[:2000]
        version.trained_at = None
        version.training_progress = {}
        version.save(update_fields=["status", "reason", "trained_at", "training_progress"])
