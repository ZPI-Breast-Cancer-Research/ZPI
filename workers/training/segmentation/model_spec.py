"""Write the model.json the segmentation worker needs next to trained nnU-Net weights.

The worker reads it with ``read_model_info`` (workers/segmentation/models/base.py) from the trainer
folder, the one with plans.json, dataset.json and fold_<f>/. Everything that can be read from that
folder is read, not typed: the channel order is checked against channels.py, because a model trained
on another order gives wrong masks without any error.

Checkpoints are safetensors files (nnU-Net 2.9). A .pth is a pickle, which runs any code it holds
when loaded, so a folder with only .pth checkpoints is refused until nnU-Net's own converter has
replaced them. The trainer class is looked up the way inference looks it up (in nnU-Net or in
``nnUNet_extTrainer``), because the worker cannot build the network without it.

Pure Python with no Django imports, like the rest of this package.
"""

import argparse
import json
import re
import sys
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Any

from workers.segmentation.channels import CHANNELS, channel_names
from workers.segmentation.models.base import SegmentationError, read_model_info
from workers.segmentation.models.nnunet import TUMOR_CLASS
from workers.segmentation.models.registry import ADAPTERS

BACKEND = "nnunet"
MODEL_JSON = "model.json"
CHECKPOINT = "checkpoint_final.safetensors"
LEGACY_CHECKPOINT = "checkpoint_final.pth"
CONVERT_HINT = "convert it first: nnUNetv2_convert_checkpoints_to_safetensors -i <results folder>"
TRAINERS_DIR = "workers/segmentation/trainers"
# the version names a MinIO prefix and a cache directory, and fits ModelVersion.version (50)
VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,49}")
DATASET_DIR_RE = re.compile(r"Dataset\d{3}_.+")
# nnU-Net names the trainer folder <trainer>__<plans>__<configuration>
TRAINER_DIR_PARTS = ("trainer", "plans", "configuration")
DEFAULT_TILE_STEP = 0.5

Fold = int | str  # 0..n, or "all"


class ModelSpecError(Exception):
    pass


