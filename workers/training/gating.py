"""Quality gate of a fine-tuning run (ADR 0009): score the base and the candidate, write the result.

Runs in worker-training inside finetuning.fine_tune, after training and before publishing:
  1. the gate set (RETRAIN_GATE_SET, Dataset599_GATE): the candidate, and the base unless the
     registry already has its score on the same set;
  2. the run's hospital test cases (imagesTs of Dataset6xx_AL): both versions;
  3. the checks (segmentation/gate.py) -> GateResult;
after publishing, apply() writes the scores and the checks to the registry, and a failed gate
rejects the new version.

The Django imports are inside the functions, like in finetuning.py.
"""

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .segmentation import gate
from .segmentation.export import RunDataset
from .segmentation.finetune import score_version

logger = logging.getLogger(__name__)

# environment of worker-training (ADR 0009)
GATE_SET_ENV = "RETRAIN_GATE_SET"  # nnUNet_raw/Dataset599_GATE; unset: no gate
GATE_CASES_ENV = "RETRAIN_GATE_CASES"  # 0: all of the gate set
DICE_MARGIN_ENV = "RETRAIN_GATE_DICE_MARGIN"
MAX_DROP_ENV = "RETRAIN_GATE_MAX_DROP"


@dataclass(frozen=True)
class Scores:
    dice: float | None
    hd95: float | None
    cases: int

    def as_metrics(self) -> dict:
        return {"dice": self.dice, "hd95": self.hd95}


@dataclass(frozen=True)
class GateResult:
    checks: list[gate.Check]
    passed: bool
    dataset: str  # the gate set and its scored cases, as in ModelVersion.dataset
    candidate: Scores
    base: Scores
    base_computed: bool  # the base was scored in this run (its registry row has no score yet)
    hospital: Scores | None
    hospital_base: Scores | None


def _scores(out: Path) -> Scores:
    overall = gate.read_overall(out)
    return Scores(overall["dice_mean"], overall["hd95_mean"], overall["n"])


def _stored_base(base_version, dataset: str) -> Scores | None:
    """The base's score on this gate set, when the registry has it."""
    metrics = base_version.metrics or {}
    if base_version.dataset != dataset or metrics.get("dice") is None:
        return None
    return Scores(metrics["dice"], metrics.get("hd95"), base_version.metrics_cases or 0)


def evaluate_run(
    run,
    base_dir: Path,
    candidate_dir: Path,
    dataset: RunDataset,
    work_dir: Path,
    heartbeat: Callable[[], None],
) -> GateResult | None:
    """Steps 1-3; None without RETRAIN_GATE_SET (the version stays NEW without a gate).
    GateError when a scoring process fails; RunEnded (stopped) passes on."""
    gate_set = os.environ.get(GATE_SET_ENV)
    if not gate_set:
        logger.warning("Training run %s: %s not set, no quality gate", run.pk, GATE_SET_ENV)
        return None
    gate_dir = Path(gate_set)
    limit = int(os.environ.get(GATE_CASES_ENV) or 0)
    label = gate.set_label(gate_dir, len(gate.test_case_ids(gate_dir, limit)))
    out = work_dir / "gate"

    def score(model_dir: Path, cases_dir: Path, name: str, cases_limit: int = 0) -> Scores:
        target = score_version(model_dir, cases_dir, out / name, work_dir, heartbeat, cases_limit)
        return _scores(target)

    candidate = score(candidate_dir, gate_dir, "candidate", limit)
    base = _stored_base(run.base_version, label)
    base_computed = base is None
    if base is None:
        base = score(base_dir, gate_dir, "base", limit)

    hospital = hospital_base = None
    hospital_checks = [
        gate.dice_not_lower("hospital_dice_not_lower", None, None, _margin()),
        gate.no_large_drop({}, {}, _max_drop()),
    ]
    if dataset.test:
        hospital = score(candidate_dir, dataset.dataset_dir, "hospital-candidate")
        hospital_base = score(base_dir, dataset.dataset_dir, "hospital-base")
        hospital_checks = [
            gate.dice_not_lower(
                "hospital_dice_not_lower", hospital.dice, hospital_base.dice, _margin()
            ),
            gate.no_large_drop(
                gate.read_case_dice(out / "hospital-candidate"),
                gate.read_case_dice(out / "hospital-base"),
                _max_drop(),
            ),
        ]

    checks = [gate.dice_not_lower("dice_not_lower", candidate.dice, base.dice, _margin())]
    checks += hospital_checks
    return GateResult(
        checks=checks,
        passed=gate.passed(checks),
        dataset=label,
        candidate=candidate,
        base=base,
        base_computed=base_computed,
        hospital=hospital,
        hospital_base=hospital_base,
    )


def _margin() -> float:
    return float(os.environ.get(DICE_MARGIN_ENV) or gate.DEFAULT_DICE_MARGIN)


def _max_drop() -> float:
    return float(os.environ.get(MAX_DROP_ENV) or gate.DEFAULT_MAX_DROP)


def apply(version, base_version, result: GateResult) -> None:
    """Scores and checks to the registry; a failed gate rejects the version (it cannot be
    promoted, mlops.decisions.UNDECIDED)."""
    from django.db import transaction
    from mlops.models import ModelVersion

    metrics = result.candidate.as_metrics()
    if result.hospital is not None:
        metrics["hospital"] = {
            **result.hospital.as_metrics(),
            "cases": result.hospital.cases,
            "base_dice": result.hospital_base.dice,
        }
    with transaction.atomic():
        version.metrics = metrics
        version.metrics_cases = result.candidate.cases
        version.dataset = result.dataset
        version.gate = [check.as_api() for check in result.checks]
        fields = ["metrics", "metrics_cases", "dataset", "gate"]
        if not result.passed:
            version.status = ModelVersion.StatusChoices.REJECTED
            version.reason = gate.failure_reason(result.checks)
            fields += ["status", "reason"]
        version.save(update_fields=fields)

        if result.base_computed and not (base_version.metrics or {}).get("dice"):
            # the base's own score on the gate set: shown next to the candidate's, reused later
            base_version.metrics = result.base.as_metrics()
            base_version.metrics_cases = result.base.cases
            base_version.dataset = result.dataset
            base_version.save(update_fields=["metrics", "metrics_cases", "dataset"])
