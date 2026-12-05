"""What a verified study says, in numbers: BI-RADS, size and volume of its lesion.

One place for these rules, so the patient history (the study list, GET /api/studies) and the
case overview (GET /api/review/cases/<id>/review-overview/) never show different numbers for the
same study.
"""

from extraction.models import StatusChoices as ExtractionStatus
from segmentation.models import StatusChoices as SegmentationStatus

SEGMENTATION_VERIFIED = (SegmentationStatus.APPROVED, SegmentationStatus.CORRECTED)
EXTRACTION_VERIFIED = (ExtractionStatus.APPROVED, ExtractionStatus.CORRECTED)


def correction_saving(segmentation) -> bool:
    """A corrected mask the worker has not converted yet (ADR 0004).

    Until then ``measurements`` still hold the numbers of the model's mask; the worker replaces
    them with the corrected mask's when it sets ``accepted_path``.
    """
    return segmentation.status == SegmentationStatus.CORRECTED and not segmentation.accepted_path


def largest_mm(measured: dict | None) -> float | None:
    """Longest dimension of the largest connected part of the mask, in mm."""
    dimensions = (measured or {}).get("dimensions_mm")
    return max(dimensions) if dimensions else None


def verified_measurements(segmentation) -> tuple[float | None, float | None]:
    """(size in mm, volume of the whole mask in ml) of a verified mask.

    None for both while the mask is not verified, or its correction is still being saved: the
    numbers would be the model's, not the approved mask's.
    """
    if (
        segmentation is None
        or segmentation.status not in SEGMENTATION_VERIFIED
        or correction_saving(segmentation)
    ):
        return None, None
    measured = segmentation.measurements or {}
    return largest_mm(measured), measured.get("volume_ml")


def verified_birads(extraction) -> str | None:
    """BI-RADS of the conclusion (``wniosek``) of the verified report, upper case ("4C").

    The assessment of the whole study, as the patient history shows it; None when the report is
    not verified or has no BI-RADS.
    """
    if extraction is None or extraction.status not in EXTRACTION_VERIFIED:
        return None
    report = extraction.accepted_report
    conclusion = report.get("wniosek") if isinstance(report, dict) else None
    birads = conclusion.get("birads") if isinstance(conclusion, dict) else None
    return str(birads).upper() if birads else None