def parse_fold(text: str) -> Fold:
    if text == "all":
        return text
    try:
        return int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"fold must be a number or 'all', got {text!r}") from None


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ModelSpecError(f"Missing {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ModelSpecError(f"Invalid JSON in {path}: {error}") from error


def _check_dataset(results_dir: Path) -> None:
    dataset = _read_json(results_dir / "dataset.json")
    found = dataset.get("channel_names")
    if found != channel_names():
        raise ModelSpecError(
            f"Channel order in dataset.json {found} differs from channels.py {channel_names()}; "
            "the weights would read the phases in the wrong order"
        )
    if dataset.get("labels", {}).get("tumor") != TUMOR_CLASS:
        raise ModelSpecError(f"dataset.json labels have no tumor = {TUMOR_CLASS}")


def _check_folds(results_dir: Path, folds: list[Fold]) -> None:
    if not folds:
        raise ModelSpecError("No folds given")
    missing = [fold for fold in folds if not (results_dir / f"fold_{fold}" / CHECKPOINT).exists()]
    if not missing:
        return
    paths = ", ".join(str(results_dir / f"fold_{fold}" / CHECKPOINT) for fold in missing)
    if any((results_dir / f"fold_{fold}" / LEGACY_CHECKPOINT).exists() for fold in missing):
        raise ModelSpecError(f"Missing checkpoint: {paths}; found an old .pth, {CONVERT_HINT}")
    raise ModelSpecError(f"Missing checkpoint: {paths}")


def _find_trainer(name: str) -> bool | None:
    """Whether nnU-Net finds the trainer class; None when nnU-Net is not installed here."""
    try:
        from nnunetv2.utilities.find_objects import recursive_find_trainer_class_by_name
    except ImportError:
        return None
    try:
        recursive_find_trainer_class_by_name(name)
    except (RuntimeError, AssertionError):
        return False
    return True


def _check_trainer(results_dir: Path) -> None:
    parts = results_dir.resolve().name.split("__")
    if len(parts) != len(TRAINER_DIR_PARTS):
        return
    if _find_trainer(parts[0]) is False:
        raise ModelSpecError(
            f"nnU-Net cannot find the trainer {parts[0]}, so the worker cannot load this model; "
            f"put the class in {TRAINERS_DIR} and set nnUNet_extTrainer to that folder"
        )


def _model_name(results_dir: Path, name: str | None) -> str:
    if name:
        return name
    dataset_dir = results_dir.resolve().parent.name
    if not DATASET_DIR_RE.fullmatch(dataset_dir):
        raise ModelSpecError(
            f"Cannot tell the model name from {results_dir}: its parent is not DatasetNNN_<name>; "
            "pass --name"
        )
    return dataset_dir


def _source(results_dir: Path) -> dict[str, str]:
    """Where the weights come from; read_model_info ignores it, people read it."""
    parts = results_dir.resolve().name.split("__")
    source: dict[str, str] = {}
    if len(parts) == len(TRAINER_DIR_PARTS):
        source.update(zip(TRAINER_DIR_PARTS, parts, strict=True))
    try:
        source["nnunet_version"] = package_version("nnunetv2")
    except PackageNotFoundError:
        pass
    source["checkpoint_format"] = "safetensors"
    source["created_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    return source


def build_model_spec(
    results_dir: Path,
    version: str,
    folds: list[Fold],
    name: str | None = None,
    tile_step_size: float = DEFAULT_TILE_STEP,
    disable_tta: bool = False,
) -> dict[str, Any]:
    """Check the trainer folder and return its model.json; writes nothing."""
    if not results_dir.is_dir():
        raise ModelSpecError(f"Not a directory: {results_dir}")
    if not VERSION_RE.fullmatch(version):
        raise ModelSpecError(
            f"Invalid version {version!r}: letters, digits, '.', '_' or '-', at most 50 characters"
        )
    if BACKEND not in ADAPTERS:
        raise ModelSpecError(f"Backend {BACKEND!r} is not registered in the worker")
    if not 0 < tile_step_size <= 1:
        raise ModelSpecError(f"tile_step_size must be in (0, 1], got {tile_step_size}")
    _read_json(results_dir / "plans.json")
    _check_dataset(results_dir)
    _check_folds(results_dir, folds)
    _check_trainer(results_dir)

    return {
        "backend": BACKEND,
        "name": _model_name(results_dir, name),
        "version": version,
        "channels": list(CHANNELS),
        # written even when default, so the file alone says how the model was run
        "options": {"folds": folds, "tile_step_size": tile_step_size, "disable_tta": disable_tta},
        "source": _source(results_dir),
    }


def write_model_spec(results_dir: Path, spec: dict[str, Any], force: bool = False) -> Path:
    """Write model.json and read it back the way the worker does."""
    path = results_dir / MODEL_JSON
    if path.exists() and not force:
        raise ModelSpecError(
            f"{path} already exists; a published version must not change (--force)"
        )
    path.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")

    try:
        info = read_model_info(results_dir)
    except SegmentationError as error:
        path.unlink()
        raise ModelSpecError(f"The worker cannot read the written file: {error}") from error
    read_back = (info.backend, info.name, info.version, list(info.channels), info.options)
    expected = (spec["backend"], spec["name"], spec["version"], spec["channels"], spec["options"])
    if read_back != expected:
        path.unlink()
        raise ModelSpecError(f"The worker reads {read_back}, expected {expected}")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write model.json next to nnU-Net weights.")
    parser.add_argument(
        "--results",
        type=Path,
        required=True,
        help="trainer folder: $nnUNet_results/DatasetNNN_<name>/<trainer>__<plans>__<config>",
    )
    parser.add_argument("--version", required=True, help="version name, e.g. 502-v1")
    parser.add_argument(
        "--folds", type=parse_fold, nargs="+", default=[0], help="folds to load: numbers or all"
    )
    parser.add_argument("--name", help="model name (default: the DatasetNNN_<name> folder)")
    parser.add_argument("--tile-step", type=float, default=DEFAULT_TILE_STEP)
    parser.add_argument("--disable-tta", action="store_true", help="no mirroring at inference")
    parser.add_argument("--force", action="store_true", help="replace an existing model.json")
    parser.add_argument("--dry-run", action="store_true", help="print model.json, write nothing")
    args = parser.parse_args(argv)

    try:
        spec = build_model_spec(
            args.results, args.version, args.folds, args.name, args.tile_step, args.disable_tta
        )
        if args.dry_run:
            print(json.dumps(spec, indent=2))
            return 0
        path = write_model_spec(args.results, spec, args.force)
    except ModelSpecError as error:
        print(error, file=sys.stderr)
        return 1

    print(f"{path}: {spec['name']} {spec['version']}, folds {spec['options']['folds']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
