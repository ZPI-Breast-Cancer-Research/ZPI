"""From scenarios to reports: the prompt for the writing LLM, and its answer turned into gold.

The author gets only facts and a style, never a real report. It marks in the text where each fact
is, ``[Z1U]...[/Z1U]``, and repeats the words that go to the gold verbatim. Code then takes the
quotes from the marks, fills the gold of the scenario and checks the text against the scenario:
an answer with a missing fact, a changed number or an added one is rejected, not repaired.

    write_prompts(plan, dir)  ->  prompts/<author>-<nn>.md, to paste into a chat
    answers/<author>-<nn>.md  <-  what the chat returned
    assemble(plan, answers)   ->  Report(text, gold, problems) per scenario
"""

import copy
import random
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

from pydantic import ValidationError

from ..matching import fold
from ..normalize import normalize_text
from ..schema import EkstrakcjaBadania
from ..structuring.checks import check_extraction
from .notes import PARTS, english, voice
from .scenarios import Scenario, Style

BATCH = 5  # reports per prompt; longer lists make chat models repeat themselves

STYLES = {
    Style.HOSPITAL: (
        "Zapis pracowni w szpitalu: krótkie zdania i równoważniki, skróty (kw, wym, wlk, gł, ok, "
        "poj, godz, usg, mgr). Zacznij od „Opis badania:”. Gdy są dwa badania, część usg otwiera "
        "„W badaniu usg”. Wniosek zaczyna się od „R.”."
    ),
    Style.NARRATIVE: (
        "Pełne, poprawne zdania bez skrótów (poza mm, cm i BI-RADS), język starannego lekarza. "
        "Nazwij badanie na początku, a przy dwóch badaniach wyraźnie oddziel ich opisy."
    ),
    Style.BRIEF: (
        "Jak najkrócej: równoważniki zdań, zero wstępów, kilka linii. Nazwij badanie jednym "
        "słowem na początku każdej części."
    ),
    Style.NO_HEADER: (
        "Sam opis: bez nagłówka, daty i tytułów części. Nie pisz, jakie to badanie – czytelnik "
        "ma to poznać po treści. Wniosku, jeśli jest, nie zapowiadaj słowem „wniosek”."
    ),
}
STYLES[Style.RETYPED] = STYLES[Style.NARRATIVE]  # the typing errors are added by ``retype``

RULES = """\
Jesteś radiologiem, który opisuje badania piersi. Napisz po polsku fikcyjne opisy; nie dotyczą
żadnej prawdziwej osoby. Posłużą do sprawdzania programu, który wyciąga dane z opisów.

Zasady:
1. Dla każdego opisu dostajesz styl, sposób pisania i listę faktów. Napisz wszystkie fakty i nic
   ponad nie: żadnych dodatkowych cech, rozpoznań, liczb, dat ani nazwisk.
2. Fakty są notatkami po angielsku, żebyś nie miał czego przepisać. Nie tłumacz ich słowo w słowo:
   napisz to, co w polskim opisie napisałby radiolog. Określenie zmiany (np. „suspicious
   solid mass”) mówi, co widać; nazwij to tak, jak się to nazywa w pracowni.
   Nie używaj słowa „rak”; można napisać „nowotwór złośliwy”.
3. Liczby pisz cyframi, z przecinkiem dziesiętnym, w tych samych jednostkach. Nie zmieniaj strony,
   godziny ani kategorii BI-RADS. Kształt i brzeg to osobne cechy: „nieregularny” pisz tylko
   o kształcie i tylko wtedy, gdy jest w notatce.
4. Każdy opis pisz od nowa. Żadne zdanie nie może się powtórzyć w innym opisie, także zdania o tym,
   co prawidłowe (skóra, węzły, brak zmian). Trzymaj się podanego sposobu pisania; kolejność
   faktów w obrębie badania jest dowolna.
5. Każdy fakt obejmij znacznikami z jego identyfikatorem: [Z1U]...[/Z1U]. Jeden fakt to jeden ciągły
   fragment w jednej parze znaczników, także gdy ma kilka zdań; fragmenty nie mogą się
   zagnieżdżać ani nachodzić na siebie. Znacznik otwórz na samym początku zdania: strona (lewa,
   prawa), miejsce, godzina i wszystkie liczby muszą być w środku. Poza znacznikami mogą być
   tylko tytuły i słowa łączące, bez liczb. BI-RADS i zalecenie też są w środku [W1]...[/W1].
   Identyfikator przepisz dokładnie z listy faktów: BUD, MZ, SKO, BRAKM, BRAKU, WNM, WNU i inne
   to też identyfikatory, nie zamieniaj ich na Z1M ani Z1U. Każdy wystąpi dokładnie raz.
6. Pod opisem, po linii ---, podaj słowa, o które prosi fakt („przepisz:”), DOKŁADNIE w tej formie,
   w jakiej stoją w opisie (ten sam przypadek): budowa – określenie utkania; stan – określenie
   skóry; typ – nazwa zmiany, bez cech takich jak kształt i wymiar; lokalizacje – położenie
   w piersi bez godziny i odległości; uwagi – cecha węzła; tekst – treść wniosku bez BI-RADS
   i zalecenia; zalecenie – samo zalecenie.

Odpowiedz tylko opisami, wszystkie w jednym bloku kodu (```), w takim układzie (przykład
z innej dziedziny):

### p001
Badanie kolana.
[Z1U]W kolanie prawym od strony przyśrodkowej torbiel Bakera o wymiarach 31 x 12 mm.[/Z1U]
[W1]Torbiel podkolanowa – obserwacja.[/W1]
---
Z1U typ = torbiel Bakera
Z1U lokalizacje = od strony przyśrodkowej
W1 tekst = Torbiel podkolanowa
W1 zalecenie = obserwacja
"""


