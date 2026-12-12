from datetime import timedelta

from audit.utils import record_audit
from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q
from django.db.models.functions import TruncWeek
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from extraction.models import ExtractionResult, SourceChoices
from extraction.models import StatusChoices as ExtStatus
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response
from review.views import REPORT_FIELDS, _as_fields
from segmentation.models import SegmentationResult
from segmentation.models import StatusChoices as SegStatus
from users.permissions import require_permission

from . import training_data, training_runs
from .decisions import UNDECIDED, another_in_use, wrong_status
from .extraction_versions import few_shot_report_ids
from .models import AnotherVersionInUse, ModelVersion, ModuleUsagePeriod, TrainingCase

VERIFIED = (SegStatus.APPROVED, SegStatus.CORRECTED)
# the nightly window of retraining; the threshold is in training_runs
RETRAIN_HOUR = getattr(settings, "RETRAIN_HOUR", 2)
WEEKS = 8

FIELD_LABELS = {
    "birads": "BI-RADS",
    "location": "Lokalizacja",
    "size": "Wymiar",
    "shape": "Kształt",
    "margin": "Brzegi",
    "curve": "Krzywa",
}


def _iso(value):
    return value.strftime("%Y-%m-%d") if value else None


def _person(user):
    if not user:
        return None

    return {
        "login": user.get_username(),
        "name": _full_name(user),
    }


def _full_name(user):
    if not user:
        return None
    return f"{user.first_name} {user.last_name}".strip() or user.username


def _in_use_since(model):
    """Start of the open usage period of a version, None when it is not in use."""
    period = model.periods.filter(ended_at__isnull=True).order_by("-started_at").first()
    return period.started_at if period else None


def _corrected_share(queryset):
    """Share of CORRECTED among verified segmentations, None when nothing is verified yet."""
    agg = queryset.filter(status__in=VERIFIED).aggregate(
        total=Count("id"), corrected=Count("id", filter=Q(status=SegStatus.CORRECTED))
    )
    return round(agg["corrected"] / agg["total"], 2) if agg["total"] else None


def _weekly_corrected(db_versions):
    since = timezone.localdate() - timedelta(weeks=WEEKS)
    rows = (
        SegmentationResult.objects.filter(status__in=VERIFIED, accepted_at__gte=since)
        .annotate(week=TruncWeek("accepted_at"))
        .values("week")
        .annotate(total=Count("id"), corrected=Count("id", filter=Q(status=SegStatus.CORRECTED)))
        .order_by("week")
    )

    # the week in which a version went to production, so the chart can mark it
    activations = {}
    periods = ModuleUsagePeriod.objects.filter(
        module_version__in=db_versions, started_at__date__gte=since
    ).select_related("module_version")
    for period in periods:
        day = timezone.localtime(period.started_at).date()
        activations[day - timedelta(days=day.weekday())] = str(period.module_version.version)

    result = []
    for row in rows:
        item = {"week": _iso(row["week"]), "share": round(row["corrected"] / row["total"], 2)}
        if row["week"] in activations:
            item["versionChange"] = activations[row["week"]]
        result.append(item)
    return result


def _next_retraining():
    """Corrections collected since the newest version was created, and the next nightly window."""
    now = timezone.localtime()
    window = now.replace(hour=RETRAIN_HOUR, minute=0, second=0, microsecond=0)
    if window <= now:
        window += timedelta(days=1)

    return {
        "corrections": training_runs.new_corrections(),
        "threshold": training_runs.threshold(),
        "window": window.strftime("%Y-%m-%dT%H:%M"),
    }


