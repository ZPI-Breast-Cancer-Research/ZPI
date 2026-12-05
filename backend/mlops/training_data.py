"""What a training run trains and is tested on (ADR 0007).

    a verified mask --(first run after it)--> Study.training_role: train | test (by patient)
    start of a run  --> TrainingCase rows: the frozen set of that run

A study's role is decided once and never changes, except to EXCLUDED, which is final. The
studies of one patient share the role, so an earlier study cannot train a model that is then
tested on a later one. The patient is Orthanc's PatientID, read when roles are assigned and
never stored.
"""

import hashlib
import logging

from audit.models import AuditKind
from audit.utils import record_audit
from django.conf import settings
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from patients.errors import OrthancUnavailable
from patients.models import Study
from patients.orthanc_client import OrthancClient
from segmentation.models import SegmentationResult
from segmentation.models import StatusChoices as SegStatus

from .models import TrainingCase, TrainingRun

logger = logging.getLogger(__name__)

Role = Study.TrainingRole
VERIFIED = (SegStatus.APPROVED, SegStatus.CORRECTED)


def holdout_pct() -> int:
    return getattr(settings, "RETRAIN_HOLDOUT_PCT", 20)


def holdout_bucket(patient: str) -> int:
    """0-99 from the patient alone; below holdout_pct() -> test."""
    return int(hashlib.sha256(patient.encode()).hexdigest()[:8], 16) % 100


def patient_ids() -> dict[str, str]:
    """Orthanc study id -> PatientID; {} when Orthanc does not answer (no role is assigned)."""
    try:
        studies = OrthancClient().list_studies()
    except OrthancUnavailable as error:  # includes OrthancUnauthorized
        logger.warning("No training roles assigned, Orthanc is unavailable: %s", error)
        return {}
    return {s["orthanc_id"]: s.get("patient_id") or "" for s in studies if s.get("orthanc_id")}


def _usable_masks():
    """Verified masks whose file is there (a correction being saved has no accepted_path yet)."""
    return (
        SegmentationResult.objects.filter(status__in=VERIFIED)
        .exclude(accepted_path__isnull=True)
        .exclude(accepted_path="")
    )


def candidates():
    """Masks a run may use: verified, file ready, study not excluded."""
    return (
        _usable_masks()
        .exclude(study__training_role=Role.EXCLUDED)
        .select_related("study")
        .order_by("study_id")
    )


def _patient_key(study: Study, patients: dict[str, str]) -> str | None:
    """The patient, or the study itself when Orthanc has no PatientID for it; None when Orthanc
    did not list the study (it waits for the next run)."""
    if study.orthanc_path not in patients:
        return None
    return patients[study.orthanc_path] or f"study:{study.orthanc_path}"


def assign_roles(studies: list[Study], patients: dict[str, str]) -> None:
    """Give a role to the studies that have none: the role of the patient's other studies, else
    test or train by holdout_bucket. Studies Orthanc did not list stay without a role."""
    if not any(study.training_role is None for study in studies):
        return
    known: dict[str, str] = {}
    for orthanc_id, role in Study.objects.filter(
        training_role__in=(Role.TRAIN, Role.TEST), orthanc_path__in=list(patients)
    ).values_list("orthanc_path", "training_role"):
        known.setdefault(patients[orthanc_id] or f"study:{orthanc_id}", role)

    assigned = []
    for study in studies:
        if study.training_role is not None:
            continue
        patient = _patient_key(study, patients)
        if patient is None:
            continue
        if patient not in known:
            known[patient] = Role.TEST if holdout_bucket(patient) < holdout_pct() else Role.TRAIN
        study.training_role = known[patient]
        assigned.append(study)
    Study.objects.bulk_update(assigned, ["training_role"])


def freeze(run: TrainingRun, patients: dict[str, str]) -> dict[str, int]:
    """Assign the missing roles and store the run's cases; {"train": n, "test": m}.

    Call inside the transaction that creates the run, so a refused start leaves no roles.
    """
    masks = list(candidates())
    assign_roles([mask.study for mask in masks], patients)
    cases = [
        TrainingCase(
            run=run,
            study=mask.study,
            role=mask.study.training_role,
            mask_status=mask.status,
            accepted_path=mask.accepted_path,
        )
        for mask in masks
        if mask.study.training_role in (Role.TRAIN, Role.TEST)
    ]
    TrainingCase.objects.bulk_create(cases)
    return {
        "train": sum(case.role == Role.TRAIN for case in cases),
        "test": sum(case.role == Role.TEST for case in cases),
    }


def new_corrections() -> int:
    """Corrections no successful run has trained on yet: the number the start threshold counts.

    Test studies never count. A failed or stopped run does not use them up, so it can be
    retried right away (P2 2a).
    """
    used = TrainingCase.objects.filter(
        study=OuterRef("study"), run__status=TrainingRun.StatusChoices.SUCCEEDED
    )
    return (
        _usable_masks()
        .filter(status=SegStatus.CORRECTED)
        .filter(Q(study__training_role=Role.TRAIN) | Q(study__training_role__isnull=True))
        .exclude(Exists(used))
        .count()
    )


class AlreadyExcluded(Exception):
    pass


def exclude(study: Study, request, reason: str) -> None:
    """Take a study out of retraining for good, with an audit entry; AlreadyExcluded if it is."""
    with transaction.atomic():
        updated = (
            Study.objects.filter(pk=study.pk)
            .exclude(training_role=Role.EXCLUDED)
            .update(training_role=Role.EXCLUDED)
        )
        if not updated:
            raise AlreadyExcluded(f"Study {study.pk} is already excluded")
        record_audit(
            request,
            kind=AuditKind.STUDY_EXCLUDED,
            object=f"Badanie {str(study.pk).zfill(4)}",
            detail=reason,
        )
    study.training_role = Role.EXCLUDED
