"""The nnU-Net dataset of one training run, from its exported cases (ADR 0007, point 5-6).

Pure Python, no Django (like publish.py and build_nnunet_dataset.py): the cases come in as
CaseRecord rows, the dataset and its fold-0 split come out. workers/training/exporting.py
gets the hospital cases from the database, Orthanc and MinIO and calls this.

    hospital train cases ─┐
    MAMA-MIA mix          ├─ imagesTr  ── splits_final.json fold 0: train
    MAMA-MIA base val  ───┘ imagesTr  ── splits_final.json fold 0: val
    hospital test cases ──── imagesTs   (never trained on; for the gate)

The MAMA-MIA cases come from the base model's own dataset (Dataset502): the mix from its fold-0
training cases, the validation from its fold-0 validation cases, so neither the base model nor
the candidate has trained on the validation and the forgetting check is fair.
"""

import json
import random
import shutil
from dataclasses import dataclass
from pathlib import Path

import nibabel as nib
import numpy as np

from workers.segmentation.channels import CHANNELS, channel_suffix

from .build_nnunet_dataset import FILE_ENDING, build_nnunet_dataset, dataset_dirname
from .dataset import CaseRecord, write_manifest

HOSPITAL_PREFIX = "study_"  # case ids of hospital studies: study_<Study.id>
DATASET_NAME = "AL"
DATASET_ID_BASE = 600  # Dataset6xx_AL: one dataset per run, away from 501/502 of the base training
DATASET_ID_SPAN = 300
AFFINE_TOLERANCE_MM = 1e-3
SPLITS_FILE = "splits_final.json"
MANIFEST_FILE = "manifest.csv"

# ADR 0007 point 6; the worker reads the overrides from the environment
DEFAULT_MAMAMIA_RATIO = 1.0  # MAMA-MIA cases per hospital training case
DEFAULT_MAMAMIA_MIN = 50
DEFAULT_BASE_VALIDATION = 50  # cases of the base fold-0 validation used for fold 0 here


class ExportError(Exception):
    """A case or a run cannot be exported. For a case the message becomes
    TrainingCase.excluded_reason; for the run, the reason it failed."""


@dataclass(frozen=True)
class RunDataset:
    """What export gives the fine-tuning step."""

    dataset_id: int
    dataset_dir: Path  # nnUNet_raw/Dataset6xx_AL
    splits_path: Path  # nnUNet_preprocessed/Dataset6xx_AL/splits_final.json
    train: int  # hospital training cases
    test: int  # hospital test cases
    mix: int  # MAMA-MIA cases added to training
    validation: int  # MAMA-MIA cases in fold-0 validation


def case_id(study_id: int) -> str:
    """study_12; never collides with MAMA-MIA ids (DUKE_001, ISPY1_1001, ...)."""
    return f"{HOSPITAL_PREFIX}{study_id}"


def dataset_id(run_id: int) -> int:
    """600..899 from the run id, so every run gets its own nnU-Net dataset."""
    return DATASET_ID_BASE + run_id % DATASET_ID_SPAN


def check_same_grid(image: Path, label: Path) -> None:
    """The label lies on the image's voxel grid: same shape, affine equal within 1e-3 mm.

    The mask in MinIO is on the grid the segmentation worker converted at the time; a study
    converted again must give the same grid, else ExportError naming both.
    Also: the label holds only 0 and 1 (an empty mask is fine).
    """
    image_nii, label_nii = nib.load(image), nib.load(label)
    image_shape, label_shape = image_nii.shape[:3], label_nii.shape[:3]
    if image_shape != label_shape or len(label_nii.shape) != 3:
        raise ExportError(f"mask shape {label_nii.shape} differs from the image {image_shape}")
    if not np.allclose(image_nii.affine, label_nii.affine, atol=AFFINE_TOLERANCE_MM):
        largest = float(np.abs(image_nii.affine - label_nii.affine).max())
        raise ExportError(f"mask affine differs from the image by up to {largest:.4g} mm")
    values = np.unique(np.asanyarray(label_nii.dataobj))
    if not np.isin(values, (0, 1)).all():
        extra = [v.item() for v in values if v not in (0, 1)][:5]
        raise ExportError(f"mask holds values other than 0 and 1: {extra}")