@api_view(["GET"])
@require_permission(["viewModels"])
def segmentation_overview(request):
    db_versions = (
        ModelVersion.objects.filter(module=ModelVersion.ModuleChoices.SEG)
        .select_related("decided_by", "proposed_by", "trained_by")
        .prefetch_related("periods")
        .annotate(
            cases_trained_on=Count(
                "trained_by__cases",
                filter=Q(
                    trained_by__cases__role=TrainingCase.RoleChoices.TRAIN,
                    trained_by__cases__excluded_reason="",
                ),
            )
        )
        .order_by("-created_at")
    )

    prod_model = db_versions.filter(status=ModelVersion.StatusChoices.PRODUCTION).first()

    # the archived version that was in use last
    last_ended = (
        ModuleUsagePeriod.objects.filter(
            module_version__module=ModelVersion.ModuleChoices.SEG,
            module_version__status=ModelVersion.StatusChoices.ARCHIVED,
            ended_at__isnull=False,
        )
        .select_related("module_version")
        .order_by("-ended_at")
        .first()
    )
    previous_model = last_ended.module_version if last_ended else None

    # Dane aktualnej wersji produkcyjnej.
    in_use = None

    if prod_model:
        production_results = SegmentationResult.objects.filter(model=prod_model)

        rejected_count = production_results.filter(status=SegStatus.REJECTED).count()

        in_use = {
            "version": prod_model.version,
            "since": _iso(_in_use_since(prod_model)),
            "approvedBy": _person(prod_model.decided_by),
            "studies": (production_results.values("study_id").distinct().count()),
            "rejected": (
                [{"reason": "rejected", "count": rejected_count}] if rejected_count else []
            ),
            # Nie mamy metryk Dice dla poszczególnych badań.
            "weakest": None,
        }

    # Dane potrzebne do określenia, czy można rozpocząć trening.
    retraining = _next_retraining()
    run = training_runs.active_run()  # also fails a run that stopped giving heartbeats
    failed = training_runs.last_failed()

    training_data = {
        "corrections": retraining["corrections"],
        "threshold": retraining["threshold"],
        "window": retraining["window"],
        "canStart": training_runs.refusal() is None,
        "run": run
        and {
            "version": run.version,
            "status": run.status,
            "epoch": run.epoch,
            "epochs": run.epochs,
            "etaHours": training_runs.eta_hours(run),
            "canStop": True,
        },
        # P2 2a: why the last run failed, until the next one starts
        "lastFailure": failed
        and {
            "version": failed.version,
            "at": _iso(failed.finished_at),
            "error": failed.error,
        },
    }

    # Mapowanie statusów bazy na statusy oczekiwane przez frontend.
    def map_version_status(model):
        if model.status == ModelVersion.StatusChoices.PRODUCTION:
            return "in_use"

        if model.status == ModelVersion.StatusChoices.ARCHIVED:
            return "retired"

        if model.status == ModelVersion.StatusChoices.REJECTED:
            return "rejected"

        if model.status == ModelVersion.StatusChoices.TRAINING:
            return "training"

        if model.status == ModelVersion.StatusChoices.CANDIDATE:
            return "proposed"

        return "new"

    # Historia wersji modeli.
    versions_data = []

    for model_version in db_versions:
        model_results = SegmentationResult.objects.filter(model=model_version)
        # None for a version trained outside the application, e.g. the base model
        trained_by = getattr(model_version, "trained_by", None)

        metrics = None
        measured = model_version.metrics or {}

        if measured.get("dice") is not None or measured.get("hd95") is not None:
            metrics = {
                "set": model_version.dataset or None,
                "cases": model_version.metrics_cases,
                "dice": measured.get("dice"),
                "iou": measured.get("iou"),
                "hd95": measured.get("hd95"),
                "diceSmall": measured.get("dice_small"),
                "volumeErrorPct": measured.get("volume_error_pct"),
            }

        # Liczymy zaakceptowane segmentacje dla danej wersji.
        approved_count = model_results.filter(status__in=VERIFIED).count()

        corrected_share = _corrected_share(model_results)

        unchanged_share = round(1 - corrected_share, 2) if corrected_share is not None else None

        periods = [
            {"from": _iso(period.started_at), "to": _iso(period.ended_at)}
            for period in model_version.periods.all()
        ]

        agreement = None

        if periods:
            agreement = {
                "approved": approved_count,
                "unchanged": unchanged_share,
                "dice": None,
                "iou": None,
                "volumeMl": None,
            }

        versions_data.append(
            {
                "version": model_version.version,
                "status": map_version_status(model_version),
                "trainedAt": _iso(trained_by.finished_at) if trained_by else None,
                "trainingCases": model_version.cases_trained_on if trained_by else None,
                "metrics": metrics,
                "periods": periods,
                "agreement": agreement,
                "proposedBy": _person(model_version.proposed_by),
                "decidedBy": _person(model_version.decided_by),
                "reason": model_version.reason or None,
            }
        )

    overview = {
        "inUse": in_use,
        "compareWith": (previous_model.version if previous_model else None),
        "proposal": None,
        "training": training_data,
        "versions": versions_data,
    }

    return Response(overview, status=status.HTTP_200_OK)


