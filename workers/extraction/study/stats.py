"""Scores of a set from the counts of its reports, with a paired bootstrap over reports."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from ..evaluation.scores import spearman
from .plan import StudyError

SAMPLES = 10_000
SEED = 0
Documents = dict[str, dict[str, Any]]

COLUMNS: dict[str, Callable[[dict[str, Any]], float]] = {
    "correct": lambda d: d["correct"],
    "n": lambda d: d["correct"] + d["wrong"] + d["missed"] + d["spurious"] + sum(d["unpaired"]),
    "n_paired": lambda d: d["correct"] + d["wrong"] + d["missed"] + d["spurious"],
    **{
        f"{entity}_{name}": lambda d, entity=entity, i=i: d[entity][i]
        for entity in ("zmiany", "wezly")
        for i, name in enumerate(("gold", "predicted", "matched"))
    },
    **{
        f"{name}_{part}": lambda d, name=name, i=i: d[name][i]
        for name in ("birads", "birads_regex", "foreign_words")
        for i, part in enumerate(("hit", "n"))
    },
    "seconds": lambda d: d["seconds"] or 0,
    "timed": lambda d: d["seconds"] is not None,
}
ORDER = {name: i for i, name in enumerate(COLUMNS)}


def _ratio(top: np.ndarray, bottom: np.ndarray) -> np.ndarray:
    return np.where(bottom > 0, top / np.where(bottom > 0, bottom, 1), np.nan)


def _share(top: str, bottom: str) -> Callable[[np.ndarray], np.ndarray]:
    return lambda s: _ratio(s[..., ORDER[top]], s[..., ORDER[bottom]])


def _f1(entity: str) -> Callable[[np.ndarray], np.ndarray]:
    gold, predicted, matched = (ORDER[f"{entity}_{k}"] for k in ("gold", "predicted", "matched"))
    return lambda s: _ratio(2 * s[..., matched], s[..., gold] + s[..., predicted])


# ``field_accuracy`` counts the filled fields of left out and made up lesions, observations and
# nodes as errors. ``paired_accuracy`` leaves them out; it is what ``evaluation`` and the
# ``experiment`` command call ``field_accuracy``.
METRICS = {
    "field_accuracy": _share("correct", "n"),
    "paired_accuracy": _share("correct", "n_paired"),
    "zmiany_f1": _f1("zmiany"),
    "wezly_f1": _f1("wezly"),
    "birads": _share("birads_hit", "birads_n"),
    "birads_regex": _share("birads_regex_hit", "birads_regex_n"),
    "obce_slowa": _share("foreign_words_hit", "foreign_words_n"),
    "czas": _share("seconds", "timed"),
}


@dataclass
class Estimate:
    value: float
    low: float
    high: float
    n: int

    @property
    def clear(self) -> int:
        """1 or -1 when the whole interval is on one side of zero, otherwise 0."""
        return 1 if self.low > 0 else -1 if self.high < 0 else 0


def estimate(documents: Documents, metric: str, level: float = 0.95) -> Estimate:
    table = _table(documents)
    score = METRICS[metric]
    return _estimate(float(score(table.sum(axis=0))), score(_resampled(table)), level, len(table))


def difference(a: Documents, b: Documents, metric: str, level: float = 0.95) -> Estimate:
    """a - b on the same reports, drawn together."""
    if a.keys() != b.keys():
        raise StudyError("Porównywane przebiegi mają różne opisy")
    ta, tb, score = _table(a), _table({key: b[key] for key in a}), METRICS[metric]
    point = float(score(ta.sum(axis=0)) - score(tb.sum(axis=0)))
    return _estimate(point, score(_resampled(ta)) - score(_resampled(tb)), level, len(ta))


def correlation(documents: Documents) -> Estimate | None:
    """Spearman's rho of uncertainty and the share of errors."""
    x = np.array([d["uncertainty"] for d in documents.values()])
    y = np.array([d["error_rate"] for d in documents.values()])
    rho = spearman(x.tolist(), y.tolist())
    if rho is None:
        return None
    samples = [spearman(x[i].tolist(), y[i].tolist()) for i in _draws(len(x))]
    kept = np.array([np.nan if s is None else s for s in samples])
    return _estimate(rho, kept, 0.95, len(x))


def errors(document: dict[str, Any]) -> dict[str, int]:
    """Errors of one report by kind. A lesion, observation or node left out (or made up) counts
    as one error here, however many of its fields ``field_accuracy`` counts."""
    out = {kind: document[kind] for kind in ("missed", "spurious", "wrong")}
    for entity in ("zmiany", "obserwacje", "wezly"):
        gold, predicted, matched = document[entity]
        out["missed"] += gold - matched
        out["spurious"] += predicted - matched
    return out


def errors_found(documents: Documents, checked: int, order: Sequence[str] | None = None) -> float:
    """Share of all errors in the ``checked`` most uncertain reports."""
    wrong = {k: sum(errors(d).values()) for k, d in documents.items()}
    ranked = order or sorted(documents, key=lambda k: (-documents[k]["uncertainty"], k))
    total = sum(wrong.values())
    return sum(wrong[k] for k in ranked[:checked]) / total if total else 0.0


def _table(documents: Documents) -> np.ndarray:
    if not documents:
        raise StudyError("Pusty zbiór")
    return np.array([[f(d) for f in COLUMNS.values()] for d in documents.values()], dtype=float)


def _draws(n: int) -> np.ndarray:
    return np.random.default_rng(SEED).integers(0, n, size=(SAMPLES, n))


def _resampled(table: np.ndarray) -> np.ndarray:
    return table[_draws(len(table))].sum(axis=1)


def _estimate(point: float, samples: np.ndarray, level: float, n: int) -> Estimate:
    samples = samples[~np.isnan(samples)]
    if not len(samples):
        return Estimate(point, float("nan"), float("nan"), n)
    low, high = np.quantile(samples, [(1 - level) / 2, (1 + level) / 2])
    return Estimate(point, float(low), float(high), n)
