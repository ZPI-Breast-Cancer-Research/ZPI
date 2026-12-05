"""Quality gate of a fine-tuning run (ADR 0009), no Django.

Two commands, each in a process of its own:

    python -m workers.training.segmentation.gate build-set --root <MAMA-MIA> \
        --split frozen_split_official.csv --base-splits <splits_final.json> --nnunet-raw <dir>
    python -m workers.training.segmentation.gate predict --model <version dir> \
        --cases <dataset dir> --out <dir> [--limit N] [--progress <file>]

build-set (once, by an administrator): the official MAMA-MIA test cases the base model's fold 0
did not train on, as Dataset599_GATE (imagesTs/labelsTs, links to the MAMA-MIA files).

predict: masks of one version for the cases of a dataset's imagesTs/labelsTs, with the code the
segmentation worker runs (get_segmentation_model, the options of the version's model.json), then
scored by evaluate.py (Dice, HD95, its empty-mask rule) into per_case.csv and summary.json.
The worker-training task runs it in a process of its own: the GPU is released when it ends, and
a stopped run stops it. torch and nnunetv2 are imported inside main, so the module loads without.

The checks compare the scores of the candidate with those of the base version.
"""

import argparse
import csv
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from workers.segmentation.channels import CHANNELS, channel_suffix

from . import evaluate
from .build_nnunet_dataset import FILE_ENDING, build_nnunet_dataset, dataset_dirname
from .dataset import build_record, read_train_test_splits, write_manifest
from .export import HOSPITAL_PREFIX, pick, read_base_split

GATE_DATASET_ID = 599
GATE_DATASET_NAME = "GATE"
GATE_SEED = 0  # the same subset of the gate set in every run, so base scores can be reused
DEFAULT_DICE_MARGIN = 0.01
DEFAULT_MAX_DROP = 0.1
REPORT_SUMMARY = "summary.json"
REPORT_PER_CASE = "per_case.csv"


# --- the gate set ------------------------------------------------------------------------------


def gate_case_ids(splits: dict[str, str], base_fold_train: list[str]) -> list[str]:
    """Official MAMA-MIA test cases the base version's fold 0 did not train on, sorted."""
    seen = set(base_fold_train)
    return sorted(case for case, split in splits.items() if split == "test" and case not in seen)


def build_gate_set(
    root: Path, split_csv: Path, base_splits: Path, nnunet_raw: Path, work: Path
) -> tuple[Path, int, list[str]]:
    """Dataset599_GATE in nnunet_raw (imagesTs/labelsTs); (its dir, cases, problems)."""
    base_train, _ = read_base_split(base_splits)
    case_ids = gate_case_ids(read_train_test_splits(split_csv), base_train)
    records, problems = [], []
    for case_id in case_ids:
        record = build_record(root, case_id, "test")
        if isinstance(record, list):
            problems.extend(f"{p.case_id}: {p.reason}" for p in record)
        else:
            records.append(record)
    work.mkdir(parents=True, exist_ok=True)
    manifest = work / "gate_manifest.csv"
    write_manifest(records, manifest)
    dataset_dir, _ = build_nnunet_dataset(
        root, manifest, nnunet_raw, overwrite=True, dataset_id=GATE_DATASET_ID,
        name=GATE_DATASET_NAME,
    )  # fmt: skip
    return dataset_dir, len(records), problems


def test_case_ids(dataset_dir: Path, limit: int = 0) -> list[str]:
    """Cases with a reference mask in labelsTs, sorted; limit > 0: a fixed subset of them."""
    ids = sorted(
        p.name.removesuffix(FILE_ENDING) for p in (dataset_dir / "labelsTs").glob(f"*{FILE_ENDING}")
    )
    return pick(ids, limit, GATE_SEED) if limit > 0 else ids


def set_label(dataset_dir: Path, cases: int) -> str:
    """What the version's `dataset` says: the set and how many of its cases were scored."""
    return f"{dataset_dir.name} ({cases})"


# --- predicting and scoring one version --------------------------------------------------------


def case_images(dataset_dir: Path, case_id: str) -> list[Path]:
    return [
        dataset_dir / "imagesTs" / f"{case_id}_{channel_suffix(role)}{FILE_ENDING}"
        for role in CHANNELS
    ]


def _case_info(case_id: str) -> evaluate.CaseInfo:
    """No split file for hospital cases: the collection is the id's prefix (DUKE, study)."""
    return evaluate.CaseInfo(case_id, case_id.split("_")[0], "")


def predict_and_score(
    model,
    dataset_dir: Path,
    case_ids: list[str],
    out: Path,
    on_case: Callable[[int, int], None] = lambda done, total: None,
) -> dict:
    """Masks of `model` for case_ids into out/masks, scored into out/per_case.csv and
    out/summary.json; the summary."""
    masks = out / "masks"
    masks.mkdir(parents=True, exist_ok=True)
    for done, case_id in enumerate(case_ids, start=1):
        result = model.predict(case_images(dataset_dir, case_id), masks, case_id)
        result.probabilities_path.unlink(missing_ok=True)  # the gate needs the labels only
        on_case(done, len(case_ids))
    infos = {case_id: _case_info(case_id) for case_id in case_ids}
    results = evaluate.evaluate(masks, dataset_dir / "labelsTs", infos, only=set(case_ids))
    summary = evaluate.summarize(results)
    evaluate.write_per_case(results, out / REPORT_PER_CASE)
    evaluate.write_summary(summary, out / REPORT_SUMMARY)
    return summary


