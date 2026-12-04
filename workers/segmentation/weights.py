"""Weights of a published segmentation version, from MinIO to a local cache (ADR 0005).

A version is published under s3://models/seg/<version>/ with weights_manifest.json uploaded last
(workers/training/publishing.py). Here the worker gets it once per machine:

    cache_root/<version>/          ready, every file checked against the manifest
    cache_root/.tmp-<version>-*/   a download in progress; never loaded

The folder is renamed into place only after every size and SHA-256 matched, so a folder under
cache_root/<version>/ is always complete. A published prefix never changes, so a checked folder
stays valid and is not checked again.

No import from workers.training: the segmentation worker does not depend on the training package.
"""

import hashlib
import json
import logging
import os
import shutil
from pathlib import Path, PurePosixPath
from typing import Any

from common.errors import ObjectNotFound, StorageError
from common.storage import download_file, get_bytes

from workers.segmentation.models.base import SegmentationError

logger = logging.getLogger(__name__)

CACHE_ENV = "SEGMENTATION_MODEL_CACHE"
DEFAULT_CACHE = Path("/data/models/cache")
MANIFEST = "weights_manifest.json"  # the same name as in workers/training/segmentation/publish.py
SCHEME = "s3://"


def cache_root() -> Path:
    return Path(os.getenv(CACHE_ENV) or DEFAULT_CACHE)


def parse_weights_uri(uri: str) -> tuple[str, str, str]:
    """s3://models/seg/502-v1/ -> ("models", "seg/502-v1/", "502-v1").

    The prefix keeps its trailing slash, the version is its last part. Anything else
    (other scheme, no bucket, no trailing slash, empty version) -> SegmentationError.
    """
    if not uri.startswith(SCHEME) or not uri.endswith("/"):
        raise SegmentationError(f"Invalid weights_uri {uri!r}: expected s3://<bucket>/<prefix>/")
    bucket, _, prefix = uri[len(SCHEME) :].partition("/")
    parts = prefix.rstrip("/").split("/")
    if not bucket or not prefix or any(part in ("", ".", "..") for part in parts):
        raise SegmentationError(f"Invalid weights_uri {uri!r}: expected s3://<bucket>/<prefix>/")
    return bucket, prefix, parts[-1]


def safe_relative(path: str) -> PurePosixPath:
    """A manifest path as a relative path inside the version folder.

    The manifest comes over the network: an absolute path, "..", or an empty part would let it
    write outside the cache -> SegmentationError.
    """
    parts = path.split("/")
    if not path or path.startswith("/") or any(part in ("", ".", "..") for part in parts):
        raise SegmentationError(f"Unsafe path in {MANIFEST}: {path!r}")
    return PurePosixPath(*parts)


def sha256(path: Path) -> str:
    """Read in blocks: a checkpoint is hundreds of MB. Copy of publish.sha256 (see docstring)."""
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def read_manifest(bucket: str, prefix: str) -> dict[str, Any]:
    """The stored manifest; a missing one -> SegmentationError: the upload did not finish, so
    the version does not exist yet (ADR 0005)."""
    try:
        manifest = json.loads(get_bytes(bucket, prefix + MANIFEST))
    except ObjectNotFound as error:
        raise SegmentationError(
            f"{bucket}/{prefix} has no {MANIFEST}: the version is not completely published"
        ) from error
    except ValueError as error:
        raise SegmentationError(f"Invalid {bucket}/{prefix}{MANIFEST}: {error}") from error
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(files, list) or "version" not in manifest:
        raise SegmentationError(f"{bucket}/{prefix}{MANIFEST} has no version or no file list")
    return manifest


def check_file(path: Path, entry: dict[str, Any]) -> None:
    """Size first (cheap, catches a cut-off file), then SHA-256; a mismatch -> SegmentationError
    naming the file."""
    size = path.stat().st_size
    if size != entry["size"]:
        raise SegmentationError(f"{entry['path']}: {size} bytes, the manifest says {entry['size']}")
    if sha256(path) != entry["sha256"]:
        raise SegmentationError(f"{entry['path']}: SHA-256 differs from the manifest")


def _download(bucket: str, prefix: str, manifest: dict[str, Any], folder: Path) -> None:
    for entry in manifest["files"]:
        local = folder.joinpath(*safe_relative(entry["path"]).parts)
        local.parent.mkdir(parents=True, exist_ok=True)
        download_file(bucket, prefix + entry["path"], local)
        check_file(local, entry)
    (folder / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def fetch_version(uri: str, root: Path) -> Path:
    """The local folder of the version at uri, downloaded and checked if it is not cached yet.

    1. root/<version>/ exists -> return it, no request to MinIO;
    2. read_manifest; its "version" must match the uri, else SegmentationError;
    3. download every file into root/.tmp-<version>-<pid>/ and check it;
    4. write the manifest there too, then rename to root/<version>/;
    5. on any error remove the temporary folder and re-raise.
    If another process renamed its folder first, ours is removed and the target returned.
    StorageError from MinIO -> SegmentationError with the reason.
    """
    bucket, prefix, version = parse_weights_uri(uri)
    target = root / version
    if target.is_dir():
        return target

    temporary = root / f".tmp-{version}-{os.getpid()}"
    try:
        manifest = read_manifest(bucket, prefix)
        if str(manifest["version"]) != version:
            raise SegmentationError(
                f"{uri}: the manifest is of version {manifest['version']!r}, not {version!r}"
            )
        shutil.rmtree(temporary, ignore_errors=True)  # left by a process that died
        temporary.mkdir(parents=True)
        logger.info("Downloading segmentation version %s from %s", version, uri)
        _download(bucket, prefix, manifest, temporary)
        try:
            temporary.rename(target)
        except OSError:
            if not target.is_dir():
                raise
            shutil.rmtree(temporary, ignore_errors=True)  # another process was first
    except StorageError as error:
        shutil.rmtree(temporary, ignore_errors=True)
        raise SegmentationError(f"Cannot download {uri}: {error}") from error
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return target
