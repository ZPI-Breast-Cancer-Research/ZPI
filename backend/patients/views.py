import io
import logging
import zipfile
import zlib
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pydicom
from audit.utils import record_audit
from celery import current_app
from common.errors import StorageError
from common.storage import BUCKET_MASKS, BUCKET_REPORTS, delete_object, delete_prefix, put_bytes
from common.uploads import (
    ARCHIVE_MAX_BYTES,
    ARCHIVE_MAX_MEMBERS,
    ARCHIVE_MAX_UNPACKED_BYTES,
    MB,
    REPORT_MAX_BYTES,
    report_content_ok,
    too_large,
)
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from extraction.models import ExtractionResult, SourceChoices
from extraction.models import StatusChoices as ExtractionStatus
from extraction.processing import (
    BUSY,
    VERIFIED,
    has_verified_report,
    is_closed,
    may_process,
    start_processing,
)
from pydicom.errors import InvalidDicomError
from rest_framework import status
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from review.summary import verified_birads, verified_measurements
from segmentation.models import SegmentationResult
from segmentation.models import StatusChoices as SegmentationStatus
from users.permissions import require_permission

from .errors import OrthancUnavailable
from .models import Study
from .orthanc_client import OrthancClient

logger = logging.getLogger(__name__)

# The list and the dashboard both ask Orthanc for the same thing; a few seconds of cache is enough.
STUDIES_CACHE_KEY = "orthanc:studies"
STUDIES_CACHE_TTL = 5

# What the extraction worker can read (workers/extraction/documents.py); the same list as the
# file picker in the frontend (AttachReport.tsx).
REPORT_SUFFIXES = (".txt", ".jpg", ".jpeg", ".png")


# ---------------------------------------------------------------- helpers


def _orthanc_studies() -> list[dict]:
    studies = cache.get(STUDIES_CACHE_KEY)
    if studies is None:
        studies = OrthancClient().list_studies()
        cache.set(STUDIES_CACHE_KEY, studies, STUDIES_CACHE_TTL)
    return studies


def _orthanc_error_response(exc: OrthancUnavailable) -> Response:
    """The code and the text come from the error itself (patients/errors.py)."""
    return Response(exc.payload(), status=exc.status_code)


def _load_state(orthanc_studies: list[dict]):
    """Three queries in total, no matter how many studies there are.

    When a study has several reports: the one assigned last.
    """
    ids = [s.get("orthanc_id") for s in orthanc_studies]
    db_studies = {s.orthanc_path: s for s in Study.objects.filter(orthanc_path__in=ids)}
    study_ids = [s.id for s in db_studies.values()]
    extractions = {
        e.study_id: e
        for e in ExtractionResult.objects.filter(study_id__in=study_ids).oldest_assigned_first()
    }
    segmentations = {
        s.study_id: s for s in SegmentationResult.objects.filter(study_id__in=study_ids)
    }
    return db_studies, extractions, segmentations


def _iso_date(value):
    """DICOM YYYYMMDD -> ISO date, or None when the date is unknown."""
    return f"{value[:4]}-{value[4:6]}-{value[6:8]}" if value and len(value) == 8 else None


def _pick_uncertainty(segmentation, extraction):
    # the same rule as the review queue: a finished mask without uncertainty is unknown
    if (
        segmentation is not None
        and segmentation.status == SegmentationStatus.COMPLETED
        and segmentation.uncertainty is None
    ):
        return None
    if segmentation is not None and segmentation.uncertainty is not None:
        return segmentation.uncertainty
    if extraction is not None and extraction.uncertainty is not None:
        return extraction.uncertainty
    return None


def _check_archive(archive) -> Response | None:
    """Returns an error response, or None when the archive holds exactly one DICOM study.

    ``archive`` is the uploaded file (read in parts, rewound afterwards) or bytes.
    """
    if isinstance(archive, bytes):
        archive = io.BytesIO(archive)
    try:
        return _check_zip(archive)
    finally:
        archive.seek(0)


