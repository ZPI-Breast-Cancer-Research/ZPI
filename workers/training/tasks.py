"""The training worker's Celery task (ADR 0006).

Runs in worker-training (PYTHONPATH /app:/app/backend), so the run is updated through
mlops.training_runs, the same module the API starts and stops it with.
"""

import logging
import os
import shutil
from pathlib import Path

from config.celery import app

logger = logging.getLogger(__name__)

WORK_ROOT_ENV = "RETRAIN_WORK_DIR"
KEEP_FILES_ENV = "RETRAIN_KEEP_FILES"  # 1: leave the run's files for inspection (debugging only)
DEFAULT_WORK_ROOT = "/data/training"

NNUNET_DIRS = ("nnUNet_raw", "nnUNet_preprocessed", "nnUNet_results")


def _paths(run_id: int) -> tuple[Path, Path, Path, Path]:
    """(work dir of the run, nnUNet_raw, nnUNet_preprocessed, nnUNet_results) of worker-training."""
    missing = [name for name in NNUNET_DIRS if not os.environ.get(name)]
    if missing:
        raise RuntimeError(f"not set in the training worker's environment: {', '.join(missing)}")
    work_root = Path(os.environ.get(WORK_ROOT_ENV) or DEFAULT_WORK_ROOT)
    return (
        work_root / f"run-{run_id}",
        *(Path(os.environ[name]) for name in NNUNET_DIRS),
    )


def _keep_files() -> bool:
    return os.environ.get(KEEP_FILES_ENV, "").strip().lower() in ("1", "true", "yes")


def _clean(
    run_id: int, work_dir: Path, nnunet_raw: Path, nnunet_preprocessed: Path, nnunet_results: Path
) -> None:
    """Remove the run's exported files, its nnU-Net dataset and trained folder (ADR 0007 point 5:
    the files stay only while the run lasts, the database keeps their sums, MinIO the published
    weights). A leftover is logged, not fatal.

    With RETRAIN_KEEP_FILES=1 they stay, to inspect an export; they hold hospital images, so
    remove them by hand afterwards (and they are replaced by the run 300 ids later).
    """
    from workers.training.segmentation.build_nnunet_dataset import dataset_dirname
    from workers.training.segmentation.export import DATASET_NAME, dataset_id

    name = dataset_dirname(dataset_id(run_id), DATASET_NAME)
    paths = (nnunet_raw / name, nnunet_preprocessed / name, nnunet_results / name, work_dir)
    if _keep_files():
        logger.warning(
            "Training run %s: %s=1, files kept: %s",
            run_id,
            KEEP_FILES_ENV,
            ", ".join(str(path) for path in paths),
        )
        return
    for path in paths:
        try:
            shutil.rmtree(path)
        except FileNotFoundError:
            pass
        except OSError as error:
            logger.warning("Training run %s: %s not removed: %s", run_id, path, error)


def _train(
    run_id: int, work_dir: Path, nnunet_raw: Path, nnunet_preprocessed: Path, nnunet_results: Path
) -> None:
    """Export the run's data (ADR 0007), fine-tune and publish (ADR 0008)."""
    from workers.training import exporting, finetuning

    finetuning.check_base(run_id)  # before minutes of export
    summary = exporting.export_run(run_id, work_dir, nnunet_raw, nnunet_preprocessed)
    finetuning.fine_tune(run_id, summary.dataset, work_dir, nnunet_preprocessed, nnunet_results)


@app.task(name="training.run")
def run(training_run_id: int) -> None:
    """queued -> running -> export -> fine-tuning -> published, succeeded.

    A run cancelled while it waited in the queue is left as it is, and so is one stopped later
    (the training process is stopped too). Any error ends the run as failed with the reason, so
    the models screen shows it and a new run can start (P2 2a). The run's files are removed
    whatever the outcome.
    """
    from mlops import training_runs

    from workers.training.segmentation.export import ExportError
    from workers.training.segmentation.finetune import FineTuneError, GateError

    try:
        training_runs.begin(training_run_id)
    except training_runs.RunEnded:
        logger.info("Training run %s was stopped before it started", training_run_id)
        return

    paths = None
    try:
        paths = _paths(training_run_id)
        _train(training_run_id, *paths)
    except training_runs.RunEnded:
        logger.info("Training run %s was stopped", training_run_id)
    except ExportError as error:
        logger.error("Training run %s: export failed: %s", training_run_id, error)
        training_runs.fail(training_run_id, f"Eksport danych: {error}")
    except GateError as error:
        logger.error("Training run %s: quality gate failed: %s", training_run_id, error)
        training_runs.fail(training_run_id, f"Ocena: {error}")
    except FineTuneError as error:
        logger.error("Training run %s: fine-tuning failed: %s", training_run_id, error)
        training_runs.fail(training_run_id, f"Dotrenowanie: {error}")
    except Exception as error:
        logger.exception("Training run %s failed", training_run_id)
        training_runs.fail(training_run_id, str(error))
    finally:
        if paths is not None:
            _clean(training_run_id, *paths)
