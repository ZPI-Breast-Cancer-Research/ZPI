"""segmentation/gate.py: the gate set, scoring one version, the checks (ADR 0009), no nnU-Net."""

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from workers.training.segmentation import gate
from workers.training.tests.factories import make_case, write_nifti, write_splits

SHAPE = (12, 12, 12)


def _cube(offset=0):
    mask = np.zeros(SHAPE, dtype=np.uint8)
    mask[2 + offset : 8 + offset, 2:8, 2:8] = 1
    return mask


def _test_set(root: Path, labels: dict[str, np.ndarray]) -> Path:
    """A dataset dir with imagesTs/labelsTs, like Dataset599_GATE or a run's Dataset6xx_AL."""
    for case_id, label in labels.items():
        for suffix in ("0000", "0001", "0002"):
            write_nifti(root / "imagesTs" / f"{case_id}_{suffix}.nii.gz", np.zeros(SHAPE, np.uint8))
        write_nifti(root / "labelsTs" / f"{case_id}.nii.gz", label)
    return root


class FakeModel:
    """Predicts the mask given per case, writes it as NnUnetModel does (label + probabilities)."""

    def __init__(self, masks: dict[str, np.ndarray]):
        self.masks = masks
        self.seen = []

    def predict(self, channels, out_dir, case_id):
        self.seen.append((case_id, [Path(c).name for c in channels]))
        label = write_nifti(out_dir / f"{case_id}.nii.gz", self.masks[case_id])
        probabilities = out_dir / f"{case_id}_probabilities.nii.gz"
        probabilities.touch()
        return SimpleNamespace(label_path=label, probabilities_path=probabilities)


def test_the_gate_set_is_the_official_test_cases_the_base_did_not_train_on():
    splits = {"DUKE_1": "test", "DUKE_2": "test", "DUKE_3": "train", "ISPY_4": "test"}

    ids = gate.gate_case_ids(splits, base_fold_train=["DUKE_2", "DUKE_3"])

    assert ids == ["DUKE_1", "ISPY_4"]


def test_build_set_makes_dataset599_with_test_folders(tmp_path):
    root = tmp_path / "mamamia"
    for case_id in ("DUKE_1", "DUKE_2", "ISPY_4"):
        make_case(root, case_id)
    split = write_splits(
        tmp_path / "split.csv", [("DUKE_1", "test"), ("DUKE_2", "test"), ("ISPY_4", "train")]
    )
    base_splits = tmp_path / "splits_final.json"
    base_splits.write_text(json.dumps([{"train": ["DUKE_2"], "val": []}]), encoding="utf-8")

    dataset_dir, cases, problems = gate.build_gate_set(
        root, split, base_splits, tmp_path / "raw", tmp_path / "work"
    )

    assert dataset_dir == tmp_path / "raw" / "Dataset599_GATE"
    assert (cases, problems) == (1, [])
    assert sorted(p.name for p in (dataset_dir / "labelsTs").iterdir()) == ["DUKE_1.nii.gz"]
    assert len(list((dataset_dir / "imagesTs").iterdir())) == 3


def test_a_limited_gate_set_is_the_same_subset_every_time(tmp_path):
    cases = _test_set(tmp_path / "set", {f"DUKE_{i:02d}": _cube() for i in range(10)})

    first = gate.test_case_ids(cases, limit=4)

    assert len(first) == 4 and first == gate.test_case_ids(cases, limit=4)
    assert len(gate.test_case_ids(cases)) == 10
    assert gate.set_label(cases, 4) == "set (4)"


def test_a_version_is_scored_with_the_evaluation_script(tmp_path):
    cases = _test_set(tmp_path / "set", {"DUKE_1": _cube(), "DUKE_2": _cube()})
    model = FakeModel({"DUKE_1": _cube(), "DUKE_2": np.zeros(SHAPE, np.uint8)})  # one missed
    progress = []

    summary = gate.predict_and_score(
        model, cases, ["DUKE_1", "DUKE_2"], tmp_path / "out", lambda *p: progress.append(p)
    )

    assert summary["overall"]["dice_mean"] == 0.5
    assert summary["overall"]["n_hd95"] == 1  # the missed lesion has no HD95
    assert gate.read_overall(tmp_path / "out")["n"] == 2
    assert gate.read_case_dice(tmp_path / "out") == {"DUKE_1": 1.0, "DUKE_2": 0.0}
    assert progress == [(1, 2), (2, 2)]
    assert model.seen[0] == (
        "DUKE_1",
        ["DUKE_1_0000.nii.gz", "DUKE_1_0001.nii.gz", "DUKE_1_0002.nii.gz"],
    )
    assert not list((tmp_path / "out" / "masks").glob("*_probabilities*"))


def test_dice_within_the_margin_passes():
    assert gate.dice_not_lower("dice_not_lower", 0.755, 0.76, 0.01).passed is True
    assert gate.dice_not_lower("dice_not_lower", 0.74, 0.76, 0.01).passed is False
    assert gate.dice_not_lower("dice_not_lower", 0.80, 0.76, 0.01).passed is True


def test_a_check_without_cases_is_not_computed_and_does_not_block():
    check = gate.dice_not_lower("hospital_dice_not_lower", None, None, 0.01)

    assert check.passed is None
    assert gate.passed([check, gate.dice_not_lower("dice_not_lower", 0.8, 0.7, 0.01)])


def test_the_largest_drop_names_the_study():
    base = {"study_3": 0.9, "study_7": 0.8, "study_9": 0.5}
    candidate = {"study_3": 0.88, "study_7": 0.6, "study_9": 0.7}

    check = gate.no_large_drop(candidate, base, max_drop=0.1)

    assert check.as_api() == {
        "rule": "no_large_drop",
        "threshold": 0.1,
        "value": pytest.approx(0.2),
        "baseline": None,
        "studyNumber": "7",
        "passed": False,
    }


def test_no_study_worse_shows_no_drop():
    check = gate.no_large_drop({"study_1": 0.9}, {"study_1": 0.8}, max_drop=0.1)
    assert (check.value, check.passed) == (0.0, True)


def test_the_reason_lists_only_the_failed_conditions():
    checks = [
        gate.dice_not_lower("dice_not_lower", 0.70, 0.76, 0.01),
        gate.dice_not_lower("hospital_dice_not_lower", 0.80, 0.78, 0.01),
        gate.no_large_drop({"study_7": 0.5}, {"study_7": 0.8}, 0.1),
    ]

    reason = gate.failure_reason(checks)

    assert not gate.passed(checks)
    assert "MAMA-MIA 0.7 wobec 0.76" in reason
    assert "badanie 7 traci 0.3" in reason
    assert "szpitala" not in reason
