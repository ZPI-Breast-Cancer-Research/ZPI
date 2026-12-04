"""MAMA-MIA-like case folders and manifests for the training worker tests."""

import json
from pathlib import Path

from workers.training.segmentation.build_nnunet_dataset import LABELS
from workers.training.segmentation.dataset import build_manifest, write_manifest

ALL_PHASES = ("0000", "0001", "0002")


def make_case(root: Path, case_id: str, phases=ALL_PHASES, with_label: bool = True) -> None:
    case_dir = root / "images" / case_id
    case_dir.mkdir(parents=True)
    for phase in phases:
        (case_dir / f"{case_id}_{phase}.nii.gz").touch()
    if with_label:
        (root / "segmentations").mkdir(exist_ok=True)
        (root / "segmentations" / f"{case_id}.nii.gz").touch()


def write_splits(path: Path, rows: list[tuple[str, str]]) -> Path:
    lines = ["patient_id,split", *(f"{case_id},{split}" for case_id, split in rows)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def make_manifest(root: Path, splits: dict[str, str]) -> Path:
    for case_id in splits:
        make_case(root, case_id)
    records, _ = build_manifest(root, splits)
    manifest = root / "manifest.csv"
    write_manifest(records, manifest)
    return manifest


def make_trainer_dir(root: Path, folds=(0,), channels=None, labels=None, checkpoint=None) -> Path:
    """A trainer folder as nnU-Net leaves it, with empty checkpoints."""
    from workers.segmentation.channels import channel_names

    results = root / "Dataset502_DCE3" / "nnUNetTrainer__nnUNetPlans__3d_fullres"
    results.mkdir(parents=True)
    (results / "plans.json").write_text("{}", encoding="utf-8")
    dataset = {
        "channel_names": channel_names() if channels is None else channels,
        "labels": LABELS if labels is None else labels,
    }
    (results / "dataset.json").write_text(json.dumps(dataset), encoding="utf-8")
    for fold in folds:
        (results / f"fold_{fold}").mkdir()
        (results / f"fold_{fold}" / (checkpoint or "checkpoint_final.safetensors")).touch()
    return results
