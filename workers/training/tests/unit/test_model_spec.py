import json
from pathlib import Path

import pytest

from workers.segmentation.channels import CHANNELS
from workers.training.segmentation import build_nnunet_dataset as nnunet


@pytest.fixture(autouse=True)
def _trainer_lookup_without_nnunet(monkeypatch):
    """The trainer lookup needs nnU-Net and torch; tests decide what it finds."""
    from workers.training.segmentation import model_spec as ms

    monkeypatch.setattr(ms, "_find_trainer", lambda name: None)


def _trainer_dir(root: Path, folds=(0,), channels=None, labels=None, checkpoint=None) -> Path:
    """A trainer folder as nnU-Net leaves it, with empty checkpoints."""
    from workers.segmentation.channels import channel_names

    results = root / "Dataset502_DCE3" / "nnUNetTrainer__nnUNetPlans__3d_fullres"
    results.mkdir(parents=True)
    (results / "plans.json").write_text("{}", encoding="utf-8")
    dataset = {
        "channel_names": channel_names() if channels is None else channels,
        "labels": nnunet.LABELS if labels is None else labels,
    }
    (results / "dataset.json").write_text(json.dumps(dataset), encoding="utf-8")
    for fold in folds:
        (results / f"fold_{fold}").mkdir()
        (results / f"fold_{fold}" / (checkpoint or "checkpoint_final.safetensors")).touch()
    return results


def test_model_json_is_read_by_the_worker(tmp_path):
    from workers.segmentation.models.base import read_model_info
    from workers.training.segmentation import model_spec as ms

    results = _trainer_dir(tmp_path)

    ms.write_model_spec(results, ms.build_model_spec(results, "502-v1", [0]))

    info = read_model_info(results)
    assert (info.backend, info.name, info.version) == ("nnunet", "Dataset502_DCE3", "502-v1")
    assert info.channels == CHANNELS
    assert info.options == {"folds": [0], "tile_step_size": 0.5, "disable_tta": False}


def test_model_json_records_where_the_weights_come_from(tmp_path):
    from workers.training.segmentation import model_spec as ms

    spec = ms.build_model_spec(_trainer_dir(tmp_path), "502-v1", [0])

    assert spec["source"]["trainer"] == "nnUNetTrainer"
    assert spec["source"]["plans"] == "nnUNetPlans"
    assert spec["source"]["configuration"] == "3d_fullres"
    assert spec["source"]["checkpoint_format"] == "safetensors"
    assert "created_at" in spec["source"]


def test_model_json_refuses_a_missing_checkpoint(tmp_path):
    from workers.training.segmentation import model_spec as ms

    results = _trainer_dir(tmp_path, folds=(0,))

    with pytest.raises(ms.ModelSpecError, match="fold_1"):
        ms.build_model_spec(results, "502-v1", [0, 1])
    assert not (results / "model.json").exists()


def test_model_json_refuses_another_channel_order(tmp_path):
    from workers.training.segmentation import model_spec as ms

    swapped = {"0": "post1", "1": "pre", "2": "post2"}
    results = _trainer_dir(tmp_path, channels=swapped)

    with pytest.raises(ms.ModelSpecError, match="Channel order"):
        ms.build_model_spec(results, "502-v1", [0])


def test_model_json_refuses_a_dataset_without_the_tumor_label(tmp_path):
    from workers.training.segmentation import model_spec as ms

    results = _trainer_dir(tmp_path, labels={"background": 0, "lesion": 2})

    with pytest.raises(ms.ModelSpecError, match="tumor"):
        ms.build_model_spec(results, "502-v1", [0])


@pytest.mark.parametrize("version", ["", "502/v1", "502 v1", ".hidden", "v" * 51])
def test_model_json_refuses_a_version_that_cannot_name_a_folder(tmp_path, version):
    from workers.training.segmentation import model_spec as ms

    with pytest.raises(ms.ModelSpecError, match="Invalid version"):
        ms.build_model_spec(_trainer_dir(tmp_path), version, [0])