@api_view(["GET"])
@require_permission(["viewModels"])
def extraction_overview(request):
    prod_ext = (
        ModelVersion.objects.filter(
            module=ModelVersion.ModuleChoices.EXT,
            status=ModelVersion.StatusChoices.PRODUCTION,
        )
        .order_by("-created_at")
        .first()
    )
    # a form filled in by hand has no model answer to compare with
    extractions = ExtractionResult.objects.exclude(source=SourceChoices.MANUAL)

    if prod_ext:
        # its own few-shot examples would flatter the version
        extractions = extractions.filter(model=prod_ext).exclude(
            pk__in=few_shot_report_ids(prod_ext)
        )
    verified = extractions.filter(
        status__in=(
            ExtStatus.APPROVED,
            ExtStatus.CORRECTED,
        ),
        accepted_report__isnull=False,
    )
    failed = extractions.filter(
        status=ExtStatus.FAILED,
    )
    corrected = extractions.filter(
        status=ExtStatus.CORRECTED,
        accepted_report__isnull=False,
    )

    totals = dict.fromkeys(REPORT_FIELDS, 0)
    changed = dict.fromkeys(REPORT_FIELDS, 0)
    for extraction in verified.only(
        "accepted_report",
        "generated_report",
    ).iterator():
        accepted = _as_fields(extraction.accepted_report)
        generated = _as_fields(extraction.generated_report)

        for key, value in accepted.items():
            if key not in generated:
                continue

            totals[key] += 1

            if value != generated[key]:
                changed[key] += 1

    verified_count = verified.count()
    ext_versions = (
        ModelVersion.objects.filter(module=ModelVersion.ModuleChoices.EXT)
        .select_related("proposed_by", "decided_by")
        .prefetch_related("periods")
        .order_by("-created_at")
    )
    models_data = [
        {
            "version": model.version,
            "status": model.status,
            "createdAt": _iso(model.created_at),
            # start of the last period the version was in use
            "activatedAt": _iso(max((p.started_at for p in model.periods.all()), default=None)),
            # what the version consists of (docs/database.md)
            "llmModel": model.llm_model,
            "promptVersion": model.prompt_version,
            "structuredOutput": model.structured_output,
            "fewShot": len(model.few_shot_examples),
            "editable": model.editable,
            "periods": [
                {"from": _iso(p.started_at), "to": _iso(p.ended_at)} for p in model.periods.all()
            ],
            "f1": model.metrics.get("f1"),
            "proposedBy": _person(model.proposed_by),
            "proposedAt": _iso(model.proposed_at),
            "decidedBy": _person(model.decided_by),
            "reason": model.reason or None,
            "restore": model.restore,
        }
        for model in ext_versions
    ]
    overview = {
        "version": prod_ext.version if prod_ext else None,
        "llmModel": prod_ext.llm_model if prod_ext else None,
        "approvedBy": _person(prod_ext.decided_by) if prod_ext else None,
        "models": models_data,
        "fewShots": [],
        "since": _iso(_in_use_since(prod_ext)) if prod_ext else None,
        "examplePool": verified_count,
        "verifiedDescriptions": verified_count,
        "failedDescriptions": failed.count(),
        "correctedDescriptions": corrected.count(),
        "fields": [
            {
                "field": FIELD_LABELS[key],
                "f1": None,
                "correctedShare": (round(changed[key] / totals[key], 2) if totals[key] else None),
            }
            for key in REPORT_FIELDS
        ],
    }

    return Response(overview, status=status.HTTP_200_OK)


def _segmentation_version(version, versions=ModelVersion.objects):
    """These endpoints act on segmentation; extraction can have the same version number."""
    return get_object_or_404(versions, module=ModelVersion.ModuleChoices.SEG, version=version)


def _locked_version(version):
    """For a decision: a second one on the same version waits and sees the status of the first."""
    return _segmentation_version(version, ModelVersion.objects.select_for_update())