def prompt(scenarios: Iterable[Scenario], rejected: dict[str, list[str]] | None = None) -> str:
    parts = [RULES, "Opisy do napisania:"]
    for s in scenarios:
        lines = [f"### {s.id}", f"Styl: {STYLES[s.style]}", f"Sposób pisania: {voice(s)}."]
        if rejected:
            lines.append(f"Poprzednia wersja odrzucona: {'; '.join(rejected[s.id])}")
        part = None
        for fact in s.facts:
            if fact.part != part:
                part = fact.part
                lines.append(f"{PARTS[part]}:")
            ask = f" (przepisz: {', '.join(fact.copied)})" if fact.copied else ""
            lines.append(f"- {fact.id}: {english(fact.say)}{ask}")
        parts.append("\n".join(lines))
    return "\n\n".join(parts) + "\n"


def write_prompts(scenarios: list[Scenario], directory: Path) -> list[Path]:
    """One file per author and batch: the pilot first, then dev, then test, never mixed.

    Test files go to a chat nobody who tunes the rules reads.
    """
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for author in sorted({s.author for s in scenarios}):
        own = [s for s in scenarios if s.author == author]
        groups = [
            [s for s in own if s.pilot],
            [s for s in own if s.split == "dev" and not s.pilot],
            [s for s in own if s.split == "test"],
        ]
        batches = [g[i : i + BATCH] for g in groups for i in range(0, len(g), BATCH)]
        for number, batch in enumerate(batches, start=1):
            path = directory / f"{author}-{number:02d}.md"
            path.write_text(prompt(batch), encoding="utf-8")
            paths.append(path)
    return paths


def as_in_text(value: str, fragment: str) -> str:
    """The words of ``value`` as the fragment inflects them, or ``value`` when they are not there.

    Authors list „kwadrant górno-zewnętrzny” for „w kwadrancie górno-zewnętrznym”. Each word has to
    begin the same, so „zewnętrzny” never becomes „wewnętrznym”, nor „jednorodna” „niejednorodna”.
    """
    if value in fragment:
        return value
    wanted = [fold(w) for w in re.findall(r"\w+", value)]
    found = list(re.finditer(r"\w+", fragment))
    for i in range(len(found) - len(wanted) + 1 if wanted else 0):
        run = found[i : i + len(wanted)]
        if all(_same_word(a, fold(m[0])) for a, m in zip(wanted, run, strict=True)):
            return fragment[run[0].start() : run[-1].end()]
    return value


def _same_word(a: str, b: str) -> bool:
    if a == b:
        return True
    stem = max(3, min(len(a), len(b)) - 3)
    return min(len(a), len(b)) > 3 and abs(len(a) - len(b)) <= 3 and a[:stem] == b[:stem]


