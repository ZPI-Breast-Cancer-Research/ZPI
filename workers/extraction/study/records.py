"""One JSON per run with its conditions and the counts of every report: numbers only, no text of
a report or an answer, so the files can be published."""

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..evaluation import evaluate
from ..evaluation.tracking import git_state
from ..schema import EkstrakcjaBadania, ExtractionResult
from ..structuring.checks import check_extraction
from ..structuring.postprocess import apply_rules
from . import datasets
from .plan import CURRENT, Run

if TYPE_CHECKING:
    from .runner import Paths

# gold, found and paired: an item that was not paired is missed or spurious as a whole
ENTITIES = ("zmiany", "obserwacje", "wezly")
CATEGORIES = ("0", "1", "2", "3", "4", "4a", "4b", "4c", "5", "6")
# enough for field_accuracy, for each rule left out
ACCURACY = ("correct", "wrong", "missed", "spurious", "unpaired")
SIDES = ("zmiana.strona", "wezel.strona")
VERSION_FILE = Path(__file__).parents[1] / "VERSION.json"  # in the package, which has no git
BIRADS = re.compile(
    r"bi[\s-]*rads\W{0,3}(?:kat\w*\W{0,2})?([0-6])\s*([abc])?(?![\w])", re.IGNORECASE
)


def code_state() -> dict[str, Any]:
    state = git_state()
    if state["git_commit"] is None and VERSION_FILE.exists():
        return json.loads(VERSION_FILE.read_text(encoding="utf-8"))
    return state


def save(
    run: Run,
    data: datasets.Dataset,
    paths: "Paths",
    *,
    trial: bool,
    rules: tuple[str, ...] = (),
) -> None:
    """The answers as they are and, for the current prompt, once more corrected by ``rules``."""
    from . import runner

    answers = runner.answers(run, paths)
    if data.gold.keys() - answers.keys():
        return
    meta = runner._meta(run, paths)
    about = runner.about(run, paths)
    paths.runs.mkdir(parents=True, exist_ok=True)

    def scored(names: tuple[str, ...]) -> dict[str, Any]:
        return {
            key: {**counts(data, key, answers[key], names), **{
                k: about.get(key, {}).get(k) for k in ("throttled", "heat_retries", "restarts")}}
            for key in data.gold
        }  # fmt: skip

    record = {
        "run": run.name,
        "model": run.model.key,
        "dataset": run.dataset,
        "repeat": run.repeat,
        "prompt": run.prompt,
        "rules": [],
        "trial": trial,
        "file": run.model.file.path,
        **(meta or {}),
        "scored_by": code_state(),  # "code" is the one that asked the model
        "documents": scored(()),
    }
    runner._write_json(paths.runs / f"{run.name}.json", record)
    if rules and run.prompt == CURRENT:
        without = {
            name: {
                key: {k: d[k] for k in ACCURACY}
                for key, d in scored(tuple(r for r in rules if r != name)).items()
            }
            for name in rules
        }
        corrected = {**record, "rules": list(rules), "documents": scored(rules), "without": without}
        runner._write_json(paths.runs / f"{run.name}__reguly.json", corrected)


def counts(
    data: datasets.Dataset, key: str, result: ExtractionResult, rules: tuple[str, ...] = ()
) -> dict[str, Any]:
    """The counts of one report; their sums give the scores of a set."""
    text = data.texts[key]
    if result.data is not None:
        # with the checks of the current code, not of the day the model was asked
        fixed = apply_rules(result.data, result.text, rules) if rules else result.data
        result = result.model_copy(
            update={"data": fixed, "warnings": check_extraction(fixed, result.text)}
        )
    report = evaluate({key: data.gold[key]}, {key: result}, include_leaked=True)
    total = report.group_score()
    out: dict[str, Any] = {
        "ok": result.status == "ok",
        "attempts": result.attempts,
        "seconds": result.llm_seconds,
        "correct": total.correct,
        "wrong": total.wrong,
        "missed": total.missed,
        "spurious": total.spurious,
        "unpaired": [report.unpaired.missed, report.unpaired.spurious],
        "uncertainty": result.uncertainty,
        "error_rate": report.uncertainty.errors[key],
        "side_errors": sum(report.fields[f].wrong for f in SIDES if f in report.fields),
        "fields": {
            name: [s.correct, s.wrong, s.missed, s.spurious]
            for name, s in sorted(report.fields.items())
        },
    }
    for entity in ENTITIES:
        e = report.entities.get(entity)
        out[entity] = [e.gold, e.predicted, e.matched] if e else [0, 0, 0]
    gold = data.gold[key].wniosek.birads
    found = regex_birads(text)
    out["birads"] = _one(gold, result.data.wniosek.birads if result.data else None)
    out["birads_regex"] = _one(gold, found)
    out["foreign_words"] = foreign_words(result.data, text)
    out["answer_sha"] = _sha(result.data)
    return out


def _one(gold: str | None, found: str | None) -> list[int]:
    """[right, counted], as the scorer counts a field: nothing expected and found is no case."""
    return [int(gold == found), 1] if gold or found else [0, 0]


def regex_birads(text: str) -> str | None:
    """The highest BI-RADS category of the text: the baseline without a model."""
    found = [digit + letter.lower() for digit, letter in BIRADS.findall(text)]
    return max((f for f in found if f in CATEGORIES), key=CATEGORIES.index, default=None)


def foreign_words(data: EkstrakcjaBadania | None, text: str) -> list[int]:
    """[words of quotes and conclusion (4+ letters) missing in the report, all of them]."""
    if data is None:
        return [0, 0]
    source = set(re.findall(r"\w{4,}", text.lower()))
    quotes = [data.wniosek.tekst or ""]
    quotes += [o.cytat for z in data.zmiany for o in z.obserwacje] + [w.cytat for w in data.wezly]
    words = re.findall(r"\w{4,}", " ".join(quotes).lower())
    return [sum(w not in source for w in words), len(words)]


def _sha(data: EkstrakcjaBadania | None) -> str | None:
    import hashlib

    return hashlib.sha256(data.model_dump_json().encode()).hexdigest()[:12] if data else None


def load(directory: Path) -> list[dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(directory.glob("*__r*.json"))]
