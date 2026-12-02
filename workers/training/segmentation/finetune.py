"""nnU-Net steps of one active-learning run: preprocess, train, export the model folder.

No Django. nnunetv2 and torch are imported inside the functions, so the module loads (and is
tested) without them.
"""

import json
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from workers.segmentation.channels import CHANNELS

PLANS = "nnUNetPlans"
CONFIGURATION = "3d_fullres"
FOLD = 0
# The class name nnU-Net writes into the checkpoint and looks up at inference, only among its
# own trainers. Our trainer changes the epochs and the learning rate, not the network, so it
# presents itself as the base trainer and the model loads like any other.
BASE_TRAINER = "nnUNetTrainer"

Progress = Callable[[int, int, float], None]  # epochs done, epochs in total, seconds per epoch


def _run(command: list[str]) -> None:
    completed = subprocess.run(command, capture_output=True, text=True)
    if completed.returncode != 0:
        tail = (completed.stderr or completed.stdout)[-2000:]
        raise RuntimeError(f"{' '.join(command)} failed ({completed.returncode}): {tail}")


def preprocess(dataset_id: int, base_dataset_id: int, processes: int = 4) -> None:
    """Fingerprint, the plans of the base dataset (same network as the model in use), preprocess."""
    _run(["nnUNetv2_extract_fingerprint", "-d", str(dataset_id), "-np", str(processes)])
    _run(
        [
            "nnUNetv2_move_plans_between_datasets",
            "-s", str(base_dataset_id),
            "-t", str(dataset_id),
            "-sp", PLANS,
            "-tp", PLANS,
        ]
    )  # fmt: skip
    _run(
        [
            "nnUNetv2_preprocess",
            "-d", str(dataset_id),
            "-plans_name", PLANS,
            "-c", CONFIGURATION,
            "-np", str(processes),
        ]
    )  # fmt: skip


def _trainer_class(epochs: int, initial_lr: float, on_epoch: Progress | None):
    from nnunetv2.training.nnUNetTrainer.nnUNetTrainer import nnUNetTrainer

    class ActiveLearningTrainer(nnUNetTrainer):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.num_epochs = epochs
            self.initial_lr = initial_lr
            self._epoch_started = time.monotonic()

        def on_epoch_start(self):
            self._epoch_started = time.monotonic()
            super().on_epoch_start()

        def on_epoch_end(self):
            super().on_epoch_end()  # increments current_epoch
            if on_epoch is not None:
                on_epoch(
                    self.current_epoch, self.num_epochs, time.monotonic() - self._epoch_started
                )

    ActiveLearningTrainer.__name__ = BASE_TRAINER
    ActiveLearningTrainer.__qualname__ = BASE_TRAINER
    return ActiveLearningTrainer


def train(
    dataset_id: int,
    epochs: int,
    initial_lr: float,
    pretrained: Path | None,
    on_epoch: Progress | None = None,
) -> Path:
    """Train fold 0 from ``pretrained`` (a checkpoint) or from scratch; the result folder."""
    import torch
    from batchgenerators.utilities.file_and_folder_operations import load_json
    from nnunetv2.paths import nnUNet_preprocessed
    from nnunetv2.run.load_pretrained_weights import load_pretrained_weights
    from nnunetv2.utilities.dataset_name_id_conversion import maybe_convert_to_dataset_name

    if not torch.cuda.is_available():
        raise RuntimeError("Training needs a CUDA GPU, none is visible to the worker")
    folder = Path(nnUNet_preprocessed) / maybe_convert_to_dataset_name(dataset_id)
    trainer = _trainer_class(epochs, initial_lr, on_epoch)(
        plans=load_json(str(folder / f"{PLANS}.json")),
        configuration=CONFIGURATION,
        fold=FOLD,
        dataset_json=load_json(str(folder / "dataset.json")),
        device=torch.device("cuda"),
    )
    if pretrained is not None:
        if not pretrained.exists():
            raise FileNotFoundError(f"Base checkpoint missing: {pretrained}")
        trainer.initialize()
        load_pretrained_weights(trainer.network, str(pretrained), verbose=False)
    trainer.run_training()
    return Path(trainer.output_folder_base)


def checkpoint(model_dir: Path) -> Path:
    return model_dir / f"fold_{FOLD}" / "checkpoint_final.pth"


def export(result_folder: Path, model_dir: Path, name: str, version: str, options: dict) -> Path:
    """The folder the segmentation worker loads: model.json, plans, dataset, fold_0 weights."""
    if model_dir.exists():
        raise FileExistsError(f"{model_dir} already exists")
    (model_dir / f"fold_{FOLD}").mkdir(parents=True)
    for file in ("plans.json", "dataset.json", "dataset_fingerprint.json"):
        shutil.copy2(result_folder / file, model_dir / file)
    shutil.copy2(checkpoint(result_folder), checkpoint(model_dir))
    spec = {
        "backend": "nnunet",
        "name": name,
        "version": version,
        "channels": list(CHANNELS),
        "options": options,
    }
    (model_dir / "model.json").write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    return model_dir


def model_options(model_dir: Path) -> dict:
    """Inference options of a model folder, so the candidate predicts like the base did."""
    path = model_dir / "model.json"
    if not path.exists():
        return {"folds": [FOLD], "disable_tta": True}
    return json.loads(path.read_text(encoding="utf-8")).get("options", {})
