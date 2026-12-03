"""Publishing a trained folder to MinIO (ADR 0005), with storage replaced by an in-memory bucket.

Needs backend/ on the path for common.storage (worker-training has it):
    PYTHONPATH=.:backend pytest workers/training/tests
"""

import json
from pathlib import Path

import pytest

from workers.training import publishing as pub
from workers.training.segmentation import model_spec as ms
from workers.training.segmentation.publish import MANIFEST, PublishError
from workers.training.tests.factories import make_trainer_dir

PREFIX = "seg/502-v1/"
URI = "s3://models/seg/502-v1/"
INFERENCE_KEYS = sorted(
    PREFIX + key
    for key in (
        "model.json",
        "plans.json",
        "dataset.json",
        "fold_0/checkpoint_final.safetensors",
        MANIFEST,
    )
)


def _trained(root: Path, version: str = "502-v1", weights: bytes = b"w0") -> Path:
    """A trainer folder as nnU-Net leaves it, with what publishing must leave out, and model.json
    written by model_spec."""
    results = make_trainer_dir(root)
    (results / "fold_0" / "checkpoint_final.safetensors").write_bytes(weights)
    (results / "fold_0" / "checkpoint_best.safetensors").write_bytes(b"best")
    (results / "fold_0" / "validation").mkdir()
    (results / "fold_0" / "validation" / "case.nii.gz").write_bytes(b"pred")
    ms.write_model_spec(results, ms.build_model_spec(results, version, [0]))
    return results


class FakeBucket:
    """The storage functions publishing uses, over a dict; `writes` keeps the order."""

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.writes: list[str] = []
        self.deleted: list[str] = []

    def list_keys(self, bucket, prefix):
        return sorted(k for k in self.objects if k.startswith(prefix))

    def get_bytes(self, bucket, key):
        return self.objects[key]

    def put_bytes(self, data, bucket, key, content_type=None):
        self.objects[key] = data
        self.writes.append(key)

    def upload_file(self, path, bucket, key):
        self.put_bytes(Path(path).read_bytes(), bucket, key)

    def delete_prefix(self, bucket, prefix):
        keys = self.list_keys(bucket, prefix)
        for key in keys:
            del self.objects[key]
        self.deleted.append(prefix)
        return len(keys)


class FakeRegistry:
    """check_version_free / register_version without a database."""

    def __init__(self, taken: bool = False):
        self.taken = taken
        self.registered: list[dict] = []

    def check(self, version):
        if self.taken:
            raise VersionTaken(version)

    def register(self, **row):
        self.registered.append(row)


class VersionTaken(Exception):
    pass


@pytest.fixture
def bucket(monkeypatch):
    fake = FakeBucket()
    for name in ("list_keys", "get_bytes", "put_bytes", "upload_file", "delete_prefix"):
        monkeypatch.setattr(pub, name, getattr(fake, name))
    return fake


@pytest.fixture
def registry(monkeypatch):
    fake = FakeRegistry()
    monkeypatch.setattr(pub, "_registry", lambda: (fake.check, fake.register))
    return fake


def test_a_folder_without_the_checkpoint_uploads_nothing(tmp_path, bucket, registry):
    # Arrange
    results = _trained(tmp_path)
    (results / "fold_0" / "checkpoint_final.safetensors").unlink()

    # Act
    with pytest.raises(PublishError, match="checkpoint_final.safetensors"):
        pub.publish(results, "jlizak")

    # Assert
    assert bucket.objects == {}
    assert registry.registered == []


def test_a_folder_without_model_json_is_refused(tmp_path, bucket, registry):
    # Arrange
    results = _trained(tmp_path)
    (results / "model.json").unlink()

    # Act / Assert
    with pytest.raises(PublishError, match="model.json"):
        pub.publish(results, "jlizak")
    assert bucket.objects == {}


