"""nnU-Net trainers of our models that nnU-Net itself does not ship.

Inference builds the network through the trainer class named in the checkpoint, so the worker
cannot load a model without its trainer. nnU-Net finds this folder through ``nnUNet_extTrainer``
(.env.example); training must use the same folder, so the class the weights were trained with is
the one the worker loads.
"""

import torch
from nnunetv2.training.nnUNetTrainer.variants.patch_size.nnUNetTrainer_PGPS import (
    nnUNetTrainer_PGPS,
)


# the name is what nnU-Net looks up in the checkpoint, so it keeps nnU-Net's style
class nnUNetTrainer_PGPS_500epochs(nnUNetTrainer_PGPS):
    """Progressive growing of patch size (nnUNetTrainer_PGPS) for 500 epochs; Dataset502 model."""

    def __init__(
        self,
        plans: dict,
        configuration: str,
        fold: int,
        dataset_json: dict,
        device: torch.device = torch.device("cuda"),  # noqa: B008 (nnU-Net's own signature)
    ):
        super().__init__(plans, configuration, fold, dataset_json, device)
        self.num_epochs = 500
