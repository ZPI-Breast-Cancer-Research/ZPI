"""segmentation/finetune.py: the nnU-Net steps of a fine-tuning run (ADR 0008), without nnU-Net."""

import json
import sys
import time

import pytest

from workers.training.segmentation import finetune
from workers.training.segmentation.finetune import FineTuneError


def _base_plans(tmp_path):
    plans = {
        "dataset_name": "Dataset502_DCE3",
        "plans_name": "nnUNetPlans",
        "configurations": {"3d_fullres": {"patch_size": [64, 128, 128]}},
        "foreground_intensity_properties_per_channel": {"0": {"mean": 1.0}},
    }
    path = tmp_path / "base" / "plans.json"
    path.parent.mkdir()
    path.write_text(json.dumps(plans), encoding="utf-8")
    return path, plans


def _raw(tmp_path):
    raw = tmp_path / "raw" / "Dataset607_AL"
    raw.mkdir(parents=True)
    (raw / "dataset.json").write_text('{"numTraining": 101}', encoding="utf-8")
    return raw


def test_the_base_plans_become_the_plans_of_the_run_dataset(tmp_path):
    base, plans = _base_plans(tmp_path)

    path = finetune.transfer_plans(base, _raw(tmp_path), tmp_path / "pre" / "Dataset607_AL")

    assert path == tmp_path / "pre" / "Dataset607_AL" / "nnUNetPlans.json"
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written == {**plans, "dataset_name": "Dataset607_AL"}


def test_the_raw_dataset_json_goes_next_to_the_plans_for_preprocessing(tmp_path):
    base, _ = _base_plans(tmp_path)

    finetune.transfer_plans(base, _raw(tmp_path), tmp_path / "pre" / "Dataset607_AL")

    copied = tmp_path / "pre" / "Dataset607_AL" / "dataset.json"
    assert json.loads(copied.read_text(encoding="utf-8")) == {"numTraining": 101}


def test_a_raw_dataset_without_dataset_json_is_refused(tmp_path):
    base, _ = _base_plans(tmp_path)

    with pytest.raises(FineTuneError, match="dataset.json"):
        finetune.transfer_plans(base, tmp_path / "missing", tmp_path / "pre" / "Dataset607_AL")


def test_plans_without_3d_fullres_are_refused(tmp_path):
    base, plans = _base_plans(tmp_path)
    base.write_text(json.dumps({**plans, "configurations": {"2d": {}}}), encoding="utf-8")

    with pytest.raises(FineTuneError, match="3d_fullres"):
        finetune.transfer_plans(base, _raw(tmp_path), tmp_path / "pre" / "Dataset607_AL")


def test_preprocessing_uses_the_transferred_plans_and_3d_fullres_only():
    fingerprint, preprocess = finetune.preprocess_commands(607, 4)

    assert fingerprint == ["nnUNetv2_extract_fingerprint", "-d", "607", "-np", "4"]
    assert preprocess[:3] == ["nnUNetv2_preprocess", "-d", "607"]
    assert preprocess[preprocess.index("-plans_name") + 1] == "nnUNetPlans"
    assert preprocess[preprocess.index("-c") + 1] == "3d_fullres"


def test_the_trained_folder_is_the_fine_tune_trainer_folder(tmp_path):
    assert finetune.results_dir(tmp_path, "Dataset607_AL") == (
        tmp_path / "Dataset607_AL" / "nnUNetTrainer_FineTune__nnUNetPlans__3d_fullres"
    )


def test_progress_before_the_first_epoch_is_unknown(tmp_path):
    assert finetune.read_progress(tmp_path / "missing.json") == (None, None)
    (tmp_path / "half.json").write_text('{"epo', encoding="utf-8")
    assert finetune.read_progress(tmp_path / "half.json") == (None, None)
    (tmp_path / "p.json").write_text('{"epoch": 3, "epochs": 50}', encoding="utf-8")
    assert finetune.read_progress(tmp_path / "p.json") == (3, 50)


def test_a_failed_command_reports_the_end_of_its_output(tmp_path):
    command = [sys.executable, "-c", "import sys; print('no such dataset'); sys.exit(3)"]

    with pytest.raises(FineTuneError, match="failed \\(3\\).*no such dataset"):
        finetune.run_command(command, tmp_path / "log")