def read_base_split(splits_final: Path, fold: int = 0) -> tuple[list[str], list[str]]:
    """(train ids, validation ids) of one fold of the base model's splits_final.json."""
    try:
        folds = json.loads(splits_final.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ExportError(f"cannot read the base split {splits_final}: {error}") from error
    if not isinstance(folds, list) or fold >= len(folds):
        raise ExportError(f"{splits_final} has no fold {fold}")
    return list(folds[fold]["train"]), list(folds[fold]["val"])


def mix_size(hospital_train: int, ratio: float, minimum: int) -> int:
    """MAMA-MIA cases to add: max(minimum, round(ratio * hospital_train))."""
    return max(minimum, round(ratio * hospital_train))


def pick(case_ids: list[str], n: int, seed: int) -> list[str]:
    """n of case_ids, sorted, chosen with random.Random(seed): the same run picks the same cases.
    All of them when n >= len(case_ids)."""
    ordered = sorted(case_ids)  # the input order must not change the pick
    if n >= len(ordered):
        return ordered
    return sorted(random.Random(seed).sample(ordered, n))


def _existing(path: Path) -> str:
    """Absolute path of a base file with its links followed; ExportError when the target is gone."""
    target = path.resolve()
    if not target.is_file():
        raise ExportError(f"base dataset file missing: {path} -> {target} (data disk not mounted?)")
    return str(target)


def base_records(base_raw: Path, case_ids: list[str]) -> list[CaseRecord]:
    """CaseRecord rows (split "train") for MAMA-MIA cases of the base dataset.

    Paths are absolute: imagesTr/<id>_<suffix>.nii.gz and labelsTr/<id>.nii.gz of base_raw,
    resolved through their symlinks. A missing target (the data disk not mounted at the path the
    links point to) -> ExportError naming the first missing file.
    """
    records = []
    for cid in case_ids:
        images = {
            role: _existing(base_raw / "imagesTr" / f"{cid}_{channel_suffix(role)}{FILE_ENDING}")
            for role in CHANNELS
        }
        label = _existing(base_raw / "labelsTr" / f"{cid}{FILE_ENDING}")
        records.append(CaseRecord(cid, "train", images, label))
    return records


def write_splits(preprocessed_dir: Path, train_ids: list[str], val_ids: list[str]) -> Path:
    """nnUNet_preprocessed/<dataset>/splits_final.json with one fold: {"train", "val"}.

    Written before nnUNetv2_plan_and_preprocess / train, so nnU-Net does not draw its own 5
    folds (which would put hospital cases into validation). The ids must not overlap.
    """
    overlap = sorted(set(train_ids) & set(val_ids))
    if overlap:
        raise ExportError(f"cases both in training and validation: {overlap[:5]}")
    preprocessed_dir.mkdir(parents=True, exist_ok=True)
    path = preprocessed_dir / SPLITS_FILE
    folds = [{"train": sorted(train_ids), "val": sorted(val_ids)}]
    path.write_text(json.dumps(folds, indent=2) + "\n", encoding="utf-8")
    return path


def build_run_dataset(
    run_id: int,
    hospital: list[CaseRecord],
    base_raw: Path,
    base_splits: Path,
    nnunet_raw: Path,
    nnunet_preprocessed: Path,
    work_dir: Path,
    ratio: float = DEFAULT_MAMAMIA_RATIO,
    minimum: int = DEFAULT_MAMAMIA_MIN,
    validation: int = DEFAULT_BASE_VALIDATION,
) -> RunDataset:
    """The whole dataset of a run.

    1. hospital: exported cases, split "train" or "test", paths relative to work_dir;
    2. mix: pick(base fold-0 train, mix_size(...), seed=run_id) -> base_records;
    3. validation: pick(base fold-0 val, validation, seed=run_id) -> base_records;
    4. manifest (dataset.write_manifest) in work_dir -> build_nnunet_dataset with
       dataset_id(run_id) and DATASET_NAME;
    5. write_splits: train = hospital train + mix, val = validation.
    No hospital training case -> ExportError.

    The dataset id is the run's own (ids repeat only every 300 runs), so a dataset left by an
    earlier run with the same id is replaced, raw and preprocessed.
    """
    unknown = sorted({r.split for r in hospital} - {"train", "test"})
    if unknown:
        raise ExportError(f"unknown split of hospital cases: {unknown}")
    train = [r for r in hospital if r.split == "train"]
    test = [r for r in hospital if r.split == "test"]
    if not train:
        raise ExportError("no hospital training case left to export")

    base_train, base_val = read_base_split(base_splits)
    mix = base_records(base_raw, pick(base_train, mix_size(len(train), ratio, minimum), run_id))
    val = base_records(base_raw, pick(base_val, validation, run_id))

    ds_id = dataset_id(run_id)
    name = dataset_dirname(ds_id, DATASET_NAME)
    manifest = work_dir / MANIFEST_FILE
    write_manifest([*train, *test, *mix, *val], manifest)
    dataset_dir, _ = build_nnunet_dataset(
        work_dir, manifest, nnunet_raw, overwrite=True, dataset_id=ds_id, name=DATASET_NAME
    )

    preprocessed_dir = nnunet_preprocessed / name
    if preprocessed_dir.exists():
        shutil.rmtree(preprocessed_dir)
    splits_path = write_splits(
        preprocessed_dir,
        [r.case_id for r in (*train, *mix)],
        [r.case_id for r in val],
    )
    return RunDataset(ds_id, dataset_dir, splits_path, len(train), len(test), len(mix), len(val))