def test_model_json_is_not_replaced_without_force(tmp_path):
    from workers.training.segmentation import model_spec as ms

    results = _trainer_dir(tmp_path)
    ms.write_model_spec(results, ms.build_model_spec(results, "502-v1", [0]))
    before = (results / "model.json").read_bytes()

    with pytest.raises(ms.ModelSpecError, match="already exists"):
        ms.write_model_spec(results, ms.build_model_spec(results, "502-v2", [0]))
    assert (results / "model.json").read_bytes() == before

    ms.write_model_spec(results, ms.build_model_spec(results, "502-v2", [0]), force=True)
    assert json.loads((results / "model.json").read_text(encoding="utf-8"))["version"] == "502-v2"


def test_model_json_loads_the_all_fold(tmp_path):
    from workers.training.segmentation import model_spec as ms

    results = _trainer_dir(tmp_path, folds=("all",))

    assert ms.main(["--results", str(results), "--version", "al-1", "--folds", "all"]) == 0
    spec = json.loads((results / "model.json").read_text(encoding="utf-8"))
    assert spec["options"]["folds"] == ["all"]


def test_model_json_dry_run_writes_nothing(tmp_path, capsys):
    from workers.training.segmentation import model_spec as ms

    results = _trainer_dir(tmp_path)

    assert ms.main(["--results", str(results), "--version", "502-v1", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["version"] == "502-v1"
    assert not (results / "model.json").exists()


def test_model_json_needs_a_name_outside_a_dataset_folder(tmp_path):
    from workers.training.segmentation import model_spec as ms

    results = _trainer_dir(tmp_path)
    moved = tmp_path / "weights"
    results.rename(moved)

    with pytest.raises(ms.ModelSpecError, match="--name"):
        ms.build_model_spec(moved, "502-v1", [0])
    assert ms.build_model_spec(moved, "502-v1", [0], name="DCE3")["name"] == "DCE3"


def test_model_json_cli_reports_errors_without_a_traceback(tmp_path, capsys):
    from workers.training.segmentation import model_spec as ms

    results = _trainer_dir(tmp_path)

    assert ms.main(["--results", str(results), "--version", "502-v1", "--folds", "3"]) == 1
    assert "fold_3" in capsys.readouterr().err


def test_model_json_refuses_a_pickle_checkpoint_and_names_the_converter(tmp_path):
    from workers.training.segmentation import model_spec as ms

    results = _trainer_dir(tmp_path, checkpoint="checkpoint_final.pth")

    with pytest.raises(ms.ModelSpecError, match="nnUNetv2_convert_checkpoints_to_safetensors"):
        ms.build_model_spec(results, "502-v1", [0])
    assert not (results / "model.json").exists()


def test_model_json_takes_a_converted_folder_that_kept_the_pth(tmp_path):
    from workers.training.segmentation import model_spec as ms

    results = _trainer_dir(tmp_path)
    (results / "fold_0" / "checkpoint_final.pth").touch()  # --keep_pth leaves it

    assert ms.build_model_spec(results, "502-v1", [0])["options"]["folds"] == [0]


def test_model_json_refuses_a_trainer_nnunet_cannot_find(tmp_path, monkeypatch):
    from workers.training.segmentation import model_spec as ms

    asked = []
    monkeypatch.setattr(ms, "_find_trainer", lambda name: asked.append(name) or False)

    with pytest.raises(ms.ModelSpecError, match="nnUNet_extTrainer"):
        ms.build_model_spec(_trainer_dir(tmp_path), "502-v1", [0])
    assert asked == ["nnUNetTrainer"]


def test_model_json_takes_a_trainer_nnunet_finds(tmp_path, monkeypatch):
    from workers.training.segmentation import model_spec as ms

    monkeypatch.setattr(ms, "_find_trainer", lambda name: True)

    assert ms.build_model_spec(_trainer_dir(tmp_path), "502-v1", [0])["version"] == "502-v1"


def test_our_trainers_are_where_nnunet_ext_trainer_points():
    env = (Path(__file__).parents[4] / ".env.example").read_text(encoding="utf-8")
    trainers = Path(__file__).parents[3] / "segmentation" / "trainers"

    assert "nnUNet_extTrainer=/app/workers/segmentation/trainers" in env
    assert (trainers / "nnUNetTrainer_PGPS_500epochs.py").exists()
