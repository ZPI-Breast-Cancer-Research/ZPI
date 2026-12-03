"""Publish a trained segmentation folder as a version (ADR 0005): upload to MinIO, then the row.

    R=/data/nnunet/results/Dataset502_DCE3/nnUNetTrainer_PGPS_500epochs__nnUNetPlans__3d_fullres
    python -m workers.training.publishing $R --by jlizak

The version, the name and the folds come from model.json in the folder (model_spec writes it),
the same file the worker loads by, so what is published is what the worker will run.

Runs in worker-training, the only container with both workers/ and backend/ (PYTHONPATH
/app:/app/backend). Order, so that a crash at any step leaves nothing the worker would load:
  1. model.json read and the folder checked as model_spec checks it;
  2. the name is free in the database (check_version_free);
  3. the files and their manifest (segmentation/publish.py);
  4. state of seg/<version>/ in MinIO: empty, partial (no manifest) or complete;
  5. upload the files, the manifest last;
  6. the ModelVersion row (register_version).
A retry after a crash between 5 and 6 finds a complete prefix with the same files and only
creates the row.
"""

import argparse
import json
import os
import sys
from enum import Enum
from pathlib import Path
from typing import Any

from common.errors import StorageError
from common.storage import (
    BUCKET_MODELS,
    delete_prefix,
    get_bytes,
    list_keys,
    put_bytes,
    upload_file,
)

from workers.segmentation.models.base import SegmentationError, read_model_info

from .segmentation.model_spec import ModelSpecError, build_model_spec
from .segmentation.publish import (
    MANIFEST,
    PublishError,
    PublishFile,
    build_manifest,
    files_to_publish,
    manifest_bytes,
    same_files,
    weights_prefix,
)


class RemoteState(Enum):
    EMPTY = "empty"  # nothing under the prefix
    PARTIAL = "partial"  # files without the manifest: an upload that did not finish
    COMPLETE = "complete"  # the manifest is there


def remote_state(bucket: str, prefix: str) -> tuple[RemoteState, dict[str, Any] | None]:
    """What is under prefix, and the stored manifest when it is complete."""
    keys = list_keys(bucket, prefix)
    if not keys:
        return RemoteState.EMPTY, None
    if prefix + MANIFEST not in keys:
        return RemoteState.PARTIAL, None
    return RemoteState.COMPLETE, json.loads(get_bytes(bucket, prefix + MANIFEST))


def upload_version(
    bucket: str, prefix: str, files: list[PublishFile], manifest: dict[str, Any]
) -> bool:
    """Make prefix hold exactly these files and manifest; True if anything was uploaded.

    COMPLETE with same_files -> nothing to do (a retry). COMPLETE with other files ->
    PublishError: a published prefix never changes. PARTIAL -> deleted, then uploaded as EMPTY
    (a half upload is not trusted). EMPTY -> every file, then the manifest last.
    """
    state, stored = remote_state(bucket, prefix)
    if state is RemoteState.COMPLETE:
        if same_files(stored, manifest):
            return False
        raise PublishError(f"{bucket}/{prefix} is already published with other files")
    if state is RemoteState.PARTIAL:
        delete_prefix(bucket, prefix)

    for file in files:
        upload_file(file.local, bucket, prefix + file.key)
    put_bytes(manifest_bytes(manifest), bucket, prefix + MANIFEST, "application/json")
    return True


def check_folder(results_dir: Path) -> tuple[str, str, list]:
    """(version, name, folds) from model.json, after the checks model_spec makes before writing
    it: channel order, tumour label, a safetensors checkpoint per fold, a trainer nnU-Net finds.
    """
    try:
        info = read_model_info(results_dir)
        folds = info.options.get("folds") or [0]
        spec = build_model_spec(results_dir, info.version, folds, name=info.name)
    except (SegmentationError, ModelSpecError) as error:
        raise PublishError(str(error)) from error
    if list(info.channels) != spec["channels"]:
        raise PublishError(
            f"model.json channels {list(info.channels)} differ from channels.py {spec['channels']}"
        )
    return info.version, info.name, folds


def _registry():
    """The database half; imported late because it needs Django set up (main does that)."""
    from mlops.publishing import check_version_free, register_version

    return check_version_free, register_version


def publish(results_dir: Path, published_by: str) -> str:
    """Steps 1-6 of the module docstring; returns weights_uri (s3://models/seg/<version>/)."""
    version, name, folds = check_folder(results_dir)
    prefix = weights_prefix(version)
    check_version_free, register_version = _registry()
    check_version_free(version)  # before hashing gigabytes

    files = files_to_publish(results_dir, folds)
    manifest = build_manifest(version, files)
    upload_version(BUCKET_MODELS, prefix, files, manifest)

    uri = f"s3://{BUCKET_MODELS}/{prefix}"
    register_version(version=version, name=name, weights_uri=uri, published_by=published_by)
    return uri


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Publish a trained segmentation version.")
    parser.add_argument("results_dir", type=Path, help="nnU-Net trainer folder with model.json")
    parser.add_argument("--by", required=True, help="login of who publishes, for the audit log")
    args = parser.parse_args(argv)

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django

    django.setup()
    from mlops.publishing import VersionTaken

    try:
        uri = publish(args.results_dir, args.by)
    except (PublishError, VersionTaken, StorageError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"published {uri}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