@api_view(["GET"])
@require_permission(["viewModels"])
def version_gate(request, version):
    """The quality gate of a segmentation version (ADR 0009): its checks, or null when none was
    computed (a version published by hand, or a run without a gate set)."""
    # JsonResponse: DRF renders None as an empty body, the frontend expects null
    return JsonResponse(_segmentation_version(version).gate, safe=False)


@api_view(["POST"])
@require_permission(["manageModels"])
def promote_model(request, version):
    with transaction.atomic():
        model_ver = _locked_version(version)
        refused = wrong_status(model_ver, UNDECIDED)
        if refused:
            return refused
        try:
            model_ver.put_in_use(request.user, reason=request.data.get("reason", ""))
        except AnotherVersionInUse:
            return another_in_use()

    dice = model_ver.metrics.get("dice")
    record_audit(
        request,
        kind="model_promoted",
        object=str(model_ver.version),
        detail=f"Dice: {dice}" if dice else None,
    )
    return Response(version, status=status.HTTP_200_OK)


@api_view(["POST"])
@require_permission(["manageModels"])
def reject_model(request, version):
    reason = request.data.get("reason", "")
    with transaction.atomic():
        model_ver = _locked_version(version)
        # the version in use is replaced by promoting another one, never rejected
        refused = wrong_status(model_ver, UNDECIDED)
        if refused:
            return refused

        model_ver.status = ModelVersion.StatusChoices.REJECTED
        model_ver.decided_by = request.user
        model_ver.reason = reason
        model_ver.save()

    record_audit(
        request,
        kind="model_rejected",
        object=str(model_ver.version),
        detail=reason or "Odrzucono manualnie",
    )

    return Response(version, status=status.HTTP_200_OK)


@api_view(["POST"])
@require_permission(["manageModels"])
def rollback_model(request, version):
    with transaction.atomic():
        target_model = _locked_version(version)
        refused = wrong_status(target_model, (ModelVersion.StatusChoices.ARCHIVED,))
        if refused:
            return refused
        try:
            target_model.put_in_use(request.user, reason=request.data.get("reason", ""))
        except AnotherVersionInUse:
            return another_in_use()

    record_audit(
        request,
        kind="model_rolled_back",
        object=str(target_model.version),
        detail="Przywrócono starszą wersję produkcyjną",
    )

    return Response(version, status=status.HTTP_200_OK)


@api_view(["POST"])
@require_permission(["proposeModels"])
def start_training(request):
    """A queued run of the segmentation model (ADR 0006); 409 with a code when it cannot start."""
    try:
        run = training_runs.start(request.user)
    except training_runs.TrainingRefused as refused:
        return Response(
            {"code": refused.code, "detail": refused.detail}, status=status.HTTP_409_CONFLICT
        )
    record_audit(
        request,
        kind="training_started",
        object=f"seg v{run.version}",
        detail=f"Trening od wersji {run.base_version.version if run.base_version else '—'}",
    )
    return Response(
        {"run": run.pk, "version": run.version, "status": run.status},
        status=status.HTTP_202_ACCEPTED,
    )


@api_view(["POST"])
@require_permission(["proposeModels"])
def stop_training(request):
    """Cancel the running training and its task; 409 when nothing runs."""
    try:
        run = training_runs.stop()
    except training_runs.TrainingRefused as refused:
        return Response(
            {"code": refused.code, "detail": refused.detail}, status=status.HTTP_409_CONFLICT
        )
    record_audit(request, kind="training_stopped", object=f"seg v{run.version}")
    return Response({"run": run.pk, "status": run.status}, status=status.HTTP_200_OK)


@api_view(["POST"])
@require_permission(["proposeModels"])
def exclude_study(request, study_id):
    """Take a study out of retraining for good (ADR 0007); study_id is the Orthanc id.

    Body {"reason": "..."}, required: it goes to the audit log. 409 when already excluded.
    """
    from patients.models import Study

    study = get_object_or_404(Study, orthanc_path=study_id)
    reason = str(request.data.get("reason") or "").strip()
    if not reason:
        return Response(
            {"code": "reason_required", "detail": "Podaj powód wyłączenia badania."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        training_data.exclude(study, request, reason)
    except training_data.AlreadyExcluded:
        return Response(
            {"code": "already_excluded", "detail": "Badanie jest już wyłączone z treningu."},
            status=status.HTTP_409_CONFLICT,
        )
    return Response({"study": study.orthanc_path, "trainingRole": study.training_role})
