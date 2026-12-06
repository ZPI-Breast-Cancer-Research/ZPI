"""Fine-tune the base version on a run's exported dataset and publish the result (ADR 0008).

Runs in worker-training after exporting.export_run:
  1. the base version (TrainingRun.base_version) from the registry, checked (fetch_version);
  2. its plans to the run's dataset, fingerprint, preprocessing (segmentation/finetune.py);
  3. training in a process of its own; its progress -> training_runs.progress;
  4. model.json (version = TrainingRun.version, the base's inference options);
  5. the quality gate (gating.py, ADR 0009): base and candidate scored on the same cases;
  6. publishing as in ADR 0005 -> a NEW version; the gate's scores and checks on it, REJECTED
     when the gate failed;
  7. training_runs.finish(run_id, version).
The version in production is not touched; a person proposes the new one (ADR 0008 point 6).

The Django imports are inside the functions, like in publishing.py.
"""

import logging
import os
from pathlib import Path

from . import gating
from .segmentation.build_nnunet_dataset import dataset_dirname
from .segmentation.export import DATASET_NAME, RunDataset
from .segmentation.finetune import (
    DEFAULT_PROCESSES,
    FOLD,
    PROCESSES_ENV,
    FineTuneError,
    preprocess_commands,
    results_dir,
    run_command,
    train,
    transfer_plans,
)
from .segmentation.model_spec import CHECKPOINT, build_model_spec, write_model_spec

logger = logging.getLogger(__name__)

SYSTEM_LOGIN = "system"  # publisher of a run nobody requested (the nightly window)


def _run(run_id: int):
    from mlops.models import TrainingRun

    return TrainingRun.objects.select_related("base_version", "requested_by").get(pk=run_id)


def check_base(run_id: int) -> None:
    """FineTuneError when the run has nothing to start from; checked before the export."""
    run = _run(run_id)
    if run.base_version is None or not run.base_version.weights_uri:
        raise FineTuneError(
            "brak wersji bazowej w rejestrze: dotrenowanie startuje z wag wersji w produkcji"
        )


def _fetch_base(run) -> Path:
    from workers.segmentation.models.base import SegmentationError
    from workers.segmentation.weights import cache_root, fetch_version

    try:
        return fetch_version(run.base_version.weights_uri, cache_root())
    except SegmentationError as error:
        raise FineTuneError(f"wersja bazowa {run.base_version.version}: {error}") from error


def _publish(results: Path, published_by: str) -> str:
    from workers.training.publishing import publish

    return publish(results, published_by)


def _write_spec(run, base_dir: Path, results: Path) -> None:
    """model.json of the trained folder: the run's version, fold 0, the base's options."""
    from workers.segmentation.models.base import read_model_info

    base = read_model_info(base_dir)
    spec = build_model_spec(
        results,
        run.version,
        [FOLD],
        name=base.name,
        tile_step_size=base.options.get("tile_step_size", 0.5),
        disable_tta=base.options.get("disable_tta", False),
    )
    spec["source"].update({"base_version": run.base_version.version, "training_run": run.pk})
    write_model_spec(results, spec)


def fine_tune(
    run_id: int,
    dataset: RunDataset,
    work_dir: Path,
    nnunet_preprocessed: Path,
    nnunet_results: Path,
):
    """Steps 1-7; the published ModelVersion. RunEnded (stopped) and FineTuneError (GateError
    for the gate) pass on; nothing is published before the gate is computed."""
    from mlops import training_runs
    from mlops.models import ModelVersion

    run = _run(run_id)
    check_base(run_id)
    base_dir = _fetch_base(run)
    init = base_dir / f"fold_{FOLD}" / CHECKPOINT
    if not init.is_file():
        raise FineTuneError(f"wersja bazowa {run.base_version.version} nie ma foldu {FOLD}")

    name = dataset_dirname(dataset.dataset_id, DATASET_NAME)
    transfer_plans(base_dir / "plans.json", dataset.dataset_dir, nnunet_preprocessed / name)
    log = work_dir / "train.log"
    processes = int(os.environ.get(PROCESSES_ENV) or DEFAULT_PROCESSES)
    for command in preprocess_commands(dataset.dataset_id, processes):
        run_command(command, log)
        training_runs.progress(run_id)

    def on_progress(epoch, epochs):
        training_runs.progress(run_id, epoch=epoch, epochs=epochs)

    train(dataset.dataset_id, init, work_dir, on_progress)

    results = results_dir(nnunet_results, name)
    _write_spec(run, base_dir, results)
    outcome = gating.evaluate_run(
        run, base_dir, results, dataset, work_dir, lambda: training_runs.progress(run_id)
    )
    published_by = run.requested_by.username if run.requested_by else SYSTEM_LOGIN
    uri = _publish(results, published_by)
    version = ModelVersion.objects.get(module=ModelVersion.ModuleChoices.SEG, version=run.version)
    if outcome is not None:
        gating.apply(version, run.base_version, outcome)
    training_runs.finish(run_id, version)
    logger.info(
        "Training run %s: version %s published at %s, gate %s",
        run_id,
        run.version,
        uri,
        "none" if outcome is None else ("passed" if outcome.passed else "failed"),
    )
    return version