def copied_words(say: str, fragment: str) -> int:
    """Longest run of words taken over from the fact: high means notes pasted, not a report."""
    a, b = (re.findall(r"\w+", fold(text)) for text in (say, fragment))
    return SequenceMatcher(None, a, b, autojunk=False).find_longest_match().size


# ---- answers -------------------------------------------------------------------------------------

MARKED = re.compile(r"\[([A-Z]+\d*[MU]?)\](.*?)\[/\1\]", re.S)
# [Z1U]...[/Z1U] [Z1U]...[/Z1U]: one fact in two sentences, marked sentence by sentence
REOPENED = re.compile(r"\[/([A-Z]+\d*[MU]?)\]\s*\[\1\]")
# [W1]Guz piersi lewej.[/W1] BI-RADS 5. Biopsja.: the category and advice belong to the line
CLOSED_EARLY = re.compile(r"\[/(W\d)\]([^\[]*?bi-?\s?rads[^\[]*?)(?=\s*(?:\[|\Z))", re.I)
ANY_MARK = re.compile(r"\[/?[A-Z]+\d*[MU]?\]")
CLOCK = re.compile(r"\b(?:na |w |o )?(?:godzinie|godz\.?|godzina) ?\d+", re.I)
NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
COPIED = re.compile(r"^(\w+) (\w+) ?= ?(.+)$")
BIRADS = re.compile(r"bi-?\s?rads\W*(\d[abc]?)", re.I)

EDGE = "(?:zarys|obrys|brzeg|granic|kontur)"
# Words for a feature, as stems of folded text. A fragment has to name each feature of its fact and
# no other value of it; a correct text with a synonym missing here means: add the synonym.
WORDS = {
    "ksztalt": {
        "okrągły": ["okragl", "kulist"],
        "owalny": ["owaln", "owoidaln", "jajowat", "elipsoidaln"],
        "nieregularny": ["nieregularn"],
    },
    "brzeg": {
        "obwiedziony": ["obwiedzion", "(?:ostro|dobrze|wyraznie|gladko) ograniczon",
                        "(?<!nie)(?<!nie )(?<!slabo )(?<!zle )odgraniczon",
                        "(?<!nie)wyrazn", f"(?<!nie)ostr[yoae]\\w* {EDGE}",
                        f"{EDGE}\\w* (?:\\w+ )?(?<!nie)ostr[yoae]", "gladk"],
        "nieostry": ["nieostr", "niewyrazn", "rozmyt", "zatart", "(?:slabo|zle|nie) ?odgraniczon"],
        "mikropłatowaty": ["mikroplat", "mikrolob", "drobnoplat", "mikrozrazik", "drobnozrazik"],
        "kątowy": ["katow", "kanciast", "zalaman"],
        "spikularny": ["spikul", "promienist", "gwiazdzist", "wypustk"],
    },
    "echogenicznosc": {
        "bezechowa": ["bezechow", "anecho"],
        "hipoechogeniczna": ["h[iy]poecho", "(?:obnizon|nisk)\\w* echogen"],
        "izoechogeniczna": ["izoecho", "echogenicznosc\\w* (?:zblizon|podobn)",
                            "(?:zblizon|podobn)\\w* echogen"],
        "hiperechogeniczna": ["h[iy]perecho", "(?:podwyzszon|wysok)\\w* echogen"],
        "złożona": ["mieszan\\w* echogen", "echogenicznosc\\w* (?:mieszan|zlozon)",
                    "zlozon\\w* echogen", "zlozon"],
    },
    "jednorodnosc": {
        "jednorodna": ["(?<!nie)jednorodn", "(?<!nie)jednolit", "homogen"],
        "niejednorodna": ["niejednorodn", "niejednolit", "heterogen"],
    },
}  # fmt: skip


@dataclass
class Report:
    scenario: Scenario
    text: str = ""
    gold: EkstrakcjaBadania | None = None
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # for a person to look at


