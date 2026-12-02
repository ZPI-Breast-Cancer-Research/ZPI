"""Whether a trained candidate may be proposed: candidate vs the version in use, case by case.

Pure Python. Both models predict the same cases, so the comparison is paired: the per-case
Dice difference, its mean and a bootstrap 95% interval. Two sets (docs/active-learning.md):

- ``mamamia``: fold-0 validation of Dataset501. Guards against forgetting: the candidate may
  lose at most ``max_drop`` of mean Dice there.
- ``app``: the app holdout (verified masks never trained on). The candidate is rejected when it
  is clearly worse: the mean drops by more than ``app_margin``, or the whole interval is below 0.
  With fewer than ``min_app`` cases the set is too small to say anything and only noted.

The rule is "not worse", not "better": a handful of holdout cases cannot prove an improvement,
and a candidate only becomes a proposal; a person decides about the promotion.
"""

from dataclasses import asdict, dataclass, field

import numpy as np


@dataclass(frozen=True)
class Comparison:
    n: int
    candidate: float  # mean Dice
    baseline: float
    diff: float  # mean of candidate - baseline per case
    ci_low: float
    ci_high: float


@dataclass
class Decision:
    accepted: bool
    reasons: list[str] = field(default_factory=list)  # why it was rejected
    notes: list[str] = field(default_factory=list)  # what the person should know anyway

    def as_dict(self, **sets: Comparison | None) -> dict:
        return {
            "accepted": self.accepted,
            "reasons": self.reasons,
            "notes": self.notes,
            **{name: asdict(value) if value else None for name, value in sets.items()},
        }


def paired(
    candidate: dict[str, float], baseline: dict[str, float], rounds: int = 2000, seed: int = 0
) -> Comparison | None:
    """Comparison on the cases both have; None when there is none."""
    cases = sorted(candidate.keys() & baseline.keys())
    if not cases:
        return None
    cand = np.array([candidate[c] for c in cases], dtype=float)
    base = np.array([baseline[c] for c in cases], dtype=float)
    diff = cand - base
    rng = np.random.default_rng(seed)
    means = diff[rng.integers(0, len(diff), size=(rounds, len(diff)))].mean(axis=1)
    low, high = np.percentile(means, [2.5, 97.5])
    return Comparison(
        n=len(cases),
        candidate=round(float(cand.mean()), 4),
        baseline=round(float(base.mean()), 4),
        diff=round(float(diff.mean()), 4),
        ci_low=round(float(low), 4),
        ci_high=round(float(high), 4),
    )


def decide(
    mamamia: Comparison | None,
    app: Comparison | None,
    max_drop: float = 0.02,
    app_margin: float = 0.02,
    min_app: int = 5,
) -> Decision:
    decision = Decision(accepted=True)
    if mamamia is None:
        decision.reasons.append("Brak przypadków walidacyjnych MAMA-MIA do porównania.")
    elif mamamia.diff < -max_drop:
        decision.reasons.append(
            f"Spadek Dice na walidacji MAMA-MIA o {-mamamia.diff:.3f} "
            f"(dozwolone {max_drop:.3f}): model zapomina dane bazowe."
        )

    if app is None or app.n < min_app:
        decision.notes.append(
            f"Holdout z aplikacji ma {app.n if app else 0} przypadków (minimum {min_app}); "
            "oceniono tylko MAMA-MIA."
        )
    elif app.diff < -app_margin:
        decision.reasons.append(
            f"Średni Dice na holdoucie aplikacji niższy o {-app.diff:.3f} "
            f"(dozwolone {app_margin:.3f})."
        )
    elif app.ci_high < 0:
        decision.reasons.append(
            f"Na holdoucie aplikacji kandydat jest istotnie gorszy "
            f"(95% CI różnicy {app.ci_low:.3f}..{app.ci_high:.3f})."
        )
    elif app.ci_low > 0:
        decision.notes.append(
            f"Na holdoucie aplikacji kandydat jest istotnie lepszy (+{app.diff:.3f})."
        )
    else:
        decision.notes.append(
            f"Na holdoucie aplikacji różnica {app.diff:+.3f} mieści się w szumie "
            f"(95% CI {app.ci_low:.3f}..{app.ci_high:.3f})."
        )

    decision.accepted = not decision.reasons
    return decision
