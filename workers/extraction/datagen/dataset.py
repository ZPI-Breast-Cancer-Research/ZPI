"""Files of a synthetic test set.

<dir>/plan.json            scenarios, with the seed they came from
<dir>/prompts/A-01.md      what to paste into the chat of author A
<dir>/answers/A-01.md      what it answered, saved by hand
<dir>/dev, <dir>/test      reports in the layout of data/ground_truth (<id>.json, text/<id>.txt)
<dir>/build.json           what was rejected and what a person should look at
"""

import json
import re
from pathlib import Path

from ..errors import EvaluationDataError
from ..evaluation import load_transcripts
from .authoring import (
    BATCH,
    MARKED,
    Report,
    assemble,
    copied_words,
    parse_answers,
    prompt,
    similar_sentences,
    write_prompts,
)
from .scenarios import Scenario, plan

REAL_LIMIT = 0.85  # this close to a sentence of a real report may be a leak
REPEAT_LIMIT = 0.95
COPY_LIMIT = 4  # words in a row; rule 2 of the prompt allows 3


def create(directory: Path, count: int, seed: int, pilot: int = 10, dev: float = 0.4) -> list[Path]:
    path = directory / "plan.json"
    if path.exists():  # answers belong to one plan; a new one would silently not match them
        raise EvaluationDataError(f"{path} already exists")
    scenarios = plan(count, seed, pilot=pilot, dev=dev)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "answers").mkdir(exist_ok=True)
    content = {"seed": seed, "scenarios": [s.model_dump(mode="json") for s in scenarios]}
    _write_json(path, content)
    return write_prompts(scenarios, directory / "prompts")


def build(directory: Path, real: Path) -> dict:
    raw = json.loads((directory / "plan.json").read_text(encoding="utf-8"))
    scenarios = [Scenario.model_validate(s) for s in raw["scenarios"]]
    answers: dict = {}
    files = sorted((directory / "answers").glob("*.md"), key=lambda p: ("retry" in p.name, p.name))
    for path in files:
        new = parse_answers(path.read_text(encoding="utf-8-sig"))
        if "retry" in path.name:  # a second version replaces the first
            answers |= new
            continue
        if twice := sorted(set(new) & set(answers)):
            raise EvaluationDataError(f"{path.name}: already answered in another file: {twice}")
        answers |= new

    reports = [assemble(s, *answers[s.id]) for s in scenarios if s.id in answers]
    done = [r for r in reports if not r.problems]
    for report in reports:
        _save(directory, report)
    real_texts = list(load_transcripts(real).values())
    summary = {
        "written": len(done),
        "test": [r.scenario.id for r in reports if r.scenario.split == "test"],
        "unanswered": len(scenarios) - len(reports),
        "real_reports_compared": len(real_texts),
        "rejected": {r.scenario.id: r.problems for r in reports if r.problems},
        "copied_facts": _copied_facts(scenarios, answers),
        "to_check": {},
    }
    _write_retries(directory / "prompts", [r for r in reports if r.problems])
    for report in done:
        others = [r.text for r in done if r is not report]
        notes = report.notes + [
            f"{why} ({score}): {sentence}"
            for why, texts, limit in (
                ("like a real report", real_texts, REAL_LIMIT),
                ("repeated in the set", others, REPEAT_LIMIT),
            )
            for score, sentence in similar_sentences(report.text, texts, limit)
        ]
        if notes:
            summary["to_check"][report.scenario.id] = notes
    _write_json(directory / "build.json", summary)
    return summary


def _write_retries(directory: Path, rejected: list[Report]) -> None:
    """Prompts asking again for the rejected reports; nobody has to read them to correct them.

    ``A-retry2-1.md``: author, round, file of the round. Answered prompts stay as a record."""
    answered = {p.name for p in (directory.parent / "answers").glob("*-retry*.md")}
    for old in directory.glob("*-retry*.md"):
        if old.name not in answered:
            old.unlink()
    rounds = [int(m[1]) for name in answered if (m := re.search(r"-retry(\d+)-", name))]
    for author in sorted({r.scenario.author for r in rejected}):
        own = [r for r in rejected if r.scenario.author == author]
        for n, start in enumerate(range(0, len(own), BATCH), start=1):
            part = own[start : start + BATCH]
            text = prompt([r.scenario for r in part], {r.scenario.id: r.problems for r in part})
            directory.mkdir(parents=True, exist_ok=True)
            name = f"{author}-retry{max(rounds, default=0) + 1}-{n}.md"
            (directory / name).write_text(text, encoding="utf-8")


def _copied_facts(scenarios: list[Scenario], answers: dict) -> dict[str, str]:
    """Per answer file author: how many facts the text repeats almost word for word."""
    counts: dict[str, list[int]] = {}
    for scenario in scenarios:
        if scenario.id not in answers:
            continue
        fragments = dict(MARKED.findall(answers[scenario.id][0]))
        count = counts.setdefault(scenario.author, [0, 0])
        for fact in scenario.facts:
            count[0] += copied_words(fact.say, fragments.get(fact.id, "")) >= COPY_LIMIT
            count[1] += 1
    return {author: f"{copied}/{total}" for author, (copied, total) in sorted(counts.items())}


def _save(directory: Path, report: Report) -> None:
    name, split = report.scenario.id, directory / report.scenario.split
    gold, text = split / f"{name}.json", split / "text" / f"{name}.txt"
    if report.problems or report.gold is None:  # nothing left over from an earlier, good answer
        gold.unlink(missing_ok=True)
        text.unlink(missing_ok=True)
        return
    text.parent.mkdir(parents=True, exist_ok=True)
    text.write_text(report.text, encoding="utf-8")
    _write_json(gold, {"source": f"{name}.jpg", "data": report.gold.model_dump(mode="json")})


def _write_json(path: Path, content: dict) -> None:
    path.write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
