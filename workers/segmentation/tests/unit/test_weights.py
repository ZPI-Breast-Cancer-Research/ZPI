"""Weights of a published version from MinIO to the local cache (weights.py, ADR 0005)."""

import hashlib
import json
from pathlib import Path

import pytest
from common.errors import ObjectNotFound, StorageError

from workers.segmentation import weights
from workers.segmentation.models.base import SegmentationError

URI = "s3://models/seg/502-v1/"
PREFIX = "seg/502-v1/"
FILES = {
    "model.json": b'{"version": "502-v1"}',
    "plans.json": b"{}",
    "dataset.json": b"{}",
    "fold_0/checkpoint_final.safetensors": b"weights" * 1000,
}


def _manifest(files=FILES, version="502-v1"):
    return {
        "version": version,
        "files": [
            {"path": path, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
            for path, data in sorted(files.items())
        ],
    }


class FakeBucket:
    """get_bytes and download_file of common.storage over a dict, counting the requests."""

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.requests = 0
        self.down = False

    def publish(self, files=FILES, manifest=None):
        for path, data in files.items():
            self.objects[PREFIX + path] = data
        if manifest is not False:
            data = json.dumps(manifest or _manifest(files)).encode()
            self.objects[PREFIX + weights.MANIFEST] = data

    def _read(self, key):
        self.requests += 1
        if self.down:
            raise StorageError("connection refused")
        if key not in self.objects:
            raise ObjectNotFound(f"no {key}")
        return self.objects[key]

    def get_bytes(self, bucket, key):
        return self._read(key)

    def download_file(self, bucket, key, path):
        Path(path).write_bytes(self._read(key))
        return path


@pytest.fixture
def bucket(monkeypatch):
    fake = FakeBucket()
    monkeypatch.setattr(weights, "get_bytes", fake.get_bytes)
    monkeypatch.setattr(weights, "download_file", fake.download_file)
    return fake


def _cache_is_empty(root: Path) -> bool:
    return not root.exists() or not any(root.iterdir())


def test_a_weights_uri_gives_bucket_prefix_and_version():
    assert weights.parse_weights_uri(URI) == ("models", PREFIX, "502-v1")


@pytest.mark.parametrize(
    "uri",
    [
        "models/seg/502-v1/",
        "s3://models/seg/502-v1",
        "s3://models/",
        "s3:///seg/502-v1/",
        "http://x/seg/v/",
        "s3://models/seg/../",
    ],
)
def test_a_wrong_weights_uri_is_refused(uri):
    with pytest.raises(SegmentationError, match="Invalid weights_uri"):
        weights.parse_weights_uri(uri)


@pytest.mark.parametrize("path", ["/etc/passwd", "../x", "fold_0/../../x", "", "a//b", "./a"])
def test_a_manifest_path_outside_the_version_is_refused(path):
    with pytest.raises(SegmentationError, match="Unsafe path"):
        weights.safe_relative(path)


def test_a_manifest_path_inside_the_version_is_kept():
    assert weights.safe_relative("fold_0/checkpoint_final.safetensors").parts == (
        "fold_0",
        "checkpoint_final.safetensors",
    )


def test_a_published_version_is_downloaded_and_checked(tmp_path, bucket):
    # Arrange
    bucket.publish()

    # Act
    folder = weights.fetch_version(URI, tmp_path)

    # Assert
    assert folder == tmp_path / "502-v1"
    for path, data in FILES.items():
        assert (folder / path).read_bytes() == data
    assert json.loads((folder / weights.MANIFEST).read_text())["version"] == "502-v1"
    assert [p.name for p in tmp_path.iterdir()] == ["502-v1"]  # no .tmp-* left


def test_a_cached_version_is_not_downloaded_again(tmp_path, bucket):
    # Arrange
    bucket.publish()
    weights.fetch_version(URI, tmp_path)
    bucket.requests = 0

    # Act
    folder = weights.fetch_version(URI, tmp_path)

    # Assert
    assert folder == tmp_path / "502-v1"
    assert bucket.requests == 0


def test_a_version_without_the_manifest_is_not_loaded(tmp_path, bucket):
    # Arrange: the upload was cut before the manifest
    bucket.publish(manifest=False)

    # Act / Assert
    with pytest.raises(SegmentationError, match="not completely published"):
        weights.fetch_version(URI, tmp_path)
    assert _cache_is_empty(tmp_path)


def test_a_file_with_another_sum_is_refused(tmp_path, bucket):
    # Arrange: a checkpoint changed after publishing, same size
    bucket.publish()
    bucket.objects[PREFIX + "fold_0/checkpoint_final.safetensors"] = b"WEIGHTS" * 1000

    # Act / Assert
    with pytest.raises(SegmentationError, match="fold_0/checkpoint_final.safetensors: SHA-256"):
        weights.fetch_version(URI, tmp_path)
    assert _cache_is_empty(tmp_path)


def test_a_cut_off_file_is_refused_by_its_size(tmp_path, bucket):
    # Arrange
    bucket.publish()
    bucket.objects[PREFIX + "fold_0/checkpoint_final.safetensors"] = b"weights"

    # Act / Assert
    with pytest.raises(SegmentationError, match="7 bytes, the manifest says 7000"):
        weights.fetch_version(URI, tmp_path)
    assert _cache_is_empty(tmp_path)


def test_a_manifest_of_another_version_is_refused(tmp_path, bucket):
    # Arrange
    bucket.publish(manifest=_manifest(version="502-v2"))

    # Act / Assert
    with pytest.raises(SegmentationError, match="'502-v2', not '502-v1'"):
        weights.fetch_version(URI, tmp_path)
    assert _cache_is_empty(tmp_path)


def test_a_manifest_writing_outside_the_cache_is_refused(tmp_path, bucket):
    # Arrange
    evil = {"../../escaped.txt": b"x"}
    bucket.publish(files=evil)

    # Act / Assert
    with pytest.raises(SegmentationError, match="Unsafe path"):
        weights.fetch_version(URI, tmp_path / "cache")
    assert not (tmp_path / "escaped.txt").exists()
    assert _cache_is_empty(tmp_path / "cache")


def test_storage_down_is_a_segmentation_error(tmp_path, bucket):
    # Arrange
    bucket.publish()
    bucket.down = True

    # Act / Assert
    with pytest.raises(SegmentationError, match="Cannot download .*connection refused"):
        weights.fetch_version(URI, tmp_path)
    assert _cache_is_empty(tmp_path)


def test_a_version_another_process_finished_first_is_used(tmp_path, bucket, monkeypatch):
    # Arrange: while we download, another worker process renames its complete folder into place
    bucket.publish()
    real_rename = Path.rename

    def rename_after_the_other_process(self, target):
        Path(target).mkdir(parents=True)
        (Path(target) / weights.MANIFEST).write_text("{}")  # its folder is complete, not empty
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", rename_after_the_other_process)

    # Act
    folder = weights.fetch_version(URI, tmp_path)

    # Assert
    assert folder == tmp_path / "502-v1"
    assert [p.name for p in tmp_path.iterdir()] == ["502-v1"]  # ours removed
    assert (folder / weights.MANIFEST).read_text() == "{}"  # theirs kept


def test_the_cache_folder_comes_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv(weights.CACHE_ENV, str(tmp_path))
    assert weights.cache_root() == tmp_path

    monkeypatch.delenv(weights.CACHE_ENV)
    assert weights.cache_root() == weights.DEFAULT_CACHE
