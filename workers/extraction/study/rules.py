"""``study-rules``: what each rule gives on the saved answers of the tuning sets; no model is asked.

For the 15 check reports of ``synthetic_dev`` only the scores are printed, never an error."""

from pathlib import Path
from typing import TYPE_CHECKING

from ..structuring.postprocess import RULES
from . import datasets, records, runner, stats
from .plan import MODELS, TUNING, Run, StudyError

if TYPE_CHECKING:
    from .runner import Paths

# experiments/PROTOCOL.md, "Split of synthetic_dev"
READ = frozenset(
    "s001 s003 s004 s005 s007 s008 s012 s014 s015 s016 s017 s020 s026 s101 s104 s105 s107 "
    "s902 s905 s907".split()
)
PARTS = ("39", "czytane", "kontrolne", "szpitalne", "v1")


def part(dataset: str, key: str) -> str:
    if dataset == "synthetic_v1":
        return "v1"
    if dataset == "real_dev":
        return "szpitalne"
    return "czytane" if key.split("_")[0] in READ else "kontrolne"


Scores = dict[tuple[str, str], stats.Documents]  # (model, part) -> counts per report


def score(answers: dict, sets: dict[str, datasets.Dataset], names: tuple[str, ...]) -> Scores:
    found: Scores = {}
    for (model, dataset), results in answers.items():
        for key in sets[dataset].gold:
            counts = records.counts(sets[dataset], key, results[key], names)
            group = part(dataset, key)
            for name in {group, "39" if group != "v1" else "v1"}:
                found.setdefault((model, name), {})[f"{dataset}/{key}"] = counts
    return found


def accuracy(scores: Scores, model: str, group: str) -> float:
    counts = scores[model, group].values()
    total = sum(stats.COLUMNS["n"](d) for d in counts)
    return sum(d["correct"] for d in counts) / total


def mean(scores: Scores, group: str) -> float:
    return sum(accuracy(scores, m.key, group) for m in MODELS) / len(MODELS)


def ladder(data_root: Path, paths: "Paths") -> None:
    """Adds the rules one by one, in their order, then leaves each one out of the full list."""
    sets, answers = {}, {}
    for dataset in TUNING:
        for model in MODELS:
            found = runner.answers(Run(model, dataset, 1), paths)
            if found:
                answers[model.key, dataset] = found
                sets[dataset] = sets.get(dataset) or datasets.load(dataset, data_root)
    groups = [g for g in PARTS if g != "v1" or "synthetic_v1" in sets]
    if {d for _, d in answers} < {"real_dev", "synthetic_dev"}:
        raise StudyError(f"Brak odpowiedzi na 39 opisów w {paths.answers}")

    def line(label: str, scores: Scores, before: Scores | None = None) -> None:
        cells = [mean(scores, g) - (mean(before, g) if before else 0) for g in groups]
        print(f"{label:28}" + "".join(f"{c:{'+' if before else ''}10.3f}" for c in cells))

    print(f"{'średnia trzech modeli':28}" + "".join(f"{g:>10}" for g in groups))
    start = previous = score(answers, sets, ())
    line("bez reguł", start)
    names = tuple(RULES)
    for n, name in enumerate(names, start=1):
        scores = score(answers, sets, names[:n])
        line(f"+ {name}", scores, previous)
        previous = scores
    line("wszystkie reguły", previous)
    for model in MODELS:
        print(
            f"  {model.label:26}"
            + "".join(f"{accuracy(previous, model.key, g):10.3f}" for g in groups)
        )
    print("\nGdy usunąć jedną regułę z pełnej listy:")
    for name in names:
        line(f"- {name}", score(answers, sets, tuple(n for n in names if n != name)), previous)