def parse_answers(text: str) -> dict[str, tuple[str, dict[tuple[str, str], str]]]:
    """``{"s001": (marked text, {("Z1U", "typ"): "torbiel"})}`` from a pasted chat answer."""
    result = {}
    text = text.replace("\r\n", "\n").replace("\\[", "[").replace("\\]", "]")
    for block in re.split(r"^#+ *(?=s\d+\s*$)", text, flags=re.M)[1:]:
        name, _, rest = block.partition("\n")
        body, _, tail = rest.partition("\n---")
        words = {}
        for line in tail.splitlines():
            if match := COPIED.match(line.strip().removeprefix("- ")):
                words[match[1], match[2]] = match[3].strip()
        result[name.strip()] = (body.strip(), words)
    return result


def assemble(scenario: Scenario, marked: str, words: dict[tuple[str, str], str]) -> Report:
    report = Report(scenario)
    problems = report.problems
    marked = REOPENED.sub(" ", normalize_text(marked))
    marked = CLOSED_EARLY.sub(r"\2[/\1]", marked)
    words = {key: normalize_text(value) for key, value in words.items()}
    fragments = dict(MARKED.findall(marked))
    words = {
        (fact, name): " | ".join(as_in_text(part, fragments.get(fact, "")) for part in parts)
        if (parts := _parts(name, value))
        else value
        for (fact, name), value in words.items()
    }
    expected = {fact.id for fact in scenario.facts}
    found = [name for name, _ in MARKED.findall(marked)]
    if sorted(found) != sorted(expected):
        problems.append(
            f"facts missing {sorted(expected - set(found))}, "
            f"unknown {sorted(set(found) - expected)}, "
            f"repeated {sorted({f for f in found if found.count(f) > 1})}"
        )
        return report
    if ANY_MARK.search(MARKED.sub(lambda m: m[2], marked)):
        problems.append("nested or unpaired marks")
        return report

    outside = MARKED.sub("", marked)
    if NUMBER.search(outside):
        problems.append(f"a number outside the facts: {NUMBER.findall(outside)}")
    for fact in scenario.facts:
        fragment = fragments[fact.id]
        problems += [f"{fact.id}: {p}" for p in _check_fragment(scenario, fact, fragment)]
        for name in fact.copied:
            value = words.get((fact.id, name))
            if not value:
                problems.append(f"{fact.id}: no „{name}” under the report")
            for part in _parts(name, value or ""):
                if part not in fragment:
                    problems.append(f"{fact.id}: „{name}” is not verbatim: {part}")
    if problems:
        return report

    if scenario.style == Style.RETYPED:
        marked = retype(marked, words.values(), random.Random(scenario.id))
        fragments = dict(MARKED.findall(marked))
    text = MARKED.sub(lambda m: m[2], marked)
    if scenario.style == Style.HOSPITAL:
        text = f"{HEADER}\n\n{text}\n\n{FOOTER}"
    report.text = text + "\n"  # not normalised: that step cuts the header off

    try:
        report.gold = EkstrakcjaBadania.model_validate(_fill(scenario, fragments, words))
    except ValidationError as exc:
        problems.append(f"gold does not match the schema: {exc}")
        return report
    # Not a reason to reject: these are the rules under test, and a set kept to the wording they
    # know would flatter them.
    report.notes = [
        f"check_extraction: {w}" for w in check_extraction(report.gold, normalize_text(report.text))
    ]
    return report


HEADER = (
    "PRACOWNIA DIAGNOSTYKI CHORÓB PIERSI - SZPITAL TESTOWY\n"
    "Pacjentka: Anna Testowa (dane fikcyjne)\nData badania: 12-05-2025"
)
FOOTER = "Wykonał/a: lek. Jan Testowy\nOpis:"


def _parts(name: str, value: str) -> list[str]:
    if name != "lokalizacje":
        return [value]
    # the clock position and distances have fields of their own
    parts = [CLOCK.sub("", p).strip(" ,") for p in re.split(r"\||,(?!\d)", value)]
    return [p for p in parts if p and not NUMBER.search(p)]


