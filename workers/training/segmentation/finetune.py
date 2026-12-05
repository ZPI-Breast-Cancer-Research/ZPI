"""nnU-Net steps of a fine-tuning run (ADR 0008), no Django.

The Celery task (workers/training/finetuning.py) calls prepare() and train(); train() runs
this module as its own process:

    python -m workers.training.segmentation.finetune --dataset-id 607 --init <ckpt> --progress <f>

A Celery worker process is a daemon and may not start the processes nnU-Net's augmentation
needs; a process of its own may, and stopping it frees the GPU. torch and nnunetv2 are imported
inside the functions, so the module loads (and is tested) without them.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

PLANS = "nnUNetPlans"
CONFIGURATION = "3d_fullres"
FOLD = 0
TRAINER = "nnUNetTrainer_FineTune"
# the trainer's environment (workers/segmentation/trainers/nnUNetTrainer_FineTune.py)
INIT_ENV = "nnUNet_finetune_init"
PROGRESS_ENV = "nnUNet_finetune_progress"
MIN_GPU_ENV = "RETRAIN_MIN_GPU_MB"
DEFAULT_MIN_GPU_MB = 6000
PROCESSES_ENV = "RETRAIN_PROCESSES"
DEFAULT_PROCESSES = 4
POLL_SECONDS = 30
STOP_GRACE_SECONDS = 30
OUTPUT_TAIL = 2000
# nnU-Net compiles the network by default; torch.compile needs a C compiler the worker image does
# not have (and gains little over 50 epochs). Set nnUNet_compile=true to compile anyway.
TRAINING_DEFAULTS = {"nnUNet_compile": "false"}

Progress = Callable[[int | None, int | None], None]  # epochs done, epochs; None before the first


class FineTuneError(Exception):
    """A step of the fine-tuning failed; the message is the run's reason."""


class GateError(FineTuneError):
    """The evaluation of the quality gate failed (ADR 0009); nothing is published."""


