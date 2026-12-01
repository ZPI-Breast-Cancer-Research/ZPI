"""Active learning without nnU-Net, GPU or a database: dataset layout, gate, model folder."""

import json
from pathlib import Path

import pytest

from workers.segmentation.channels import CHANNELS, channel_suffix
from workers.training.segmentation import al_dataset, finetune, gate


def _row(root: Path, case_id: str, split: str = "train") -> dict[str, str]:
    row = {"case_id": case_id, "split": split}
    for role in CHANNELS:
        path = root / "images" / f"{case_id}_{role}.nii.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        row[role] = str(path.relative_to(root))
    label = root / "labels" / f"{case_id}.nii.gz"
    label.parent.mkdir(parents=True, exist_ok=True)
    label.touch()
    row["label"] = str(label.relative_to(root))
    return row


def _app_case(tmp: Path, case_id: str, holdout: bool) -> al_dataset.AppCase:
    folder = tmp / "app" / case_id
    folder.mkdir(parents=True)
    images = {role: folder / f"{role}.nii.gz" for role in CHANNELS}
    for path in images.values():
        path.touch()
    label = folder / "label.nii.gz"
    label.touch()
    return al_dataset.AppCase(case_id, images, label, holdout)


@pytest.fixture
def layout(tmp_path):
    source = tmp_path / "mamamia"
    rows = [_row(source, f"duke_{i:03d}") for i in range(4)] + [_row(source, "duke_900", "test")]
    app = [_app_case(tmp_path, "app_1", False), _app_case(tmp_path, "app_2", True)]
    dataset_dir, splits = al_dataset.build(
        tmp_path / "raw", 601, source, rows, app, {"duke_000"}, oversample=3, copy_base=True
    )
    return dataset_dir, splits


def test_train_app_cases_are_oversampled_and_holdout_is_never_trained_on(layout):
    dataset_dir, splits = layout
    train, val = splits[0]["train"], splits[0]["val"]

    assert val == ["duke_000"]  # the base model's fold-0 validation, not trained on here either
    assert sorted(c for c in train if c.startswith("app_")) == ["app_1", "app_1_x1", "app_1_x2"]
    assert "app_2" not in train
    assert (dataset_dir / "imagesTs" / f"app_2_{channel_suffix('pre')}.nii.gz").exists()
    assert (dataset_dir / "labelsTs" / "app_2.nii.gz").exists()
    assert not (dataset_dir / "labelsTr" / "app_2.nii.gz").exists()


def test_mamamia_test_cases_stay_out_and_dataset_json_counts_imagesTr(layout):
    dataset_dir, splits = layout
    labels = sorted(p.name for p in (dataset_dir / "labelsTr").iterdir())
    spec = json.loads((dataset_dir / "dataset.json").read_text(encoding="utf-8"))

    assert "duke_900.nii.gz" not in labels  # the frozen test set is never touched
    assert spec["numTraining"] == len(labels) == 7  # 4 MAMA-MIA + 3 copies of app_1
    assert set(splits[0]["train"]) | set(splits[0]["val"]) == {
        name.removesuffix(".nii.gz") for name in labels
    }


def test_validation_cases_must_be_mamamia_train_cases(tmp_path):
    source = tmp_path / "mamamia"
    with pytest.raises(ValueError, match="not among the train cases"):
        al_dataset.build(
            tmp_path / "raw", 602, source, [_row(source, "a")], [], {"zzz"}, copy_base=True
        )


def test_dataset_id_outside_nnunet_range_is_refused():
    with pytest.raises(ValueError):
        al_dataset.dataset_dirname(1000)


def test_splits_are_written_for_nnunet(tmp_path):
    path = al_dataset.write_splits(tmp_path, [{"train": ["a"], "val": ["b"]}])
    assert json.loads(path.read_text(encoding="utf-8")) == [{"train": ["a"], "val": ["b"]}]


# --- gate ---


def _cmp(diff: float, low: float, high: float, n: int = 20) -> gate.Comparison:
    return gate.Comparison(
        n=n, candidate=0.8 + diff, baseline=0.8, diff=diff, ci_low=low, ci_high=high
    )


def test_paired_comparison_uses_only_cases_both_models_scored():
    result = gate.paired({"a": 0.9, "b": 0.7, "c": 0.5}, {"a": 0.8, "b": 0.7})

    assert result.n == 2
    assert result.diff == pytest.approx(0.05)
    assert result.ci_low <= result.diff <= result.ci_high


def test_paired_comparison_without_common_cases_is_none():
    assert gate.paired({"a": 1.0}, {"b": 1.0}) is None


def test_forgetting_on_mamamia_rejects():
    decision = gate.decide(_cmp(-0.05, -0.07, -0.03), _cmp(0.1, 0.05, 0.15))
    assert not decision.accepted
    assert "MAMA-MIA" in decision.reasons[0]


def test_clearly_worse_on_the_app_holdout_rejects():
    decision = gate.decide(_cmp(0.0, -0.01, 0.01), _cmp(-0.015, -0.03, -0.001))
    assert not decision.accepted  # the whole interval is below zero


def test_noise_on_the_app_holdout_is_accepted_with_a_note():
    decision = gate.decide(_cmp(0.0, -0.01, 0.01), _cmp(-0.01, -0.06, 0.04))
    assert decision.accepted
    assert "szumie" in decision.notes[0]


def test_too_small_holdout_is_only_noted():
    decision = gate.decide(_cmp(0.0, -0.01, 0.01), _cmp(-0.3, -0.5, -0.1, n=3))
    assert decision.accepted
    assert "3 przypadków" in decision.notes[0]


def test_no_mamamia_cases_rejects():
    assert not gate.decide(None, None).accepted


# --- model folder ---


def test_export_makes_a_folder_the_segmentation_worker_loads(tmp_path):
    from workers.segmentation.models.base import read_model_info

    result = tmp_path / "results"
    (result / "fold_0").mkdir(parents=True)
    for name in ("plans.json", "dataset.json", "dataset_fingerprint.json"):
        (result / name).write_text("{}", encoding="utf-8")
    (result / "fold_0" / "checkpoint_final.pth").write_bytes(b"weights")

    model_dir = finetune.export(
        result, tmp_path / "models" / "1.1.0", "dce3-al", "1.1.0", {"folds": [0]}
    )
    info = read_model_info(model_dir)

    assert (info.backend, info.name, info.version) == ("nnunet", "dce3-al", "1.1.0")
    assert info.channels == CHANNELS
    assert finetune.checkpoint(model_dir).read_bytes() == b"weights"
    assert finetune.model_options(model_dir) == {"folds": [0]}