def test_only_the_inference_files_and_the_manifest_are_uploaded(tmp_path, bucket, registry):
    # Act
    pub.publish(_trained(tmp_path), "jlizak")

    # Assert
    assert sorted(bucket.objects) == INFERENCE_KEYS


def test_the_manifest_is_uploaded_last(tmp_path, bucket, registry):
    # Act
    pub.publish(_trained(tmp_path), "jlizak")

    # Assert
    assert bucket.writes[-1] == PREFIX + MANIFEST
    manifest = json.loads(bucket.objects[PREFIX + MANIFEST])
    assert manifest["version"] == "502-v1"
    assert len(manifest["files"]) == len(INFERENCE_KEYS) - 1


def test_publish_registers_the_uri_and_the_name_from_model_json(tmp_path, bucket, registry):
    # Act
    uri = pub.publish(_trained(tmp_path), "jlizak")

    # Assert
    assert uri == URI
    assert registry.registered == [
        {
            "version": "502-v1",
            "name": "Dataset502_DCE3",
            "weights_uri": URI,
            "published_by": "jlizak",
        }
    ]


def test_remote_state_empty_partial_complete(bucket):
    # Arrange / Act / Assert
    assert pub.remote_state("models", PREFIX) == (pub.RemoteState.EMPTY, None)

    bucket.objects[PREFIX + "plans.json"] = b"{}"
    assert pub.remote_state("models", PREFIX) == (pub.RemoteState.PARTIAL, None)

    bucket.objects[PREFIX + MANIFEST] = b'{"version": "502-v1"}'
    assert pub.remote_state("models", PREFIX) == (pub.RemoteState.COMPLETE, {"version": "502-v1"})


def test_another_version_with_a_longer_name_is_not_seen(bucket):
    # Arrange: seg/502-v10/ must not count as seg/502-v1/
    bucket.objects["seg/502-v10/" + MANIFEST] = b"{}"

    # Act / Assert
    assert pub.remote_state("models", PREFIX) == (pub.RemoteState.EMPTY, None)


def test_a_partial_upload_is_replaced(tmp_path, bucket, registry):
    # Arrange: an interrupted upload left a checkpoint and no manifest
    bucket.objects[PREFIX + "fold_0/checkpoint_final.safetensors"] = b"cut"
    bucket.objects[PREFIX + "stray.bin"] = b"x"

    # Act
    pub.publish(_trained(tmp_path), "jlizak")

    # Assert
    assert bucket.deleted == [PREFIX]
    assert sorted(bucket.objects) == INFERENCE_KEYS
    assert bucket.objects[PREFIX + "fold_0/checkpoint_final.safetensors"] == b"w0"


def test_a_retry_of_a_complete_version_with_the_same_files_uploads_nothing(
    tmp_path, bucket, registry
):
    # Arrange: published, but the row was not created (crash before step 6)
    results = _trained(tmp_path)
    pub.publish(results, "jlizak")
    registry.registered.clear()
    bucket.writes.clear()

    # Act
    uri = pub.publish(results, "jlizak")

    # Assert
    assert bucket.writes == []
    assert uri == URI
    assert len(registry.registered) == 1


def test_a_complete_version_with_other_files_is_refused(tmp_path, bucket, registry):
    # Arrange
    pub.publish(_trained(tmp_path / "a", weights=b"first"), "jlizak")
    before = dict(bucket.objects)
    registry.registered.clear()

    # Act
    with pytest.raises(PublishError, match="other files"):
        pub.publish(_trained(tmp_path / "b", weights=b"second"), "jlizak")

    # Assert
    assert bucket.objects == before
    assert registry.registered == []


def test_a_taken_name_in_the_database_uploads_nothing(tmp_path, bucket, registry):
    # Arrange
    registry.taken = True

    # Act
    with pytest.raises(VersionTaken):
        pub.publish(_trained(tmp_path), "jlizak")

    # Assert
    assert bucket.objects == {}
