"""MAMA-MIA-like case folders and manifests for the training worker tests."""

import json
from pathlib import Path

import nibabel as nib
import numpy as np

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


NIFTI_SHAPE = (4, 5, 6)


def write_nifti(path, data=None, affine=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = np.zeros(NIFTI_SHAPE, dtype=np.uint8) if data is None else data
    nib.save(nib.Nifti1Image(data, np.eye(4) if affine is None else affine), str(path))
    return path


def make_base_dataset(tmp_path, train_ids, val_ids):
    """A base raw dataset whose files are links to a data disk, like Dataset502, and its split."""
    disk, raw = tmp_path / "disk", tmp_path / "base_raw"
    for cid in (*train_ids, *val_ids):
        for suffix in ALL_PHASES:
            link = raw / "imagesTr" / f"{cid}_{suffix}.nii.gz"
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(write_nifti(disk / f"{cid}_{suffix}.nii.gz"))
        label = raw / "labelsTr" / f"{cid}.nii.gz"
        label.parent.mkdir(parents=True, exist_ok=True)
        label.symlink_to(write_nifti(disk / f"{cid}_label.nii.gz"))
    splits = tmp_path / "base_splits.json"
    folds = [{"train": list(train_ids), "val": list(val_ids)}]
    folds += [{"train": ["X"], "val": ["Y"]}] * 4
    splits.write_text(json.dumps(folds), encoding="utf-8")
    return disk, raw, splits
