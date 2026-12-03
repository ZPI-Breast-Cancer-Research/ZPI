"""The files of a trained nnU-Net folder the worker needs, and the manifest that says all arrived.

A published version lives in the models bucket under seg/<version>/: the files the worker passes to
initialize_from_trained_model_folder (model.json, plans.json, dataset.json and one checkpoint per
fold) and weights_manifest.json, uploaded last. Object storage cannot write a folder at once, so the
manifest is the mark that the upload finished; it also lists each file's SHA-256, which the worker
checks after downloading.

Pure Python with no Django imports, like the rest of this package: uploading and the version row are
workers/training/publishing.py and backend/mlops/publishing.py.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .model_spec import CHECKPOINT, MODEL_JSON, VERSION_RE, Fold

SEG_PREFIX = "seg"
# not "manifest.json": the dataset manifest (dataset.py) and the series manifest of the DICOM
# conversion are other files
MANIFEST = "weights_manifest.json"
# what initialize_from_trained_model_folder reads, besides fold_<f>/checkpoint_final.safetensors;
# checkpoint_best, logs and validation predictions stay out (gigabytes the worker never opens)
FOLDER_FILES = (MODEL_JSON, "plans.json", "dataset.json")


class PublishError(Exception):
    pass


@dataclass(frozen=True)
class PublishFile:
    local: Path  # where the file is on this machine
    key: str  # its name in the version: the object key under the prefix, and the manifest path


def weights_prefix(version: str) -> str:
    """seg/<version>/ in the models bucket; ModelVersion.weights_uri keeps exactly this.

    The trailing slash keeps seg/502-v1 from also matching seg/502-v10/ when listing.
    """
    if not VERSION_RE.fullmatch(version):
        raise PublishError(f"Invalid version {version!r}")
    return f"{SEG_PREFIX}/{version}/"


def files_to_publish(results_dir: Path, folds: list[Fold]) -> list[PublishFile]:
    """The folder files plus one checkpoint per fold, nothing else; every missing file at once."""
    if not folds:
        raise PublishError("No folds given")
    unique = list(dict.fromkeys(folds))  # --folds 0 0 must not list one file twice
    # keys are object names, so built with "/" and never with the local path separator
    keys = [*FOLDER_FILES, *(f"fold_{fold}/{CHECKPOINT}" for fold in unique)]
    files = [PublishFile(results_dir.joinpath(*key.split("/")), key) for key in keys]
    missing = [str(f.local) for f in files if not f.local.is_file()]
    if missing:
        raise PublishError("Missing: " + ", ".join(missing))
    return files


def sha256(path: Path) -> str:
    """Read in blocks: a checkpoint is hundreds of MB."""
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _nnunet_version(files: list[PublishFile]) -> str | None:
    """The nnU-Net the weights were trained with, from model.json, not the one installed here:
    worker-training may have no nnU-Net at all."""
    model_json = next((f for f in files if f.key == MODEL_JSON), None)
    if model_json is None:
        return None
    spec = json.loads(model_json.local.read_text(encoding="utf-8"))
    return spec.get("source", {}).get("nnunet_version")


def build_manifest(
    version: str, files: list[PublishFile], created_at: datetime | None = None
) -> dict[str, Any]:
    """{"version", "nnunet_version", "created_at", "files": [{"path", "sha256", "size"}]}.

    Files are sorted by path, so two manifests of the same files compare equal in any fold order.
    The size lets the worker reject a cut-off file before hashing it.
    """
    entries = [
        {"path": f.key, "sha256": sha256(f.local), "size": f.local.stat().st_size} for f in files
    ]
    return {
        "version": version,
        "nnunet_version": _nnunet_version(files),
        "created_at": (created_at or datetime.now(UTC)).isoformat(timespec="seconds"),
        "files": sorted(entries, key=lambda entry: entry["path"]),
    }


def same_files(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two manifests describe the same weights. created_at does not count: a retry has a new one."""
    return a.get("version") == b.get("version") and a.get("files") == b.get("files")


def manifest_bytes(manifest: dict[str, Any]) -> bytes:
    """The stored form: the same bytes for the same manifest, and readable in the MinIO console."""
    return (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
