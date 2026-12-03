"""The files of a model version to publish and their manifest (segmentation/publish.py)."""

import json
from pathlib import Path

import pytest

from workers.training.tests.factories import make_trainer_dir


def _publishable(root: Path, folds=(0,)) -> Path:
    """A trainer folder with model.json and checkpoints that have content, so their sums differ."""
    results = make_trainer_dir(root, folds=folds)
    model = {"backend": "nnunet", "version": "502-v1", "source": {"nnunet_version": "2.9.0"}}
    (results / "model.json").write_text(json.dumps(model), encoding="utf-8")
    for fold in folds:
        (results / f"fold_{fold}" / "checkpoint_final.safetensors").write_bytes(f"w{fold}".encode())
    return results


def test_publish_lists_only_what_the_worker_loads(tmp_path):
    from workers.training.segmentation import publish

    results = _publishable(tmp_path)
    (results / "fold_0" / "checkpoint_best.safetensors").write_bytes(b"best")
    (results / "fold_0" / "progress.png").write_bytes(b"png")

    keys = [f.key for f in publish.files_to_publish(results, [0])]

    assert keys == [
        "model.json",
        "plans.json",
        "dataset.json",
        "fold_0/checkpoint_final.safetensors",
    ]


def test_publish_keeps_each_fold_in_its_own_folder(tmp_path):
    from workers.training.segmentation import publish

    results = _publishable(tmp_path, folds=(0, 1))

    files = publish.files_to_publish(results, [0, 1, 0])

    checkpoints = [f.key for f in files if f.key.startswith("fold_")]
    assert checkpoints == [
        "fold_0/checkpoint_final.safetensors",
        "fold_1/checkpoint_final.safetensors",
    ]
    assert files[-1].local == results / "fold_1" / "checkpoint_final.safetensors"


def test_publish_names_every_missing_file_at_once(tmp_path):
    from workers.training.segmentation import publish

    results = _publishable(tmp_path)
    (results / "plans.json").unlink()

    with pytest.raises(publish.PublishError) as error:
        publish.files_to_publish(results, [0, 1])
    assert "plans.json" in str(error.value)
    assert "fold_1" in str(error.value)


def test_publish_sum_matches_hashlib_past_one_block(tmp_path):
    import hashlib

    from workers.training.segmentation import publish

    path = tmp_path / "big.bin"
    path.write_bytes(bytes(range(256)) * 20_000)  # ~5 MB, more than one read block

    assert publish.sha256(path) == hashlib.sha256(path.read_bytes()).hexdigest()


def test_publish_manifest_lists_sorted_files_with_sums_and_sizes(tmp_path):
    from datetime import UTC, datetime

    from workers.training.segmentation import publish

    results = _publishable(tmp_path, folds=(1, 0))
    files = publish.files_to_publish(results, [1, 0])
    when = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

    manifest = publish.build_manifest("502-v1", files, created_at=when)

    paths = [entry["path"] for entry in manifest["files"]]
    assert paths == sorted(paths)
    key = "fold_0/checkpoint_final.safetensors"
    checkpoint = next(e for e in manifest["files"] if e["path"] == key)
    assert checkpoint["size"] == 2
    assert checkpoint["sha256"] == publish.sha256(results.joinpath(*key.split("/")))
    assert manifest["nnunet_version"] == "2.9.0"  # from model.json, not from what is installed
    assert manifest["created_at"] == "2026-12-01T12:00:00+00:00"


def test_publish_same_files_ignores_the_date_but_not_a_changed_byte(tmp_path):
    from datetime import UTC, datetime

    from workers.training.segmentation import publish

    results = _publishable(tmp_path)
    files = publish.files_to_publish(results, [0])
    first = publish.build_manifest("502-v1", files, created_at=datetime(2026, 1, 1, tzinfo=UTC))
    retry = publish.build_manifest("502-v1", files, created_at=datetime(2026, 2, 1, tzinfo=UTC))
    (results / "fold_0" / "checkpoint_final.safetensors").write_bytes(b"w9")
    changed = publish.build_manifest("502-v1", files)

    assert publish.same_files(first, retry)
    assert not publish.same_files(first, changed)


def test_publish_manifest_bytes_are_stable(tmp_path):
    from workers.training.segmentation import publish

    files = publish.files_to_publish(_publishable(tmp_path), [0])
    manifest = publish.build_manifest("502-v1", files)
    stored = publish.manifest_bytes(manifest)

    assert publish.manifest_bytes(json.loads(stored)) == stored


def test_publish_prefix_is_one_folder_per_version():
    from workers.training.segmentation import publish

    assert publish.weights_prefix("502-v1") == "seg/502-v1/"
    with pytest.raises(publish.PublishError):
        publish.weights_prefix("../502")
