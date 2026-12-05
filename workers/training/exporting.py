"""Export the frozen cases of a training run into an nnU-Net dataset (ADR 0007, point 5).

Runs in worker-training (PYTHONPATH /app:/app/backend), called by training.run before the
fine-tuning. For every TrainingCase of the run, in order:

  1. the study's DICOM from Orthanc -> convert_study, the same code as inference (Q2);
  2. the series used must be the ones the segmentation used (SegmentationResult.input_series_ids);
  3. the mask from the masks bucket (TrainingCase.accepted_path), on the same grid as the images;
  4. SHA-256 of the images and the mask into the TrainingCase, the files into work_dir;
  5. mlops.training_runs.progress(run_id): a heartbeat per case, an export takes minutes.

A case that fails 1-3 is left out of this run with the reason in TrainingCase.excluded_reason;
the run goes on. A study deleted, or excluded (Study.training_role) after the run started, is
left out too. Orthanc or MinIO not answering is not a case problem: it fails the run, instead of
excluding every case. Then segmentation/export.py builds the dataset and its fold-0 split.

The Django imports are inside the functions, like in publishing.py.
"""

import hashlib
import logging
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from workers.segmentation.channels import CHANNELS

from .segmentation.dataset import CaseRecord
from .segmentation.export import (
    DEFAULT_BASE_VALIDATION,
    DEFAULT_MAMAMIA_MIN,
    DEFAULT_MAMAMIA_RATIO,
    ExportError,
    RunDataset,
    build_run_dataset,
    case_id,
    check_same_grid,
)

logger = logging.getLogger(__name__)

# environment of worker-training (ADR 0007 point 6)
BASE_RAW_ENV = "RETRAIN_BASE_RAW"  # nnUNet_raw/Dataset502_DCE3: images of the MAMA-MIA mix
BASE_SPLITS_ENV = "RETRAIN_BASE_SPLITS"  # its nnUNet_preprocessed/.../splits_final.json
RATIO_ENV = "RETRAIN_MAMAMIA_RATIO"
MINIMUM_ENV = "RETRAIN_MAMAMIA_MIN"
VALIDATION_ENV = "RETRAIN_BASE_VALIDATION"  # base fold-0 validation cases used for fold 0

LABEL_FILE = "label.nii.gz"
REASON_MAX = 1000


@dataclass(frozen=True)
class ExportSummary:
    dataset: RunDataset
    excluded: dict[int, str]  # TrainingCase id -> reason, for the cases left out of this run


def _orthanc():
    from patients.orthanc_client import OrthancClient

    return OrthancClient()


def _download_mask(key: str, path: Path) -> Path:
    from common.storage import BUCKET_MASKS, download_file

    return download_file(BUCKET_MASKS, key, path)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _cases(run_id: int) -> list:
    """The run's TrainingCase rows not yet left out, with their study and segmentation result,
    in study order (deleted studies first)."""
    from mlops.models import TrainingCase

    return list(
        TrainingCase.objects.filter(run_id=run_id, excluded_reason="")
        .select_related("study", "study__segmentation")
        .order_by("study_id", "pk")
    )


def _exclude(case, reason: str) -> None:
    """TrainingCase.excluded_reason = reason (cut to a sane length)."""
    case.excluded_reason = reason[:REASON_MAX]
    case.save(update_fields=["excluded_reason"])


def _skip_reason(case) -> str | None:
    """Why a case is not exported at all, before anything is downloaded."""
    from patients.models import Study

    if case.study is None:
        return "study deleted after the run started"
    if case.study.training_role == Study.TrainingRole.EXCLUDED:
        return "study excluded from training after the run started"
    if not case.study.orthanc_path:
        return "study has no Orthanc id"
    return None


def _used_series(manifest: dict) -> set[str]:
    return {
        entry["series_instance_uid"]
        for entry in (manifest.get("channels") or {}).values()
        if entry.get("series_instance_uid")
    }


