"""nnUNetTrainer_FineTune (ADR 0008): every base weight loaded, progress written.

Needs torch and nnU-Net 2.9 (load_network_weights); skipped where they are not installed.
The trainer is not built (that needs a preprocessed dataset): its methods run on a bare instance.
"""

import json
from pathlib import Path

import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("nnunetv2.utilities.checkpoints", reason="needs nnU-Net 2.9")
safetensors_torch = pytest.importorskip("safetensors.torch")

TRAINERS = Path(__file__).resolve().parents[2] / "trainers"


@pytest.fixture
def trainer_module(monkeypatch):
    monkeypatch.syspath_prepend(str(TRAINERS))
    import nnUNetTrainer_FineTune as module

    return module


def _bare(module, network):
    trainer = module.nnUNetTrainer_FineTune.__new__(module.nnUNetTrainer_FineTune)
    trainer.network = network
    trainer.is_ddp = False
    trainer.device = torch.device("cpu")
    trainer.local_rank = 0
    trainer.logged = []
    trainer.print_to_log_file = trainer.logged.append
    return trainer


def _network(out_channels=2):
    """A body and a segmentation layer, named like nnU-Net's (".seg_layers.")."""
    net = torch.nn.Module()
    net.body = torch.nn.Conv3d(3, 4, 1)
    net.seg_layers = torch.nn.ModuleList([torch.nn.Conv3d(4, out_channels, 1)])
    return net


def test_every_base_weight_is_loaded_the_segmentation_layers_too(
    trainer_module, tmp_path, monkeypatch
):
    base = _network()
    checkpoint = tmp_path / "base.safetensors"
    safetensors_torch.save_file(base.state_dict(), str(checkpoint))
    monkeypatch.setenv(trainer_module.INIT_ENV, str(checkpoint))
    trainer = _bare(trainer_module, _network())

    trainer._load_base_weights()

    for key, value in base.state_dict().items():
        assert torch.equal(trainer.network.state_dict()[key], value), key


def test_another_network_is_refused(trainer_module, tmp_path, monkeypatch):
    checkpoint = tmp_path / "base.safetensors"
    safetensors_torch.save_file(_network(out_channels=3).state_dict(), str(checkpoint))
    monkeypatch.setenv(trainer_module.INIT_ENV, str(checkpoint))

    with pytest.raises(RuntimeError, match="size mismatch"):
        _bare(trainer_module, _network())._load_base_weights()


def test_without_the_base_checkpoint_training_does_not_start(trainer_module, monkeypatch):
    monkeypatch.delenv(trainer_module.INIT_ENV, raising=False)

    with pytest.raises(RuntimeError, match=trainer_module.INIT_ENV):
        _bare(trainer_module, _network())._load_base_weights()


def test_progress_is_written_whole(trainer_module, tmp_path):
    path = tmp_path / "progress.json"

    trainer_module.write_progress(path, 3, 50)

    assert json.loads(path.read_text(encoding="utf-8")) == {"epoch": 3, "epochs": 50}
    assert not path.with_suffix(".tmp").exists()