def transfer_plans(base_plans: Path, raw_dataset_dir: Path, preprocessed_dir: Path) -> Path:
    """The base version's plans as the plans of the run's dataset: same network, same
    normalization. Only the dataset name changes (what nnUNetv2_move_plans_between_datasets
    does, without the base dataset's preprocessed folder, which a hospital server does not have).

    The raw dataset.json goes next to them, as nnU-Net's planning step would have put it:
    nnUNetv2_preprocess reads it from the preprocessed folder.
    """
    dataset_name = preprocessed_dir.name
    try:
        plans = json.loads(base_plans.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise FineTuneError(f"cannot read the base plans {base_plans}: {error}") from error
    if CONFIGURATION not in plans.get("configurations", {}):
        raise FineTuneError(f"the base plans have no {CONFIGURATION} configuration")
    plans["dataset_name"] = dataset_name
    plans["plans_name"] = PLANS
    preprocessed_dir.mkdir(parents=True, exist_ok=True)
    path = preprocessed_dir / f"{PLANS}.json"
    path.write_text(json.dumps(plans, indent=2) + "\n", encoding="utf-8")
    try:
        shutil.copyfile(raw_dataset_dir / "dataset.json", preprocessed_dir / "dataset.json")
    except OSError as error:
        raise FineTuneError(f"cannot copy dataset.json of {raw_dataset_dir}: {error}") from error
    return path


def preprocess_commands(dataset_id: int, processes: int) -> list[list[str]]:
    """The fingerprint (the trainer copies it; with z-score MRI it changes nothing) and the
    preprocessing with the transferred plans, 3d_fullres only."""
    return [
        ["nnUNetv2_extract_fingerprint", "-d", str(dataset_id), "-np", str(processes)],
        [
            "nnUNetv2_preprocess",
            "-d", str(dataset_id),
            "-plans_name", PLANS,
            "-c", CONFIGURATION,
            "-np", str(processes),
        ],
    ]  # fmt: skip


def _is_progress_bar(line: str) -> bool:
    """tqdm lines (nnU-Net's fingerprint, preprocessing): they would fill the run's reason."""
    return "%|" in line and ("it/s]" in line or "s/it]" in line or "?it/s" in line)


def _tail(log: Path) -> str:
    """The end of a log, without progress bars: what the run's reason shows."""
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    lines = [line for line in text.splitlines() if not _is_progress_bar(line)]
    return "\n".join(lines)[-OUTPUT_TAIL:]


def run_command(command: list[str], log: Path) -> None:
    """One nnU-Net command, its output appended to log; FineTuneError with the end of it."""
    with log.open("a", encoding="utf-8") as out:
        out.write(f"$ {' '.join(command)}\n")
        out.flush()
        code = subprocess.run(command, stdout=out, stderr=subprocess.STDOUT).returncode
    if code != 0:
        raise FineTuneError(f"{command[0]} failed ({code}): {_tail(log)}")


def results_dir(nnunet_results: Path, dataset_name: str) -> Path:
    """Where nnU-Net writes the trained model: the folder model_spec and publishing take."""
    return nnunet_results / dataset_name / f"{TRAINER}__{PLANS}__{CONFIGURATION}"


def read_progress(path: Path) -> tuple[int | None, int | None]:
    """(epochs done, epochs) from the trainer's file; (None, None) before the first epoch."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return int(data["epoch"]), int(data["epochs"])
    except (OSError, ValueError, KeyError, TypeError):
        return None, None


def _stop(process: subprocess.Popen) -> None:
    process.terminate()  # nnU-Net stops at the end of the epoch; we do not wait that long
    try:
        process.wait(timeout=STOP_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def training_command(dataset_id: int, init: Path, progress: Path) -> list[str]:
    """This module's main() in a process of its own, with the worker's Python."""
    return [
        sys.executable, "-m", "workers.training.segmentation.finetune",
        "--dataset-id", str(dataset_id),
        "--init", str(init),
        "--progress", str(progress),
    ]  # fmt: skip


def supervise(
    command: list[str],
    log: Path,
    on_poll: Callable[[], None],
    what: str,
    error: type[FineTuneError] = FineTuneError,
    environment: dict[str, str] | None = None,
    poll_seconds: float = POLL_SECONDS,
) -> None:
    """Run command with its output appended to log; on_poll every poll_seconds while it runs.

    on_poll may raise (the run was stopped): the process is stopped and the error passes on.
    A non-zero exit -> `error` with the end of the output.
    """
    env = {**TRAINING_DEFAULTS, **os.environ, **(environment or {})}
    with log.open("a", encoding="utf-8") as out:
        out.write(f"$ {' '.join(command)}\n")
        out.flush()
        process = subprocess.Popen(command, stdout=out, stderr=subprocess.STDOUT, env=env)
        try:
            while True:
                try:
                    process.wait(timeout=poll_seconds)
                    break
                except subprocess.TimeoutExpired:
                    on_poll()
        except BaseException:
            _stop(process)
            raise
    if process.returncode != 0:
        raise error(f"{what} failed ({process.returncode}): {_tail(log)}")


def train(
    dataset_id: int,
    init: Path,
    work_dir: Path,
    on_progress: Progress,
    environment: dict[str, str] | None = None,
    poll_seconds: float = POLL_SECONDS,
) -> None:
    """Run the training process and report its progress every poll_seconds.

    on_progress may raise (the run was stopped): the process is stopped and the error passes on.
    A non-zero exit -> FineTuneError with the end of the process output (work_dir/train.log).
    """
    progress = work_dir / "progress.json"
    supervise(
        training_command(dataset_id, init, progress),
        work_dir / "train.log",
        lambda: on_progress(*read_progress(progress)),
        "training",
        environment=environment,
        poll_seconds=poll_seconds,
    )
    on_progress(*read_progress(progress))


def gate_command(model_dir: Path, cases_dir: Path, out: Path, limit: int) -> list[str]:
    """The gate's predict command (segmentation/gate.py) with the worker's Python."""
    return [
        sys.executable, "-m", "workers.training.segmentation.gate", "predict",
        "--model", str(model_dir),
        "--cases", str(cases_dir),
        "--out", str(out),
        "--limit", str(limit),
    ]  # fmt: skip


def score_version(
    model_dir: Path,
    cases_dir: Path,
    out: Path,
    work_dir: Path,
    heartbeat: Callable[[], None],
    limit: int = 0,
    poll_seconds: float = POLL_SECONDS,
) -> Path:
    """Masks of one version for the test cases of cases_dir, scored into out (ADR 0009)."""
    supervise(
        gate_command(model_dir, cases_dir, out, limit),
        work_dir / "train.log",
        heartbeat,
        f"ocena {model_dir.name} na {cases_dir.name}",
        error=GateError,
        poll_seconds=poll_seconds,
    )
    return out


def check_gpu(min_mb: int) -> None:
    """Refuse before nnU-Net fills the card halfway and dies of out-of-memory."""
    import torch

    if not torch.cuda.is_available():
        raise FineTuneError("no CUDA GPU visible to the training worker")
    free, _ = torch.cuda.mem_get_info()
    free_mb = free // (1024 * 1024)
    if free_mb < min_mb:
        raise FineTuneError(
            f"GPU zajęte: wolne {free_mb} MB, potrzeba {min_mb} MB; zatrzymaj worker "
            "segmentacji (trzyma model w pamięci GPU) albo poczekaj, aż skończy"
        )


def main(argv: list[str] | None = None) -> int:
    """The training process: GPU check, then nnU-Net's run_training with the fine-tune trainer."""
    parser = argparse.ArgumentParser(description="Fine-tune fold 0 of a run's dataset.")
    parser.add_argument("--dataset-id", type=int, required=True)
    parser.add_argument("--init", type=Path, required=True, help="base version checkpoint")
    parser.add_argument("--progress", type=Path, required=True, help="progress file to write")
    args = parser.parse_args(argv)

    try:
        check_gpu(int(os.environ.get(MIN_GPU_ENV) or DEFAULT_MIN_GPU_MB))
    except FineTuneError as error:
        print(error, file=sys.stderr)
        return 2
    os.environ[INIT_ENV] = str(args.init)
    os.environ[PROGRESS_ENV] = str(args.progress)

    import torch
    from nnunetv2.run.run_training import run_training

    started = time.monotonic()
    run_training(
        str(args.dataset_id),
        CONFIGURATION,
        FOLD,
        trainer_class_name=TRAINER,
        plans_identifier=PLANS,
        device=torch.device("cuda"),
    )
    print(f"fine-tuning done in {(time.monotonic() - started) / 3600:.1f} h")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