def _fake_training(monkeypatch, script):
    """train() runs `script` instead of nnU-Net; it gets the progress file as argv[1]."""
    monkeypatch.setattr(
        finetune,
        "training_command",
        lambda dataset_id, init, progress: [sys.executable, "-c", script, str(progress)],
    )


EPOCHS_SCRIPT = """
import json, sys, time
for epoch in (1, 2):
    time.sleep(0.2)
    open(sys.argv[1], "w").write(json.dumps({"epoch": epoch, "epochs": 2}))
"""


def test_training_progress_is_reported_until_the_process_ends(tmp_path, monkeypatch):
    _fake_training(monkeypatch, EPOCHS_SCRIPT)
    seen = []

    finetune.train(607, tmp_path / "ckpt", tmp_path, lambda *p: seen.append(p), poll_seconds=0.05)

    assert seen[-1] == (2, 2)
    assert (None, None) in seen or (1, 2) in seen  # heartbeats while it ran


def test_a_failed_training_reports_the_end_of_its_output(tmp_path, monkeypatch):
    _fake_training(monkeypatch, "import sys; print('CUDA out of memory'); sys.exit(1)")

    with pytest.raises(FineTuneError, match="CUDA out of memory"):
        finetune.train(607, tmp_path / "ckpt", tmp_path, lambda *p: None, poll_seconds=0.05)


def test_a_stopped_run_stops_the_training_process(tmp_path, monkeypatch):
    _fake_training(monkeypatch, "import time; time.sleep(60)")

    class Stopped(Exception):
        pass

    def stop(*progress):
        raise Stopped

    started = time.monotonic()
    with pytest.raises(Stopped):
        finetune.train(607, tmp_path / "ckpt", tmp_path, stop, poll_seconds=0.05)
    assert time.monotonic() - started < 10  # terminated, not waited for


def test_the_training_process_refuses_without_enough_gpu_memory(monkeypatch, capsys):
    def busy(min_mb):
        raise FineTuneError("GPU zajęte: wolne 1500 MB, potrzeba 6000 MB")

    monkeypatch.setattr(finetune, "check_gpu", busy)

    code = finetune.main(["--dataset-id", "607", "--init", "c", "--progress", "p"])

    assert code == 2
    assert "GPU zajęte" in capsys.readouterr().err


ENV_SCRIPT = """
import json, os, sys
open(sys.argv[1], "w").write(json.dumps({"epoch": 1, "epochs": 1}))
print("compile=" + os.environ.get("nnUNet_compile", "unset"))
"""


def test_training_does_not_compile_the_network_unless_asked(tmp_path, monkeypatch):
    _fake_training(monkeypatch, ENV_SCRIPT)
    monkeypatch.delenv("nnUNet_compile", raising=False)

    finetune.train(607, tmp_path / "ckpt", tmp_path, lambda *p: None, poll_seconds=0.05)
    assert "compile=false" in (tmp_path / "train.log").read_text(encoding="utf-8")

    monkeypatch.setenv("nnUNet_compile", "true")
    finetune.train(607, tmp_path / "ckpt", tmp_path, lambda *p: None, poll_seconds=0.05)
    assert "compile=true" in (tmp_path / "train.log").read_text(encoding="utf-8")


def test_progress_bars_are_left_out_of_the_reason(tmp_path):
    script = (
        "import sys\n"
        "bar = '{}%|##| {}/103 [00:44<00:01,  5.00it/s]'\n"
        "for i in range(200): print('Extracting dataset fingerprint: ' + bar.format(i, i))\n"
        "print('FileNotFoundError: dataset.json'); sys.exit(1)"
    )

    with pytest.raises(FineTuneError) as error:
        finetune.run_command([sys.executable, "-c", script], tmp_path / "log")

    assert "FileNotFoundError: dataset.json" in str(error.value)
    assert "it/s]" not in str(error.value)


def test_a_failed_scoring_is_a_gate_error(tmp_path, monkeypatch):
    monkeypatch.setattr(
        finetune,
        "gate_command",
        lambda *a: [sys.executable, "-c", "import sys; print('no cases'); sys.exit(1)"],
    )

    with pytest.raises(finetune.GateError, match="ocena .* failed \\(1\\).*no cases"):
        finetune.score_version(
            tmp_path / "502-v1", tmp_path / "Dataset599_GATE", tmp_path / "out", tmp_path,
            lambda: None, poll_seconds=0.05,
        )  # fmt: skip
