"""The nnU-Net raw dataset of one active-learning run: MAMA-MIA train + verified app masks.

Pure Python, no Django (like build_nnunet_dataset.py), so it is tested without a database.

- MAMA-MIA train cases are linked as in Dataset501, so the model keeps seeing the data it was
  built on (against forgetting).
- App cases with role "train" go to imagesTr, each ``oversample`` times (nnU-Net samples cases
  uniformly; 50 cases among ~1000 would barely move the weights).
- App cases with role "holdout" go to imagesTs / labelsTs only: nnU-Net never trains on them.
- splits_final.json: fold 0 validates on the fold-0 validation cases of Dataset501, the ones
  the first model was not trained on either, so the forgetting check is fair.
"""

import json
from dataclasses import dataclass
from pathlib import Path

from workers.segmentation.channels import CHANNELS, channel_suffix
from workers.training.segmentation.build_nnunet_dataset import (
    FILE_ENDING,
    SPLIT_DIRS,
    place_case,
    place_file,
    write_dataset_json,
)

DATASET_NAME = "DCE3AL"


@dataclass(frozen=True)
class AppCase:
    case_id: str  # app_<study id>
    images: dict[str, Path]  # role (CHANNELS) -> NIfTI
    label: Path
    holdout: bool


def dataset_dirname(dataset_id: int) -> str:
    if not 1 <= dataset_id <= 999:
        raise ValueError(f"nnU-Net dataset ids are 1..999, got {dataset_id}")
    return f"Dataset{dataset_id:03d}_{DATASET_NAME}"


def copy_name(case_id: str, copy: int) -> str:
    """The id of one oversampled copy; the first copy keeps the case id."""
    return case_id if copy == 0 else f"{case_id}_x{copy}"


def _place_app_case(case: AppCase, images_dir: Path, labels_dir: Path, case_id: str) -> None:
    for role in CHANNELS:
        place_file(
            case.images[role], images_dir / f"{case_id}_{channel_suffix(role)}{FILE_ENDING}", True
        )
    place_file(case.label, labels_dir / f"{case_id}{FILE_ENDING}", True)


def build(
    raw_root: Path,
    dataset_id: int,
    source_root: Path,
    base_rows: list[dict[str, str]],
    app_cases: list[AppCase],
    base_val: set[str],
    oversample: int = 3,
    copy_base: bool = False,
) -> tuple[Path, list[dict[str, list[str]]]]:
    """Lay out the dataset; returns its folder and the splits to put in nnUNet_preprocessed.

    ``base_rows``: manifest rows of Dataset501 (only split "train" is used). ``base_val``:
    the case ids validated on, all of them among the train rows. MAMA-MIA files are symlinked
    (``copy_base`` copies them, for a file system without symlinks); app files are copied, they
    live in the run's temporary folder.
    """
    if oversample < 1:
        raise ValueError("oversample must be at least 1")
    dataset_dir = raw_root / dataset_dirname(dataset_id)
    if dataset_dir.exists():
        raise FileExistsError(f"{dataset_dir} already exists")
    for images_dir, labels_dir in SPLIT_DIRS.values():
        (dataset_dir / images_dir).mkdir(parents=True)
        (dataset_dir / labels_dir).mkdir()

    train_rows = [row for row in base_rows if row["split"] == "train"]
    missing_val = base_val - {row["case_id"] for row in train_rows}
    if missing_val:
        raise ValueError(f"Validation cases not among the train cases: {sorted(missing_val)[:5]}")
    for row in train_rows:
        place_case(source_root, row, dataset_dir, copy=copy_base)

    tr_images, tr_labels = (dataset_dir / name for name in SPLIT_DIRS["train"])
    ts_images, ts_labels = (dataset_dir / name for name in SPLIT_DIRS["test"])
    train_ids = [row["case_id"] for row in train_rows if row["case_id"] not in base_val]
    for case in app_cases:
        if case.holdout:
            _place_app_case(case, ts_images, ts_labels, case.case_id)
            continue
        for copy in range(oversample):
            _place_app_case(case, tr_images, tr_labels, copy_name(case.case_id, copy))
            train_ids.append(copy_name(case.case_id, copy))

    # every case in imagesTr: the training ids (with the copies) and the validation ones
    write_dataset_json(dataset_dir, len(train_ids) + len(base_val))
    splits = [{"train": sorted(train_ids), "val": sorted(base_val)}]
    return dataset_dir, splits


def write_splits(preprocessed_dir: Path, splits: list[dict[str, list[str]]]) -> Path:
    """nnU-Net reads the split of fold 0 from here instead of making its own 5-fold one."""
    path = preprocessed_dir / "splits_final.json"
    path.write_text(json.dumps(splits, indent=2) + "\n", encoding="utf-8")
    return path
