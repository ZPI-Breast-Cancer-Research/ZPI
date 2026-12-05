"""finetuning.fine_tune with the database (ADR 0008): nnU-Net, MinIO and the GPU replaced by
fakes; model.json, the registry row and the run's end are real."""

import json
from pathlib import Path

import pytest

from workers.training.segmentation.export import RunDataset
from workers.training.segmentation.finetune import FineTuneError
from workers.training.tests.factories import make_trainer_dir

pytestmark = pytest.mark.django_db


def _base_version(tmp_path, status="production", folds=(0,)):
    """A published base version and its folder as fetch_version leaves it in the cache."""
    from mlops.models import ModelVersion

    folder = make_trainer_dir(tmp_path / "cache", folds=folds)
    (folder / "plans.json").write_text(
        json.dumps({"dataset_name": "Dataset502_DCE3", "configurations": {"3d_fullres": {}}}),
        encoding="utf-8",
    )
    spec = {
        "backend": "nnunet",
        "name": "Dataset502_DCE3",
        "version": "502-v1",
        "channels": ["pre", "post1", "post2"],
        "options": {"folds": [0], "tile_step_size": 0.75, "disable_tta": True},
    }
    (folder / "model.json").write_text(json.dumps(spec), encoding="utf-8")
    version = ModelVersion.objects.create(
        module="seg",
        version="502-v1",
        name="Dataset502_DCE3",
        status=status,
        weights_uri="s3://models/seg/502-v1/",
    )
    return version, folder


@pytest.fixture
def env(monkeypatch, tmp_path):
    """fine_tune with fakes for the registry download, nnU-Net commands, training and upload."""
    from mlops.publishing import register_version

    from workers.segmentation.models.base import read_model_info
    from workers.training import finetuning
    from workers.training.segmentation import model_spec

    # where nnU-Net finds nnUNetTrainer_FineTune (nnUNet_extTrainer) is model_spec's check, with
    # its own tests; here it would depend on nnU-Net being installed and the variable being set
    monkeypatch.setattr(model_spec, "_find_trainer", lambda name: True)

    calls = {"commands": [], "train": [], "published": []}
    state = {"base_dir": None, "fail_training": None, "gate": None}

    def train(dataset_id, init, work_dir, on_progress):
        """What nnU-Net leaves in nnUNet_results after fold 0."""
        calls["train"].append((dataset_id, init))
        if state["fail_training"]:
            raise state["fail_training"]
        on_progress(25, 50)
        on_progress(50, 50)
        trained = make_trainer_dir(tmp_path / "trained")
        target = finetuning.results_dir(tmp_path / "results", f"Dataset{dataset_id}_AL")
        target.parent.mkdir(parents=True)
        trained.rename(target)

    def publish(results, published_by):
        info = read_model_info(results)  # the worker must be able to read what was written
        uri = f"s3://models/seg/{info.version}/"
        register_version(
            version=info.version, name=info.name, weights_uri=uri, published_by=published_by
        )
        calls["published"].append((results, published_by))
        return uri

    monkeypatch.setattr(finetuning, "_fetch_base", lambda run: state["base_dir"])
    monkeypatch.setattr(
        finetuning, "run_command", lambda command, log: calls["commands"].append(command)
    )
    monkeypatch.setattr(finetuning, "train", train)
    monkeypatch.setattr(finetuning, "_publish", publish)

    def evaluate_run(run, base_dir, results, dataset, work_dir, heartbeat):
        heartbeat()
        if isinstance(state["gate"], Exception):
            raise state["gate"]
        return state["gate"]

    monkeypatch.setattr(finetuning.gating, "evaluate_run", evaluate_run)
    return finetuning, calls, state


def _run(base, user=None):
    from mlops.models import TrainingRun

    return TrainingRun.objects.create(
        version="502-v1-r7", status="running", base_version=base, requested_by=user
    )


def _fine_tune(finetuning, run, tmp_path):
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    raw = tmp_path / "raw" / "Dataset607_AL"  # as the export leaves it
    raw.mkdir(parents=True, exist_ok=True)
    (raw / "dataset.json").write_text('{"numTraining": 112}', encoding="utf-8")
    dataset = RunDataset(607, raw, Path("s"), 12, 3, 50, 50)
    return finetuning.fine_tune(run.pk, dataset, work, tmp_path / "pre", tmp_path / "results")


def test_a_successful_fine_tuning_publishes_a_new_version_and_ends_the_run(env, tmp_path):
    from django.contrib.auth import get_user_model

    finetuning, calls, state = env
    base, state["base_dir"] = _base_version(tmp_path)
    user = get_user_model().objects.create_user(username="admin1", password="x")
    run = _run(base, user)

    version = _fine_tune(finetuning, run, tmp_path)

    run.refresh_from_db()
    base.refresh_from_db()
    assert run.status == "succeeded" and run.result_version == version
    assert version.version == "502-v1-r7" and version.status == "new"
    assert version.weights_uri == "s3://models/seg/502-v1-r7/"
    assert base.status == "production"  # the model in use does not change
    assert calls["published"][0][1] == "admin1"
    assert calls["train"] == [(607, state["base_dir"] / "fold_0" / "checkpoint_final.safetensors")]


