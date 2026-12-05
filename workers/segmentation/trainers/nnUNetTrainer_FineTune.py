"""Fine-tuning of a published version on hospital corrections (ADR 0008).

The network comes from the plans like in nnUNetTrainer, so the architecture is the base
version's (whose plans the run copies); before the first epoch every weight of the base
checkpoint is loaded, the segmentation layers too, which nnU-Net's -pretrained_weights leaves
random. Inference only calls the static build_network_architecture, so the segmentation worker
loads a fine-tuned version through this class without the environment below.

Environment, set by workers/training/segmentation/finetune.py:
  nnUNet_finetune_init      checkpoint of the base version (required for training)
  nnUNet_finetune_progress  file to write {"epoch", "epochs"} to after every epoch
  RETRAIN_EPOCHS, RETRAIN_INITIAL_LR
"""

import json
import os
from pathlib import Path

import torch
from nnunetv2.training.nnUNetTrainer.nnUNetTrainer import nnUNetTrainer

INIT_ENV = "nnUNet_finetune_init"
PROGRESS_ENV = "nnUNet_finetune_progress"
EPOCHS_ENV = "RETRAIN_EPOCHS"
LR_ENV = "RETRAIN_INITIAL_LR"
DEFAULT_EPOCHS = 50
DEFAULT_INITIAL_LR = 1e-3  # a tenth of nnU-Net's 1e-2: the weights are already trained


def write_progress(path: Path, epoch: int, epochs: int) -> None:
    """Replace the file at once, so the reader never sees half of it."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"epoch": epoch, "epochs": epochs}), encoding="utf-8")
    tmp.replace(path)


class nnUNetTrainer_FineTune(nnUNetTrainer):
    def __init__(
        self,
        plans: dict,
        configuration: str,
        fold: int,
        dataset_json: dict,
        device: torch.device = torch.device("cuda"),  # noqa: B008 (nnU-Net's own signature)
    ):
        super().__init__(plans, configuration, fold, dataset_json, device)
        self.num_epochs = int(os.environ.get(EPOCHS_ENV) or DEFAULT_EPOCHS)
        self.initial_lr = float(os.environ.get(LR_ENV) or DEFAULT_INITIAL_LR)

    def _load_base_weights(self) -> None:
        from nnunetv2.utilities.checkpoints import load_network_weights

        init = os.environ.get(INIT_ENV)
        if not init:
            raise RuntimeError(f"{INIT_ENV} is not set: fine-tuning needs the base checkpoint")
        network = self.network.module if self.is_ddp else self.network
        network = getattr(network, "_orig_mod", network)  # torch.compile wraps the module
        # strict: a key or shape that differs means another network, not a fine-tuning
        network.load_state_dict(load_network_weights(init, map_location=self.device))
        self.print_to_log_file(f"Fine-tuning from {init}: all layers loaded")

    def on_train_start(self):
        if not self.was_initialized:
            self.initialize()
        self._load_base_weights()
        super().on_train_start()

    def on_epoch_end(self):
        super().on_epoch_end()  # counts the epoch as done
        progress = os.environ.get(PROGRESS_ENV)
        if progress and self.local_rank == 0:
            write_progress(Path(progress), self.current_epoch, self.num_epochs)
