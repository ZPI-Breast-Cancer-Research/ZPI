"""Named rules that correct an extraction. Empty on purpose: each rule is added together with the
tuning report that asked for it. Rules run when saved answers are scored, so trying one never
needs the model again.
"""

from collections.abc import Callable

from ..schema import EkstrakcjaBadania

Rule = Callable[[EkstrakcjaBadania, str], EkstrakcjaBadania]
RULES: dict[str, Rule] = {}


def apply_rules(data: EkstrakcjaBadania, text: str, names: tuple[str, ...]) -> EkstrakcjaBadania:
    for name in names:
        data = RULES[name](data, text)
    return data