def _convert(case, work_dir: Path) -> dict[str, Path]:
    """Orthanc -> convert_study for one case; role -> NIfTI under work_dir/study_<id>/.

    ExportError when the conversion status is not OK, or when the series differ from
    SegmentationResult.input_series_ids (the study changed in Orthanc since it was segmented).
    OrthancUnavailable is not a case problem: it propagates and fails the run.
    """
    from workers.segmentation.conversion import Status, convert_study

    study = case.study
    cid = case_id(study.pk)
    with tempfile.TemporaryDirectory(dir=work_dir, prefix=".dicom-") as dicom:
        _orthanc().download_study(study.orthanc_path, Path(dicom))
        try:
            converted = convert_study(Path(dicom), cid, work_dir / cid)
        except Exception as error:  # unreadable DICOM is the case's problem, not the run's
            raise ExportError(
                f"DICOM conversion failed: {type(error).__name__}: {error}"
            ) from error

    if converted.status is not Status.OK:
        reason = converted.manifest.get("geometry_error") or str(converted.status)
        raise ExportError(f"DICOM conversion status {converted.status}: {reason}")

    segmentation = getattr(study, "segmentation", None)
    segmented = set(segmentation.input_series_ids or []) if segmentation else set()
    if _used_series(converted.manifest) != segmented:
        raise ExportError(
            "the study's series in Orthanc differ from the ones the mask was drawn on"
        )
    return {role: converted.nifti[role] for role in CHANNELS}


def _mask(case, work_dir: Path) -> Path:
    """The accepted mask from the masks bucket to work_dir/study_<id>/label.nii.gz.

    ObjectNotFound -> ExportError (the mask was removed since the run started).
    """
    from common.errors import ObjectNotFound

    path = work_dir / case_id(case.study.pk) / LABEL_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        return _download_mask(case.accepted_path, path)
    except ObjectNotFound as error:
        raise ExportError(f"accepted mask {case.accepted_path} not in the masks bucket") from error


def _record_sums(case, images: dict[str, Path], label: Path) -> None:
    """TrainingCase.images_sha256 (role -> sum) and mask_sha256: what this run used (Q5)."""
    case.images_sha256 = {role: _sha256(path) for role, path in images.items()}
    case.mask_sha256 = _sha256(label)
    case.save(update_fields=["images_sha256", "mask_sha256"])


def export_case(case, work_dir: Path) -> CaseRecord:
    """Steps 1-4 for one case; a CaseRecord with paths relative to work_dir and the case's role
    as split. ExportError from any step is the caller's to record."""
    images = _convert(case, work_dir)
    label = _mask(case, work_dir)
    check_same_grid(images["pre"], label)
    _record_sums(case, images, label)
    return CaseRecord(
        case_id(case.study.pk),
        case.role,
        {role: path.relative_to(work_dir).as_posix() for role, path in images.items()},
        label.relative_to(work_dir).as_posix(),
    )


def _base_paths() -> tuple[Path, Path]:
    missing = [name for name in (BASE_RAW_ENV, BASE_SPLITS_ENV) if not os.environ.get(name)]
    if missing:
        raise ExportError(f"not set in the training worker's environment: {', '.join(missing)}")
    return Path(os.environ[BASE_RAW_ENV]), Path(os.environ[BASE_SPLITS_ENV])


def export_run(
    run_id: int,
    work_dir: Path,
    nnunet_raw: Path,
    nnunet_preprocessed: Path,
) -> ExportSummary:
    """Every case of the run, then the dataset (segmentation/export.build_run_dataset).

    progress(run_id) after each case; RunEnded from it (the run was stopped) propagates.
    No hospital training case after the exclusions -> ExportError, which training.run turns
    into a failed run with the reason.
    """
    from mlops import training_runs

    base_raw, base_splits = _base_paths()  # before minutes of downloads, not after
    work_dir.mkdir(parents=True, exist_ok=True)
    records: list[CaseRecord] = []
    excluded: dict[int, str] = {}
    for case in _cases(run_id):
        try:
            reason = _skip_reason(case)
            if reason:
                raise ExportError(reason)
            records.append(export_case(case, work_dir))
        except ExportError as error:
            excluded[case.pk] = str(error)
            _exclude(case, str(error))
            logger.warning("training run %s: case %s left out: %s", run_id, case.pk, error)
        training_runs.progress(run_id)

    dataset = build_run_dataset(
        run_id,
        records,
        base_raw,
        base_splits,
        nnunet_raw,
        nnunet_preprocessed,
        work_dir,
        ratio=float(os.environ.get(RATIO_ENV, DEFAULT_MAMAMIA_RATIO)),
        minimum=int(os.environ.get(MINIMUM_ENV, DEFAULT_MAMAMIA_MIN)),
        validation=int(os.environ.get(VALIDATION_ENV, DEFAULT_BASE_VALIDATION)),
    )
    logger.info(
        "training run %s: dataset %s, %s train, %s test, %s mix, %s validation, %s left out",
        run_id,
        dataset.dataset_id,
        dataset.train,
        dataset.test,
        dataset.mix,
        dataset.validation,
        len(excluded),
    )
    return ExportSummary(dataset, excluded)
