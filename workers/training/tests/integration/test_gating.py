"""gating.py with the database (ADR 0009): the scoring processes replaced by a fake that writes
their reports; the checks, the registry rows and the reuse of the base's score are real."""

import csv
import json
from pathlib import Path

import pytest

from workers.training.segmentation.export import RunDataset
from workers.training.segmentation.finetune import GateError

pytestmark = pytest.mark.django_db

# Dice per case of each version on each set
SCORES = {
    ("base", "Dataset599_GATE"): {"DUKE_1": 0.80, "DUKE_2": 0.72},
    ("candidate", "Dataset599_GATE"): {"DUKE_1": 0.79, "DUKE_2": 0.71},
    ("base", "Dataset607_AL"): {"study_3": 0.60, "study_4": 0.70},
    ("candidate", "Dataset607_AL"): {"study_3": 0.75, "study_4": 0.68},
}


@pytest.fixture
def env(monkeypatch, tmp_path):
    from workers.training import gating

    calls = []
    scores = {key: dict(value) for key, value in SCORES.items()}

    def score_version(model_dir, cases_dir, out, work_dir, heartbeat, limit=0):
        """What gate.py predict leaves: summary.json and per_case.csv."""
        calls.append((model_dir.name, cases_dir.name, limit))
        heartbeat()
        dice = scores[(model_dir.name, cases_dir.name)]
        out.mkdir(parents=True)
        mean = sum(dice.values()) / len(dice)
        overall = {"n": len(dice), "dice_mean": round(mean, 4), "hd95_mean": 9.5}
        (out / "summary.json").write_text(json.dumps({"overall": overall}), encoding="utf-8")
        with (out / "per_case.csv").open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["case_id", "collection", "size_bin_eval", "dice", "hd95", "status"])
            writer.writerows([case, "x", "", d, 9.5, "ok"] for case, d in dice.items())
        return out

    gate_set = tmp_path / "Dataset599_GATE"
    (gate_set / "labelsTs").mkdir(parents=True)
    for case in ("DUKE_1", "DUKE_2"):
        (gate_set / "labelsTs" / f"{case}.nii.gz").touch()
    monkeypatch.setattr(gating, "score_version", score_version)
    monkeypatch.setenv(gating.GATE_SET_ENV, str(gate_set))
    for name in (gating.GATE_CASES_ENV, gating.DICE_MARGIN_ENV, gating.MAX_DROP_ENV):
        monkeypatch.delenv(name, raising=False)
    return gating, calls, scores


def _versions():
    from mlops.models import ModelVersion, TrainingRun

    base = ModelVersion.objects.create(
        module="seg", version="502-v1", name="D", status="production", weights_uri="s3://b/"
    )
    candidate = ModelVersion.objects.create(module="seg", version="502-v1-r7", name="D")
    run = TrainingRun.objects.create(version="502-v1-r7", status="running", base_version=base)
    return run, base, candidate


def _dataset(tmp_path, test=2):
    return RunDataset(607, tmp_path / "Dataset607_AL", Path("s"), 5, test, 50, 50)


def _evaluate(gating, run, tmp_path, test=2):
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)
    return gating.evaluate_run(
        run, Path("base"), Path("candidate"), _dataset(tmp_path, test), work, lambda: None
    )


def test_a_candidate_as_good_as_the_base_passes_and_stays_new(env, tmp_path):
    gating, calls, _ = env
    run, base, candidate = _versions()

    result = _evaluate(gating, run, tmp_path)
    gating.apply(candidate, base, result)

    candidate.refresh_from_db()
    assert result.passed
    assert candidate.status == "new"
    assert candidate.metrics["dice"] == pytest.approx(0.75)
    assert candidate.metrics["hospital"]["base_dice"] == pytest.approx(0.65)
    assert (candidate.metrics_cases, candidate.dataset) == (2, "Dataset599_GATE (2)")
    assert [c["rule"] for c in candidate.gate] == [
        "dice_not_lower",
        "hospital_dice_not_lower",
        "no_large_drop",
    ]
    assert all(c["passed"] for c in candidate.gate)


def test_forgetting_on_mama_mia_rejects_the_version_with_the_reason(env, tmp_path):
    gating, _, scores = env
    scores[("candidate", "Dataset599_GATE")] = {"DUKE_1": 0.60, "DUKE_2": 0.62}
    run, base, candidate = _versions()

    gating.apply(candidate, base, _evaluate(gating, run, tmp_path))

    candidate.refresh_from_db()
    assert candidate.status == "rejected"
    assert "MAMA-MIA 0.61 wobec 0.76" in candidate.reason
    assert candidate.gate[0]["passed"] is False


def test_a_large_drop_on_one_hospital_study_rejects_and_names_it(env, tmp_path):
    gating, _, scores = env
    scores[("candidate", "Dataset607_AL")] = {"study_3": 0.95, "study_4": 0.45}
    run, base, candidate = _versions()

    result = _evaluate(gating, run, tmp_path)

    drop = result.checks[2].as_api()
    assert (drop["studyNumber"], drop["passed"]) == ("4", False)
    assert result.checks[1].passed is True  # the mean is still higher
    assert not result.passed


def test_without_hospital_test_cases_their_checks_do_not_block(env, tmp_path):
    gating, calls, _ = env
    run, _, _ = _versions()

    result = _evaluate(gating, run, tmp_path, test=0)

    assert result.passed and result.hospital is None
    assert [c.passed for c in result.checks] == [True, None, None]
    assert all(cases == "Dataset599_GATE" for _, cases, _ in calls)


def test_the_base_score_on_the_gate_set_is_computed_once(env, tmp_path):
    gating, calls, _ = env
    run, base, candidate = _versions()
    gating.apply(candidate, base, _evaluate(gating, run, tmp_path))
    base.refresh_from_db()
    assert base.dataset == "Dataset599_GATE (2)" and base.metrics["dice"] == pytest.approx(0.76)

    calls.clear()
    run.base_version = base
    _evaluate(gating, run, tmp_path / "second")

    assert ("base", "Dataset599_GATE", 0) not in calls
    assert ("base", "Dataset607_AL", 0) in calls  # the hospital set changes with the run


def test_a_limited_gate_set_is_named_by_its_size(env, tmp_path, monkeypatch):
    gating, calls, _ = env
    monkeypatch.setenv(gating.GATE_CASES_ENV, "1")
    run, _, _ = _versions()

    result = _evaluate(gating, run, tmp_path)

    assert result.dataset == "Dataset599_GATE (1)"
    assert ("candidate", "Dataset599_GATE", 1) in calls


def test_without_a_gate_set_there_is_no_gate(env, tmp_path, monkeypatch):
    gating, calls, _ = env
    monkeypatch.delenv(gating.GATE_SET_ENV)
    run, _, _ = _versions()

    assert _evaluate(gating, run, tmp_path) is None
    assert calls == []


def test_a_failed_scoring_passes_on(env, tmp_path, monkeypatch):
    gating, _, _ = env

    def broken(*args, **kwargs):
        raise GateError("ocena candidate failed (1): CUDA out of memory")

    monkeypatch.setattr(gating, "score_version", broken)
    run, _, _ = _versions()

    with pytest.raises(GateError, match="CUDA"):
        _evaluate(gating, run, tmp_path)