def _check_zip(archive) -> Response | None:
    if not zipfile.is_zipfile(archive):
        return Response(
            {"detail": "Not correct ZIP file archive."}, status=status.HTTP_400_BAD_REQUEST
        )

    try:
        with zipfile.ZipFile(archive) as zf:
            members = zf.infolist()
            # the sizes in the ZIP's directory bound what can be read (zipfile stops there)
            if (
                len(members) > ARCHIVE_MAX_MEMBERS
                or sum(m.file_size for m in members) > ARCHIVE_MAX_UNPACKED_BYTES
            ):
                return Response(
                    {
                        "code": "archive_too_large",
                        "detail": (
                            f"Archiwum po rozpakowaniu jest za duże (najwyżej "
                            f"{ARCHIVE_MAX_MEMBERS} plików i "
                            f"{ARCHIVE_MAX_UNPACKED_BYTES // MB // 1024} GB)."
                        ),
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            names = [
                n
                for n in zf.namelist()
                if not n.startswith("__MACOSX")
                and not n.endswith(".DS_Store")
                and not n.endswith("/")
            ]
            if not names:
                return Response(
                    {"detail": "No files in archive."}, status=status.HTTP_400_BAD_REQUEST
                )

            study_uids: set[str] = set()
            for name in names:
                try:
                    # no specific_tags: on a member of an uncompressed (stored) ZIP it reads nothing
                    with zf.open(name) as dicom_file:
                        ds = pydicom.dcmread(dicom_file, stop_before_pixels=True)
                    if hasattr(ds, "StudyInstanceUID"):
                        study_uids.add(str(ds.StudyInstanceUID))
                except (InvalidDicomError, EOFError, ValueError):
                    continue  # not a DICOM file (e.g. a README) or a cut-off one: skipped
                if len(study_uids) > 1:
                    break  # no need to read the rest

            if not study_uids:
                return Response(
                    {"detail": "No valid DICOM metadata found in archive files."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if len(study_uids) > 1:
                return Response(
                    {
                        "code": "multiple_studies_error",
                        "detail": (
                            "The ZIP archive contains files from multiple different studies "
                            "(different StudyInstanceUID). Please upload one study per archive."
                        ),
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
    except (zipfile.BadZipFile, zlib.error):  # zlib: a member that cannot be decompressed
        return Response({"detail": "ZIP archive is damaged."}, status=status.HTTP_400_BAD_REQUEST)
    return None


def _verified_stats():
    """Verified cases for today and for each of the last 7 days (one query)."""
    today = timezone.localdate()
    week_start = today - timedelta(days=6)

    rows = (
        SegmentationResult.objects.filter(
            accepted_at__range=(week_start, today), status__in=["APPROVED", "CORRECTED"]
        )
        .order_by()
        .values("accepted_at")
        .annotate(
            unchanged=Count("id", filter=Q(status="APPROVED")),
            corrected=Count("id", filter=Q(status="CORRECTED")),
        )
    )
    by_day = {row["accepted_at"]: row for row in rows}

    last_week = []
    for i in range(7):
        day = week_start + timedelta(days=i)
        row = by_day.get(day)
        last_week.append(
            {
                "date": day.isoformat(),
                "unchanged": row["unchanged"] if row else 0,
                "corrected": row["corrected"] if row else 0,
            }
        )

    today_row = by_day.get(today)
    verified_today = (today_row["unchanged"] + today_row["corrected"]) if today_row else 0
    return verified_today, last_week


def _orthanc_study_id(orthanc_response) -> str | None:
    item = orthanc_response
    if isinstance(item, list):
        item = item[0] if item else None
    if isinstance(item, dict):
        return item.get("ParentStudy") or item.get("ID")
    return str(item) if item else None


def _check_report_file(report_file) -> Response | None:
    """An error response for a report file the extractor cannot read, otherwise None."""
    suffix = Path(report_file.name).suffix.lower()
    if suffix not in REPORT_SUFFIXES:
        return Response(
            {
                "code": "unsupported_report_type",
                "detail": (
                    f"Nieobsługiwany typ pliku opisu; dozwolone: {', '.join(REPORT_SUFFIXES)}."
                ),
            },
            status=status.HTTP_400_BAD_REQUEST,
        )
    if report_file.size > REPORT_MAX_BYTES:
        return too_large("Plik opisu", REPORT_MAX_BYTES)
    if not report_content_ok(report_file, suffix):
        return Response(
            {
                "code": "report_content_mismatch",
                "detail": "Zawartość pliku opisu nie pasuje do jego rozszerzenia.",
            },
            status=status.HTTP_400_BAD_REQUEST,
        )
    return None


def _store_report(report_file, study, user) -> ExtractionResult:
    """Saves the file and creates the row (UPLOADED).

    A report that comes with its study is processed right away; one without a study waits until
    it is assigned or someone orders the processing.
    """
    # A uuid and the extension only: the uploaded name stays in the database (see the model).
    key = f"reports/{uuid4().hex}/report{Path(report_file.name).suffix.lower()}"
    put_bytes(report_file.read(), "reports", key, report_file.content_type)
    extraction = ExtractionResult.objects.create(
        study=study,
        report_path=key,
        file_name=report_file.name[:255],
        source=SourceChoices.of_file(report_file.name),
        assigned_at=timezone.now() if study else None,
    )
    if study is not None:
        start_processing(extraction, user)
    return extraction


def _new_report_refused(study) -> Response | None:
    """409 when the study takes no new report: it is closed, or its active form is verified."""
    if is_closed(study):
        return _closed_response()
    if has_verified_report(study):
        return Response(
            {
                "code": "verified",
                "detail": "Opis badania jest zweryfikowany; najpierw cofnij weryfikację.",
            },
            status=status.HTTP_409_CONFLICT,
        )
    return None


def _closed_response() -> Response:
    return Response(
        {
            "code": "closed",
            "detail": "Badanie jest zamknięte: maska i opis są zweryfikowane.",
        },
        status=status.HTTP_409_CONFLICT,
    )


# ---------------------------------------------------------------- views


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def study_list(request):
    try:
        orthanc_studies = _orthanc_studies()
    except OrthancUnavailable as exc:  # includes OrthancUnauthorized
        return _orthanc_error_response(exc)

    db_studies, extractions, segmentations = _load_state(orthanc_studies)

    response_data = []
    for o_study in orthanc_studies:
        orthanc_id = o_study.get("orthanc_id")
        db_study = db_studies.get(orthanc_id)
        if not db_study:
            continue
        extraction = extractions.get(db_study.id) if db_study else None
        segmentation = segmentations.get(db_study.id) if db_study else None
        size_mm, volume_ml = verified_measurements(segmentation)

        response_data.append(
            {
                "orthanc_id": orthanc_id,
                # the same number as in the review screens and notifications
                "number": str(db_study.id).zfill(4),
                "study_instance_uid": o_study.get("study_instance_uid"),
                "patient_id": o_study.get("patient_id"),
                "study_date": o_study.get("study_date"),
                "description": o_study.get("description"),
                "modalities": o_study.get("modalities", []),
                "series_count": o_study.get("series_count", 0),
                "viewer_url": o_study.get("viewer_url"),
                "extraction_status": extraction.status if extraction else "missing",
                "segmentation_status": segmentation.status if segmentation else "queued",
                "uncertainty": _pick_uncertainty(segmentation, extraction),
                # mask and active report verified: no new report, no new run
                "closed": bool(
                    segmentation
                    and extraction
                    and segmentation.status in VERIFIED
                    and extraction.status in VERIFIED
                ),
                # taken out of training for good (ADR 0007)
                "training_excluded": db_study.training_role == Study.TrainingRole.EXCLUDED,
                # patient history (#154): verified numbers only, else null
                "birads": verified_birads(extraction),
                "size_mm": size_mm,
                "volume_ml": volume_ml,
            }
        )
    return Response(response_data)


@api_view(["POST"])
@parser_classes([MultiPartParser, FormParser])
@require_permission("addStudies")
def study_import(request):
    """Accepts a ZIP with one DICOM study and/or a report file (.txt, .jpg, .png)."""
    archive_file = request.FILES.get("archives")
    report_file = request.FILES.get("report")

    if not archive_file and not report_file:
        return Response(
            {"detail": "No files were provided for import."}, status=status.HTTP_400_BAD_REQUEST
        )
    # before the archive goes to Orthanc, so a bad report leaves nothing behind
    if report_file and (error := _check_report_file(report_file)):
        return error

    orthanc_study_id = None

    # 1. Validate and push the DICOM archive to Orthanc (outside the DB transaction: it is slow I/O)
    if archive_file:
        if archive_file.size > ARCHIVE_MAX_BYTES:
            return too_large("Archiwum badania", ARCHIVE_MAX_BYTES)
        error = _check_archive(archive_file)
        if error:
            return error

        try:
            # the file object, not its bytes: requests streams it to Orthanc
            orthanc_study_id = _orthanc_study_id(OrthancClient().upload_dicom_zip(archive_file))
        except OrthancUnavailable as exc:
            return _orthanc_error_response(exc)

        if not orthanc_study_id:
            # no guessing "the newest study in the list": that could be somebody else's study
            logger.error("Orthanc accepted the upload but returned no study id")
            return Response(
                {"code": "orthanc_bad_response", "detail": "Orthanc did not return the study id."},
                status=status.HTTP_502_BAD_GATEWAY,
            )

    # 2. Database rows, files and tasks. A failed write of the report (StorageError) rolls the
    # rows back and is reported by common/exception_handler.py.
    with transaction.atomic():
        study = None
        if orthanc_study_id:
            study, created = Study.objects.get_or_create(orthanc_path=orthanc_study_id)
            if not created:
                return Response(
                    {"code": "study_already_exists", "detail": "To badanie jest już w systemie."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            # stored only after Orthanc accepted it, so a rejected study leaves no orphan in MinIO
            # put_bytes(archive_bytes, "studies", f"ZIP/{archive_file.name}")
            # the row exists from the start, so the study shows as queued and cannot be deleted
            # under the worker's hands
            SegmentationResult.objects.create(study=study, status=SegmentationStatus.PENDING)
            study_pk = study.id
            transaction.on_commit(
                lambda: current_app.send_task("segmentation.run", kwargs={"study_id": study_pk})
            )

        if report_file:
            # no DICOM in this request: the report stays unassigned (study=None)
            _store_report(report_file, study, request.user)

    cache.delete(STUDIES_CACHE_KEY)  # the new study should show up in the list right away

    study_num_str = f"#{study.id}" if study else "raport"
    record_audit(
        request,
        kind="study_imported",
        object=study_num_str,
        detail=f"Zaimportowano badanie z Orthanc ID: {orthanc_study_id}"
        if orthanc_study_id
        else "Zaimportowano sam raport",
    )

    return Response(
        {
            "detail": "Study and documents have been successfully imported.",
            "study_id": study.id if study else None,
            "orthanc_path": orthanc_study_id,
        },
        status=status.HTTP_201_CREATED,
    )


@api_view(["POST"])
@parser_classes([MultiPartParser, FormParser])
@require_permission("addStudies")
def attach_report_to_study(request, orthanc_id):
    """Attaches a new report file to an existing study (looked up by orthanc_path)."""
    study = get_object_or_404(Study, orthanc_path=orthanc_id)
    report_file = request.FILES.get("report")
    if not report_file:
        return Response({"detail": "No report file provided."}, status=status.HTTP_400_BAD_REQUEST)
    if error := _check_report_file(report_file):
        return error
    if refused := _new_report_refused(study):
        return refused

    with transaction.atomic():
        _store_report(report_file, study, request.user)

    record_audit(
        request,
        kind="attach_report",
        object=str(orthanc_id),
        detail="Dołączono nowy plik raportu",
    )
    return Response(
        {"detail": "Report successfully attached to the study."}, status=status.HTTP_200_OK
    )


@api_view(["POST"])
@require_permission("addStudies")
def attach_existing_report(request, orthanc_id):
    """Assigns an already uploaded, unassigned report to a study."""
    study = get_object_or_404(Study, orthanc_path=orthanc_id)
    report_id = request.data.get("report_id")
    if not report_id:
        return Response({"detail": "No report_id provided."}, status=status.HTTP_400_BAD_REQUEST)

    if refused := _new_report_refused(study):
        return refused

    with transaction.atomic():
        report = (
            ExtractionResult.objects.select_for_update()
            .filter(id=report_id, study__isnull=True)
            .first()
        )
        if report is None:
            return Response(
                {"detail": "Report not found or already assigned."},
                status=status.HTTP_404_NOT_FOUND,
            )
        report.study = study
        report.assigned_at = timezone.now()
        report.save(update_fields=["study", "assigned_at", "updated_at"])
        # assigning starts the processing of a report that has no result yet
        if report.status == ExtractionStatus.UPLOADED:
            start_processing(report, request.user)

    record_audit(
        request,
        kind="attach_report",
        object=str(orthanc_id),
        detail=f"Dołączono nowy plik raportu: {report_id}",
    )

    return Response(
        {"detail": "Existing report successfully attached to the study."}, status=status.HTTP_200_OK
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def unassigned_reports_list(request):
    response_data = []
    for item in ExtractionResult.objects.filter(study__isnull=True).order_by("-id"):
        file_name = item.display_name or "unknown"
        ext = (item.report_path or file_name).rsplit(".", 1)[-1].lower()
        kind = "scan" if ext in ("jpg", "jpeg", "png") else "text"
        created_at = item.created_at

        response_data.append(
            {
                "id": str(item.id),
                "fileName": file_name,
                "kind": kind,
                "addedAt": created_at.strftime("%Y-%m-%d") if created_at else None,
                # these reports are not on the dashboard, so a failed extraction shows only here
                "status": item.status,
                "error": item.error if item.status == ExtractionStatus.FAILED else "",
            }
        )

    return Response(response_data, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def dashboard_view(request):
    try:
        orthanc_studies = _orthanc_studies()
    except OrthancUnavailable:  # includes OrthancUnauthorized
        orthanc_studies = []

    db_studies, extractions, segmentations = _load_state(orthanc_studies)

    queue_items = []
    in_progress_items = []
    processing_count = 0
    to_review_count = 0
    missing_reports_count = 0
    failed_studies = []
    for o_study in orthanc_studies:
        db_study = db_studies.get(o_study.get("orthanc_id"))
        if not db_study:
            continue
        extraction = extractions.get(db_study.id) if db_study else None
        segmentation = segmentations.get(db_study.id) if db_study else None

        missing_reports_count += 1 if not extraction else 0

        seg_status = segmentation.status if segmentation else None
        ext_status = extraction.status if extraction else None

        uncertainty = _pick_uncertainty(segmentation, extraction)

        # the same number as in the review screens, not the position in the Orthanc list
        study_number = str(db_study.id).zfill(4)
        if ExtractionStatus.FAILED in (seg_status, ext_status):
            failed_studies.append(study_number)

        if seg_status in ("PROCESSING", "PENDING") or ext_status in ("PROCESSING", "PENDING"):
            processing_count += 1
            if len(in_progress_items) < 5:
                in_progress_items.append(
                    {
                        "studyNumber": study_number,
                        "stage": "segmentation" if seg_status == "PROCESSING" else "extraction",
                        "state": "running"
                        if "PROCESSING" in (seg_status, ext_status)
                        else "queued",
                    }
                )
        elif (seg_status == "COMPLETED" and segmentation) or (
            ext_status == "COMPLETED" and extraction
        ):
            to_review_count += 1
            queue_items.append(
                {
                    "studyId": str(db_study.id),
                    "studyNumber": study_number,
                    "patientId": o_study.get("patient_id") or "---",
                    "studyDate": _iso_date(o_study.get("study_date")),
                    "uncertainty": float(uncertainty) if uncertainty is not None else None,
                }
            )

    attention_items = [
        {"kind": "processing_error", "subject": number, "href": "/badania"}
        for number in failed_studies
    ]
    if missing_reports_count > 0:
        attention_items.append(
            {
                "kind": "missing_report",
                "subject": "",
                "count": missing_reports_count,
                "href": "/badania",
            }
        )
    verified_today, verified_last_week = _verified_stats()
    return Response(
        {
            "toReview": to_review_count or len(queue_items),
            "processing": processing_count,
            "verifiedToday": verified_today,
            "queue": queue_items,
            "attention": attention_items,
            "inProgress": in_progress_items,
            "verifiedLastWeek": verified_last_week,
        },
        status=status.HTTP_200_OK,
    )


def _busy_response(what: str) -> Response:
    return Response(
        {"code": "processing", "detail": f"{what} jest w trakcie przetwarzania; spróbuj później."},
        status=status.HTTP_409_CONFLICT,
    )


@api_view(["DELETE"])
@require_permission("addStudies")
def study_delete(request, orthanc_id):
    """Removes a study: DICOM in Orthanc, its masks in storage and its rows.

    Its reports stay, unassigned, with their files and results (docs/database.md): a wrong DICOM
    upload must not cost a correct report. Refused for a verified study (the verification has to
    be taken back first) and while a worker processes it. Orthanc and storage go first and a
    failure there leaves the rows in place, so the request can simply be repeated.
    """
    study = get_object_or_404(Study, orthanc_path=orthanc_id)
    if (
        SegmentationResult.objects.filter(study=study, status__in=VERIFIED).exists()
        or ExtractionResult.objects.filter(study=study, status__in=VERIFIED).exists()
    ):
        return Response(
            {
                "code": "verified",
                "detail": "Badanie jest zweryfikowane; najpierw cofnij weryfikację.",
            },
            status=status.HTTP_409_CONFLICT,
        )
    if (
        SegmentationResult.objects.filter(study=study, status__in=BUSY).exists()
        or ExtractionResult.objects.filter(study=study, status__in=BUSY).exists()
    ):
        return _busy_response("Badanie")

    label = f"#{str(study.id).zfill(4)}"
    try:
        OrthancClient().delete_study(study.orthanc_path)
        delete_prefix(BUCKET_MASKS, f"{study.id}/")  # model mask, probabilities, corrected masks
    except OrthancUnavailable as exc:  # includes OrthancUnauthorized
        return _orthanc_error_response(exc)
    except StorageError as exc:
        logger.error("Deleting study %s failed: %s", study.id, exc)
        return Response(
            {"code": "delete_failed", "detail": "Nie udało się usunąć badania; spróbuj ponownie."},
            status=status.HTTP_502_BAD_GATEWAY,
        )

    with transaction.atomic():
        unassigned = study.extractions.update(study=None, assigned_at=None)
        study.delete()  # the mask row goes with it (CASCADE)
    cache.delete(STUDIES_CACHE_KEY)
    detail = "Badanie usunięte z systemu"
    if unassigned:
        detail += f"; opisy bez badania: {unassigned}"
    record_audit(request, kind="study_deleted", object=label, detail=detail)
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["POST"])
@require_permission(["addStudies", "proposeModels"])
def report_process(request, report_id):
    """Orders OCR and extraction of a report, the first time or again.

    Processing again overwrites a result that is not verified. A researcher and an admin may
    order it any time, a radiologist the first time and after a failure.
    """
    with transaction.atomic():
        report = get_object_or_404(ExtractionResult.objects.select_for_update(), pk=report_id)
        if report.status in VERIFIED:
            return Response(
                {
                    "code": "verified",
                    "detail": "Opis jest zweryfikowany; najpierw cofnij weryfikację.",
                },
                status=status.HTTP_409_CONFLICT,
            )
        if report.status in BUSY:
            return _busy_response("Opis")
        if report.source == SourceChoices.MANUAL or not report.report_path:
            return Response(
                {"code": "nothing_to_process", "detail": "Opis wypełniony ręcznie nie ma pliku."},
                status=status.HTTP_409_CONFLICT,
            )
        if report.study_id and is_closed(report.study):
            return _closed_response()
        if not may_process(getattr(request.user, "role", None), report):
            return Response(
                {"detail": "Ponowne przetworzenie poprawnego opisu może zlecić tylko badacz."},
                status=status.HTTP_403_FORBIDDEN,
            )
        again = report.status != ExtractionStatus.UPLOADED
        start_processing(report, request.user)

    record_audit(
        request,
        kind="report_processed",
        object=f"opis #{report.id}",
        detail="Ponowne przetwarzanie" if again else "Przetwarzanie",
    )
    return Response({"status": report.status}, status=status.HTTP_202_ACCEPTED)


@api_view(["DELETE"])
@require_permission("addStudies")
def report_delete(request, report_id):
    """Removes a report without a study: its file in storage and its row.

    A report assigned to a study goes with the study's own actions, not from here.
    """
    report = get_object_or_404(ExtractionResult, pk=report_id, study__isnull=True)
    if report.status in BUSY:
        return _busy_response("Opis")

    if report.report_path:
        try:
            delete_object(BUCKET_REPORTS, report.report_path)
        except StorageError as exc:
            logger.error("Deleting report %s failed: %s", report.id, exc)
            return Response(
                {
                    "code": "delete_failed",
                    "detail": "Nie udało się usunąć opisu; spróbuj ponownie.",
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )
    report.delete()
    record_audit(
        request, kind="report_deleted", object=f"opis #{report_id}", detail="Opis bez badania"
    )
    return Response(status=status.HTTP_204_NO_CONTENT)
