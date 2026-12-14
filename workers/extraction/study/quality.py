"""How varied the sets are: numbers only, computed from the texts and the gold data."""

import math
import random
import re
import statistics
from collections import Counter
from itertools import combinations

from .datasets import Dataset

SAMPLE, ROUNDS, WINDOW = 12, 200, 50
CATEGORIES = 10  # BI-RADS 0, 1, 2, 3, 4, 4a, 4b, 4c, 5, 6
Vector = dict[tuple[str, ...], float]


def words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", text.lower())


def grams(tokens: list[str], n: int) -> list[tuple[str, ...]]:
    return [tuple(tokens[i : i + n]) for i in range(len(tokens) - n + 1)]


def vectors(documents: list[list[str]]) -> list[Vector]:
    """TF-IDF of single words and pairs, length 1."""
    terms = [Counter(grams(d, 1) + grams(d, 2)) for d in documents]
    df = Counter(t for c in terms for t in c)
    out = []
    for counts in terms:
        v = {t: n * (math.log((1 + len(documents)) / (1 + df[t])) + 1) for t, n in counts.items()}
        size = math.sqrt(sum(x * x for x in v.values())) or 1
        out.append({t: x / size for t, x in v.items()})
    return out


def cosine(a: Vector, b: Vector) -> float:
    return sum(x * b.get(t, 0.0) for t, x in a.items())


def similarities(documents: list[list[str]]) -> list[float]:
    return [cosine(a, b) for a, b in combinations(vectors(documents), 2)]


def mattr(tokens: list[str]) -> float:
    """Moving-average type-token ratio."""
    if len(tokens) <= WINDOW:
        return len(set(tokens)) / len(tokens)
    windows = range(len(tokens) - WINDOW + 1)
    return statistics.mean(len(set(tokens[i : i + WINDOW])) / WINDOW for i in windows)


def distinct(documents: list[list[str]], n: int = 4) -> float:
    found = [g for d in documents for g in grams(d, n)]
    return len(set(found)) / len(found)


def entropy(counts: Counter) -> float:
    """1.0: all BI-RADS categories equally common."""
    total = sum(counts.values())
    if not total:
        return 0.0
    return -sum(n / total * math.log(n / total) for n in counts.values()) / math.log(CATEGORIES)


def describe(data: Dataset, hospital: Dataset | None = None) -> dict[str, float]:
    """``hospital``: the set whose vocabulary should be covered."""
    documents = [words(t) for _, t in sorted(data.texts.items())]
    rng = random.Random(0)
    rounds = ROUNDS if len(documents) > SAMPLE else 1
    samples = [rng.sample(documents, min(SAMPLE, len(documents))) for _ in range(rounds)]
    lengths = [len(d) for d in documents]
    categories = Counter(str(g.wniosek.birads) for g in data.gold.values() if g.wniosek.birads)
    out = {
        "distinct4": statistics.mean(distinct(s) for s in samples),
        "cos": statistics.mean(statistics.mean(similarities(s)) for s in samples),
        "maxcos": max(similarities(documents)),
        "mattr": statistics.mean(mattr(d) for d in documents),
        "words": statistics.mean(lengths),
        "words_sd": statistics.pstdev(lengths),
        "entropia": entropy(categories),
    }
    if hospital:
        own = {w for d in documents for w in d}
        theirs = [w for t in hospital.texts.values() for w in words(t)]
        out["pokrycie"] = sum(w in own for w in theirs) / len(theirs)
    return out


def closest(test: Dataset, tuning: list[Dataset]) -> float:
    """The highest similarity between a test report and a tuning report."""
    first = [words(t) for t in test.texts.values()]
    second = [words(t) for d in tuning for t in d.texts.values()]
    everything = vectors(first + second)
    return max(cosine(a, b) for a in everything[: len(first)] for b in everything[len(first) :])
