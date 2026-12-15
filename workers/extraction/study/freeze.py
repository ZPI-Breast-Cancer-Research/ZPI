"""``experiments/FREEZE.json``: the prompt and the rules fixed before the test set is opened."""

import hashlib
import json
from pathlib import Path
from typing import Any

from ..evaluation.tracking import git_state, prompt_sha
from ..structuring import postprocess
from ..structuring.prompting import PROMPT_VERSION
from .plan import StudyError

PACKAGE = Path(__file__).parents[1]
FREEZE_FILE = PACKAGE / "experiments" / "FREEZE.json"
RULE_FILES = ("structuring/postprocess.py", "structuring/report_text.py", "matching.py")


def rules_sha() -> str:
    """Of the code of the rules; the same on Windows and Linux."""
    digest = hashlib.sha256()
    for name in RULE_FILES:
        digest.update((PACKAGE / name).read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:16]


def frozen() -> dict[str, Any]:
    """What was frozen, or an error when the code is not that any more."""
    if not FREEZE_FILE.exists():
        raise StudyError(
            "Zbiór testowy jest zamknięty: prompt i reguły nie są jeszcze zamrożone "
            f"(brak {FREEZE_FILE.name})"
        )
    found = json.loads(FREEZE_FILE.read_text(encoding="utf-8"))
    if found.get("prompt_sha") != prompt_sha():
        raise StudyError("Prompt jest inny niż zamrożony; nie uruchamiam zbioru testowego")
    if found.get("rules_sha") != rules_sha():
        raise StudyError("Kod reguł jest inny niż zamrożony; nie uruchamiam zbioru testowego")
    return found


def write(without: list[str]) -> dict[str, Any]:
    if FREEZE_FILE.exists():
        raise StudyError(f"{FREEZE_FILE.name} już istnieje; zamraża się raz, przed testem")
    if unknown := set(without) - postprocess.RULES.keys():
        raise StudyError(f"Nie ma reguł: {', '.join(sorted(unknown))}")
    state = git_state()
    if state["git_dirty"]:
        raise StudyError("Najpierw zacommituj zmiany; zamrożenie wskazuje konkretny commit")
    found = {
        "commit": state["git_commit"],
        "prompt_version": PROMPT_VERSION,
        "prompt_sha": prompt_sha(),
        "rules": [n for n in postprocess.RULES if n not in without],
        "rules_sha": rules_sha(),
    }
    text = json.dumps(found, ensure_ascii=False, indent=1) + "\n"
    FREEZE_FILE.write_text(text, encoding="utf-8", newline="\n")
    return found