def read_overall(out: Path) -> dict:
    """{"n", "dice_mean", "hd95_mean", ...} of a predict report."""
    return json.loads((out / REPORT_SUMMARY).read_text(encoding="utf-8"))["overall"]


def read_case_dice(out: Path) -> dict[str, float]:
    """case_id -> Dice of a predict report (a missing prediction counts as 0)."""
    with (out / REPORT_PER_CASE).open(newline="", encoding="utf-8") as f:
        return {row["case_id"]: float(row["dice"] or 0.0) for row in csv.DictReader(f)}


# --- the checks --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Check:
    """One condition, in the shape of the frontend's GateCheck (GateList.tsx)."""

    rule: str
    threshold: float | None
    value: float | None
    baseline: float | None
    study_number: str | None
    passed: bool | None  # None: not computed (nothing to compute it on), does not block

    def as_api(self) -> dict:
        return {
            "rule": self.rule,
            "threshold": self.threshold,
            "value": self.value,
            "baseline": self.baseline,
            "studyNumber": self.study_number,
            "passed": self.passed,
        }


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 4)


def dice_not_lower(rule: str, candidate: float | None, base: float | None, margin: float) -> Check:
    """The candidate's mean Dice is not lower than the base's by more than margin."""
    if candidate is None or base is None:
        return Check(rule, margin, _round(candidate), _round(base), None, None)
    return Check(rule, margin, _round(candidate), _round(base), None, candidate >= base - margin)


def study_number(case_id: str) -> str:
    """study_12 -> "12": what the application shows of a hospital study."""
    return case_id.removeprefix(HOSPITAL_PREFIX)


def no_large_drop(candidate: dict[str, float], base: dict[str, float], max_drop: float) -> Check:
    """No case loses more than max_drop Dice against the base; names the worst one."""
    if not candidate:
        return Check("no_large_drop", max_drop, None, None, None, None)
    drops = {case: base[case] - dice for case, dice in candidate.items()}
    worst = max(sorted(drops), key=lambda case: drops[case])
    drop = max(drops[worst], 0.0)
    return Check(
        "no_large_drop", max_drop, _round(drop), None, study_number(worst), drop <= max_drop
    )


def passed(checks: list[Check]) -> bool:
    """Every computed condition holds; one not computed does not block."""
    return all(check.passed is not False for check in checks)


REASONS = {
    "dice_not_lower": "Dice na odłożonym zbiorze MAMA-MIA {value} wobec {baseline} wersji bazowej",
    "hospital_dice_not_lower": "Dice na testowych badaniach szpitala {value} wobec {baseline}",
    "no_large_drop": "badanie {study} traci {value} Dice (dopuszczalne {threshold})",
}


def failure_reason(checks: list[Check]) -> str:
    """The failed conditions in one sentence, for the version's reason."""
    failed = [
        REASONS[c.rule].format(
            value=c.value, baseline=c.baseline, study=c.study_number, threshold=c.threshold
        )
        for c in checks
        if c.passed is False
    ]
    return "Bramka jakości niespełniona: " + "; ".join(failed) + "."


# --- the process -------------------------------------------------------------------------------


def _write_progress(path: Path | None, done: int, total: int) -> None:
    if path is not None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"done": done, "total": total}), encoding="utf-8")
        tmp.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Quality gate of a fine-tuning run (ADR 0009).")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build-set", help="MAMA-MIA test cases unseen by the base fold 0")
    build.add_argument("--root", type=Path, required=True, help="MAMA-MIA directory")
    build.add_argument("--split", type=Path, required=True, help="frozen_split_official.csv")
    build.add_argument("--base-splits", type=Path, required=True, help="base splits_final.json")
    build.add_argument("--nnunet-raw", type=Path, required=True, help="where Dataset599_GATE goes")
    predict = commands.add_parser("predict", help="masks of one version, scored")
    predict.add_argument("--model", type=Path, required=True, help="version dir with model.json")
    predict.add_argument("--cases", type=Path, required=True, help="dataset dir with imagesTs")
    predict.add_argument("--out", type=Path, required=True)
    predict.add_argument("--limit", type=int, default=0, help="a fixed subset of N cases")
    predict.add_argument("--progress", type=Path, help="progress file to write")
    args = parser.parse_args(argv)

    if args.command == "build-set":
        dataset_dir, cases, problems = build_gate_set(
            args.root, args.split, args.base_splits, args.nnunet_raw, args.nnunet_raw / ".gate"
        )
        print(
            f"{dataset_dirname(GATE_DATASET_ID, GATE_DATASET_NAME)}: {cases} cases -> {dataset_dir}"
        )
        for problem in problems:
            print(f"left out: {problem}", file=sys.stderr)
        return 0

    from workers.segmentation.models.registry import get_segmentation_model

    case_ids = test_case_ids(args.cases, args.limit)
    if not case_ids:
        print(f"no cases in {args.cases / 'labelsTs'}", file=sys.stderr)
        return 1
    model = get_segmentation_model(args.model)
    summary = predict_and_score(
        model, args.cases, case_ids, args.out,
        lambda done, total: _write_progress(args.progress, done, total),
    )  # fmt: skip
    print(f"{args.model.name}: {summary['overall']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