def test_the_new_version_runs_like_the_base_and_says_where_it_comes_from(env, tmp_path):
    finetuning, calls, state = env
    base, state["base_dir"] = _base_version(tmp_path)
    run = _run(base)

    _fine_tune(finetuning, run, tmp_path)

    results = calls["published"][0][0]
    spec = json.loads((results / "model.json").read_text(encoding="utf-8"))
    assert spec["version"] == "502-v1-r7"
    assert spec["name"] == "Dataset502_DCE3"
    assert spec["options"] == {"folds": [0], "tile_step_size": 0.75, "disable_tta": True}
    assert spec["source"]["base_version"] == "502-v1"
    assert spec["source"]["training_run"] == run.pk
    assert calls["published"][0][1] == "system"  # nobody requested it


def test_the_base_plans_go_to_the_run_dataset_before_preprocessing(env, tmp_path):
    finetuning, calls, state = env
    base, state["base_dir"] = _base_version(tmp_path)

    _fine_tune(finetuning, _run(base), tmp_path)

    plans = json.loads((tmp_path / "pre" / "Dataset607_AL" / "nnUNetPlans.json").read_text())
    assert plans["dataset_name"] == "Dataset607_AL"
    assert (tmp_path / "pre" / "Dataset607_AL" / "dataset.json").exists()
    assert [c[0] for c in calls["commands"]] == [
        "nnUNetv2_extract_fingerprint",
        "nnUNetv2_preprocess",
    ]


def test_training_progress_reaches_the_run(env, tmp_path):
    finetuning, calls, state = env
    base, state["base_dir"] = _base_version(tmp_path)
    run = _run(base)

    _fine_tune(finetuning, run, tmp_path)

    run.refresh_from_db()
    assert (run.epoch, run.epochs) == (50, 50)
    assert run.heartbeat_at is not None


def test_without_a_base_version_there_is_nothing_to_fine_tune(env):
    finetuning, _, _ = env
    run = _run(None)

    with pytest.raises(FineTuneError, match="brak wersji bazowej"):
        finetuning.check_base(run.pk)


def test_a_base_version_without_fold_0_is_refused(env, tmp_path):
    finetuning, calls, state = env
    base, state["base_dir"] = _base_version(tmp_path, folds=(1,))

    with pytest.raises(FineTuneError, match="nie ma foldu 0"):
        _fine_tune(finetuning, _run(base), tmp_path)
    assert calls["train"] == []


def test_a_failed_training_publishes_nothing(env, tmp_path):
    from mlops.models import ModelVersion

    finetuning, calls, state = env
    base, state["base_dir"] = _base_version(tmp_path)
    state["fail_training"] = FineTuneError("training failed (1): CUDA out of memory")
    run = _run(base)

    with pytest.raises(FineTuneError, match="CUDA out of memory"):
        _fine_tune(finetuning, run, tmp_path)
    assert calls["published"] == []
    assert not ModelVersion.objects.filter(version="502-v1-r7").exists()
    run.refresh_from_db()
    assert run.status == "running"  # training.run turns the error into failed


def test_a_run_stopped_during_training_publishes_nothing(env, tmp_path):
    from mlops.training_runs import RunEnded

    finetuning, calls, state = env
    base, state["base_dir"] = _base_version(tmp_path)
    run = _run(base)
    run.status = "cancelled"
    run.save()

    with pytest.raises(RunEnded):
        _fine_tune(finetuning, run, tmp_path)
    assert calls["published"] == []


def _gate_result(passed):
    from workers.training.gating import GateResult, Scores
    from workers.training.segmentation import gate

    check = gate.dice_not_lower("dice_not_lower", 0.76 if passed else 0.60, 0.76, 0.01)
    return GateResult(
        checks=[check],
        passed=passed,
        dataset="Dataset599_GATE (130)",
        candidate=Scores(check.value, 9.0, 130),
        base=Scores(0.76, 8.0, 130),
        base_computed=True,
        hospital=None,
        hospital_base=None,
    )


def test_a_failed_gate_publishes_the_version_rejected_with_its_scores(env, tmp_path):
    finetuning, calls, state = env
    base, state["base_dir"] = _base_version(tmp_path)
    state["gate"] = _gate_result(passed=False)
    run = _run(base)

    version = _fine_tune(finetuning, run, tmp_path)

    version.refresh_from_db()
    run.refresh_from_db()
    assert version.status == "rejected"
    assert version.metrics["dice"] == 0.6 and version.dataset == "Dataset599_GATE (130)"
    assert "Bramka jakości niespełniona" in version.reason
    assert run.status == "succeeded"  # training and evaluation worked; the version did not pass


def test_a_passed_gate_leaves_the_version_new_and_scores_the_base(env, tmp_path):
    finetuning, calls, state = env
    base, state["base_dir"] = _base_version(tmp_path)
    state["gate"] = _gate_result(passed=True)

    version = _fine_tune(finetuning, _run(base), tmp_path)

    version.refresh_from_db()
    base.refresh_from_db()
    assert version.status == "new" and version.gate[0]["passed"] is True
    assert base.metrics["dice"] == 0.76 and base.dataset == "Dataset599_GATE (130)"


def test_a_failed_evaluation_publishes_nothing(env, tmp_path):
    from mlops.models import ModelVersion

    from workers.training.segmentation.finetune import GateError

    finetuning, calls, state = env
    base, state["base_dir"] = _base_version(tmp_path)
    state["gate"] = GateError("ocena candidate failed (1): CUDA out of memory")

    with pytest.raises(GateError):
        _fine_tune(finetuning, _run(base), tmp_path)
    assert calls["published"] == []
    assert not ModelVersion.objects.filter(version="502-v1-r7").exists()