def _check_fragment(scenario: Scenario, fact, fragment: str) -> list[str]:
    problems = []
    if fact.part == "wniosek":
        expected, got = BIRADS.findall(fact.say), BIRADS.findall(fragment)
        if [c.lower() for c in expected] != [c.lower() for c in got]:
            problems.append(f"BI-RADS {got} instead of {expected}")
        fragment = BIRADS.sub("", fragment)
        say = BIRADS.sub("", fact.say)
    else:
        say = fact.say
    if _numbers(fragment) != _numbers(say):
        problems.append(f"numbers {_numbers(fragment)} instead of {_numbers(say)}")

    folded = fold(fragment)
    sides = _sides(fold(say))
    if sides and _sides(folded) != sides:  # "obu piersiach" can be said in many ways: not checked
        problems.append(f"side {sorted(_sides(folded))} instead of {sorted(sides)}")
    for target in fact.targets:
        if ".obserwacje." not in target:
            continue
        if "mikrozwapnie" in fact.say:  # shapes of the grains, not of the lesion
            continue
        observation = _resolve(scenario.gold, target)
        for name, values in WORDS.items():
            named = [v for v, stems in values.items() if re.search("|".join(stems), folded)]
            expected = [observation[name]] if observation[name] else []
            if named != expected:
                problems.append(f"{name} {named} instead of {expected}")
    return problems


def _sides(folded: str) -> set[str]:
    """``{"lewa"}`` for "pierś lewa"; "prawidłowy" and "prawdopodobnie" are not a side."""
    return {
        side
        for side, stem in (("lewa", r"\blew"), ("prawa", r"\bpraw(?!i|d)"))
        if re.search(stem, folded)
    }


def _numbers(text: str) -> list[float]:
    return sorted(float(n.replace(",", ".")) for n in NUMBER.findall(text))


def _fill(scenario: Scenario, fragments: dict[str, str], words: dict) -> dict:
    gold = copy.deepcopy(scenario.gold)
    for fact in scenario.facts:
        for target in fact.targets:
            node = _resolve(gold, target)
            if fact.quoted:
                node["cytat"] = fragments[fact.id].strip()
            for name in fact.copied:
                value = words[fact.id, name]
                node[name] = _parts(name, value) if name == "lokalizacje" else value
    return gold


def _resolve(node, path: str):
    for key in path.split("."):
        node = node[int(key)] if key.isdigit() else node[key]
    return node


# ---- typing errors -------------------------------------------------------------------------------


def retype(marked: str, keep: Iterable[str], rng: random.Random, rate: float = 0.08) -> str:
    """Typing errors in about ``rate`` of the longer words, as in a report retyped in a hurry.

    Marks, numbers, BI-RADS and ``keep`` (words copied to the gold) stay as they are.

    EXAMPLE: "o owalnym kształcie i wyraźnych granicach" -> "o owalnym ksztalcie i wyraźnych
    grnaicach"
    """
    protected = [re.escape(p) for value in keep for p in value.split("|") if p.strip()]
    pattern = "|".join([r"\[/?\w+\]", r"(?i:bi-?rads)", *protected, r"[^\W\d_]{5,}"])

    def change(match: re.Match) -> str:
        word = match[0]
        if not re.fullmatch(r"[^\W\d_]{5,}", word) or word in protected or rng.random() > rate:
            return word
        if fold(word) != word.lower() and rng.random() < 0.6:  # diacritics left out
            return word.translate(str.maketrans("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", "acelnoszzACELNOSZZ"))
        i = rng.randrange(1, len(word) - 2)
        if rng.random() < 0.6:
            return word[:i] + word[i + 1] + word[i] + word[i + 2 :]
        return word[:i] + word[i + 1 :]

    return re.sub(pattern, change, marked)


# ---- similarity ----------------------------------------------------------------------------------


def similar_sentences(text: str, others: Iterable[str], limit: float) -> list[tuple[float, str]]:
    """Sentences of ``text`` at least ``limit`` like a sentence of ``others``: a possible leak of
    a real report, or an author repeating itself. Sentences under six words are too short to say."""
    others = [fold(s) for other in others for s in sentences(other)]
    result = []
    for sentence in sentences(text):
        folded = fold(sentence)
        best = max((SequenceMatcher(None, folded, o, autojunk=False).ratio() for o in others),
                   default=0.0)  # fmt: skip
        if best >= limit:
            result.append((round(best, 2), sentence))
    return result


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.:;])\s+|\n", normalize_text(text))
    return [p.strip() for p in parts if len(p.split()) >= 6]
