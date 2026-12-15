"""Every number, table and sentence of the report, under the keys of ``raport.szablon.md``."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import combinations
from pathlib import Path
from typing import Any

from ..evaluation.tracking import schema_sha
from ..schema import SCHEMA_VERSION
from . import charts, datasets, quality, stats
from .plan import CURRENT, MODELS, REFERENCE, TUNING, StudyError

LABEL = {m.key: m.label for m in MODELS}
PAIRS = list(combinations(LABEL, 2))
Q1_LEVEL = 1 - 0.05 / len(PAIRS)  # Bonferroni: three pairs
SCORES = ("field_accuracy", "paired_accuracy", "zmiany_f1", "wezly_f1", "birads", "obce_slowa")
SET_LABELS = {
    "real_dev": "szpitalne, strojenie",
    "synthetic_dev": "syntetyczne dev",
    "synthetic_v1": "syntetyczne v1",
    "real_test": "szpitalne, test",
    "synthetic_test": "syntetyczne test",
}
GROUPS = {
    "syn": ("synthetic_test",),
    "real": ("real_test",),
    "all": ("synthetic_test", "real_test"),
}
BASELINE = {
    "dev": ("real_dev", "synthetic_dev", "synthetic_v1"),
    "real_dev": ("real_dev",),
    "synthetic_dev": ("synthetic_dev",),
    "synthetic_v1": ("synthetic_v1",),
}
WHOLE = {"zmiany": "cała zmiana", "obserwacje": "cała obserwacja", "wezly": "cały węzeł"}
# what a rule does and the reports of synthetic_dev that asked for it; for the report
RULE_TEXT = {
    "badania": ("rodzaj badania z nagłówków i z miejsca cytatu w opisie", "s003, s012"),
    "puste_wartosci": ("słowa typu „brak” w polu tekstowym to brak wartości", "s007, s105"),
    "cechy_nieopisane": (
        "cecha, o której opis nie wspomina, jest pusta, a nie zaprzeczona",
        "s001, s005, s016",
    ),
    "zmiany_pozorne": (
        "zdanie o węzłach albo zaprzeczenie nie jest zmianą; powtórzenia są usuwane",
        "s001, s026, s104, s105",
    ),
    "polaczenie": ("pewne połączenie tylko wtedy, gdy opis je podaje", "s008, s902"),
    "ognisko_w_piersi": ("pierś ze zmianą ma zaznaczone zmiany ogniskowe", "s005, s015, s907"),
    "cechy_z_cytatu": (
        "kształt, brzeg, echogeniczność i odległości muszą wynikać z cytatu",
        "s016, s101, s105",
    ),
    "jednostki": ("jednostka jest tą, która stoi przy liczbie", "s004"),
    "lokalizacja_bez_godziny": ("godzina i odległość nie są lokalizacją", "s004, s012, s905"),
    "wezly_z_cytatu": ("węzeł wymaga zdania o dołach pachowych", "s003, s007, s017"),
    "strona_wezla": ("strona węzła ze zdania; obie strony razem to jeden wpis", "s004, s012"),
    "prawidlowe_wezly": ("dopisuje pominięte prawidłowe węzły", "s001, s005, s026"),
    "opis_wezla": ("jedna nazwa okolicy; prawidłowy węzeł bez uwag i liczby", "s001, s008"),
    "birads_wniosku": ("najwyższa kategoria BI-RADS zapisana w opisie", "s004, s007, s107"),
    "tekst_wniosku": ("tekst wniosku kończy się przed kategorią", "s003, s012, s020"),
}
AUTHORS = {"A": "GPT", "B": "Gemini", "C": "Claude"}


@dataclass
class Value:
    text: str
    value: float | None = None
    low: float | None = None
    high: float | None = None
    n: int | None = None
    unit: str = ""
    runs: str = ""


@dataclass
class Table:
    header: list[str]
    rows: list[list[str]]


@dataclass
class Results:
    values: dict[str, Value] = field(default_factory=dict)
    tables: dict[str, Table] = field(default_factory=dict)
    charts: set[str] = field(default_factory=set)
    sentences: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def number(value: float, digits: int = 3) -> str:
    return charts.comma(value, digits)


def with_interval(e: stats.Estimate, digits: int = 3, runs: str = "") -> Value:
    text = f"{number(e.value, digits)} [{number(e.low, digits)}; {number(e.high, digits)}]"
    return Value(text, e.value, e.low, e.high, e.n, runs=runs)


def compute(records: list[dict[str, Any]], data_root: Path, out: Path) -> Results:
    results = Results()
    _sets(results, data_root, out)
    asked = [r for r in records if not r["rules"]]
    raw = [r for r in asked if _prompt(r) == CURRENT]
    corrected = [r for r in records if r["rules"]]
    if asked:
        _conditions(results, asked)
        # The baseline is the reference prompt; a tuning run alone stands in its place.
        before = [r for r in asked if _prompt(r) == REFERENCE and r["dataset"] in TUNING] or raw
        _noise(results, before)
        _comparison(results, before, "B", BASELINE, out)
        _baseline_tables(results, before, out)
        # The frozen configuration is the prompt with its rules.
        frozen = corrected or raw
        chosen = _comparison(results, frozen, "Q1", GROUPS, out)
        _prompt_and_rules(results, asked, corrected, chosen)
        if chosen:
            _chosen(results, frozen, chosen, data_root, out)
    return results


def _prompt(record: dict[str, Any]) -> str:
    # records from before 2026-12-15 have no such key
    old = REFERENCE if record["identity"]["prompt_version"] == REFERENCE else CURRENT
    return record.get("prompt", old)


def require_one_prompt(records: list[dict[str, Any]]) -> None:
    found = {(_prompt(r), r["identity"]["prompt_sha"]) for r in records}
    if len(found) > len({prompt for prompt, _ in found}):
        raise StudyError("Przebiegi mają różne prompty; przenieś stare wyniki w inne miejsce")


class _Runs:
    """The first repeat of every model and set."""

    def __init__(self, records: list[dict[str, Any]]):
        self.by = {(r["model"], r["dataset"]): r for r in records if r["repeat"] == 1}

    def documents(self, model: str, names: Iterable[str]) -> stats.Documents | None:
        """None unless every set is there: a part would be compared with a whole."""
        found = [self.by.get((model, n)) for n in names]
        if not found or any(r is None for r in found):
            return None
        return {f"{r['dataset']}/{k}": d for r in found if r for k, d in r["documents"].items()}


def _names(models: Iterable[str], sets: Iterable[str]) -> str:
    return " ".join(f"{m}__{s}__r1" for m in models for s in sets)


# ---- the report sets -----------------------------------------------------------------------------


def _sets(results: Results, data_root: Path, out: Path) -> None:
    sets = {n: datasets.load(n, data_root) for n in SET_LABELS}
    dev, test = sets["real_dev"], sets["real_test"]
    real = datasets.Dataset("real", dev.gold | test.gold, dev.texts | test.texts, "")
    groups = {
        "real": real,
        "v1": sets["synthetic_v1"],
        "dev": sets["synthetic_dev"],
        "test": sets["synthetic_test"],
    }
    for key, data in groups.items():
        found = quality.describe(data, None if key == "real" else real)
        length = f"{found.pop('words'):.0f} ± {found.pop('words_sd'):.0f}"
        results.values[f"J.{key}.dl"] = Value(length, n=len(data.gold), unit="słowa")
        for name, value in found.items():
            text = f"{value:.0%}" if name == "pokrycie" else number(value, 2)
            results.values[f"J.{key}.{name}"] = Value(text, value, n=len(data.gold))
    tuning = [sets[n] for n in BASELINE["dev"]]
    for key, name in (("real", "real_test"), ("test", "synthetic_test")):
        leak = quality.closest(sets[name], tuning)
        results.values[f"J.{key}.przeciek"] = Value(number(leak, 2), leak, n=len(sets[name].gold))

    labels = {"real": "szpitalne", "v1": "v1", "dev": "dev", "test": "test"}
    pairs = [
        (labels[k], quality.similarities([quality.words(t) for t in d.texts.values()]))
        for k, d in groups.items()
    ]
    charts.spread(pairs, out, "W0")
    results.charts.add("W0")
    results.tables["T0"] = _contents(sets)
    results.tables["T0b"] = _traits(sets)


def _contents(sets: dict[str, datasets.Dataset]) -> Table:
    rows = []
    for name, data in sets.items():
        gold = list(data.gold.values())
        birads = Counter(str(g.wniosek.birads or "brak") for g in gold)
        exams = Counter(" + ".join(sorted(str(m) for m in g.modalnosci)) for g in gold)
        rows.append(
            [
                SET_LABELS[name],
                str(len(gold)),
                ", ".join(f"{c}: {n}" for c, n in sorted(birads.items())),
                ", ".join(f"{e}: {n}" for e, n in sorted(exams.items())),
                str(sum(len(g.zmiany) for g in gold)),
                str(sum(len(g.wezly) for g in gold)),
            ]
        )
    return Table(["Zbiór", "Opisy", "BI-RADS wniosku", "Badania", "Zmiany", "Węzły"], rows)


def _traits(sets: dict[str, datasets.Dataset]) -> Table:
    rows = []
    for name in ("synthetic_dev", "synthetic_test"):
        for trait, label in (("author", "autor"), ("style", "styl"), ("category", "BI-RADS")):
            counts = Counter(AUTHORS.get(a[trait], a[trait]) for a in sets[name].about.values())
            found = ", ".join(f"{k}: {v}" for k, v in sorted(counts.items()))
            rows.append([SET_LABELS[name], label, found])
    return Table(["Zbiór", "Cecha", "Liczba opisów"], rows)


# ---- conditions ----------------------------------------------------------------------------------


def _conditions(results: Results, records: list[dict[str, Any]]) -> None:
    def put(key: str, found: Iterable[Any]) -> None:
        kept = list(dict.fromkeys(str(v) for v in found if v not in (None, "")))
        if kept:
            results.values[key] = Value(" / ".join(kept))

    machines = [r["hardware"] for r in records]
    cards = []
    for m in machines:
        limit = f", limit mocy {m['gpu_power_limit_w']} W" if m["gpu_power_limit_w"] else ""
        cards.append(f"{m['gpu']}, {m['gpu_memory_gb']} GB{limit}")
    processors = [
        f"{m['cpu']}, rdzenie: {m['cpu_cores']}, wątki: {m['cpu_threads']}" for m in machines
    ]
    put("sprzet.komputer", (m["computer"] for m in machines))
    put("sprzet.procesor", processors)
    put("sprzet.ram", (f"{m['ram_gb']} GB" for m in machines))
    put("sprzet.karta", cards)
    put("sprzet.sterownik", (m["gpu_driver"] for m in machines))
    put("sprzet.system", (m["system"] for m in machines))
    put("sprzet.python", (m["python"] for m in machines))
    put("konf.serwer.wersja", (m["lm_studio"] for m in machines))
    put("konf.serwer.silnik", (r["engine"] for r in records))
    if len({m["gpu"] for m in machines}) > 1:
        results.warnings.append(
            "Przebiegi pochodzą z różnych kart graficznych; modeli i czasów nie wolno porównywać."
        )
    if any(r["trial"] for r in records):
        results.warnings.append("To jest próba na części opisów, a nie wynik badania.")

    identities = [r["identity"] for r in records]
    put("konf.prompt", (f"{i['prompt_version']} ({i['prompt_sha']})" for i in identities))
    put("konf.schemat", [f"{SCHEMA_VERSION} ({schema_sha()})"])
    commits = []
    for r in records:
        dirty = " z niezapisanymi zmianami" if r["code"]["git_dirty"] else ""
        commits.append(f"{r['code']['git_commit']}{dirty}")
    put("konf.commit", commits)

    partly = []
    for model in MODELS:
        mine = [r for r in records if r["model"] == model.key]
        if not mine:
            continue
        put(f"konf.{model.key}.sha", [model.file.sha256[:16]])
        put(f"sprzet.{model.key}.gpu", (f"{r['offload']:.0%}" for r in mine))
        if memory := max(r.get("vram_mb") or 0 for r in mine):
            put(f"sprzet.{model.key}.vram", [f"{number(memory / 1024, 1)} GB"])
        if any(r["offload"] < 1 for r in mine):
            partly.append(model.label)
    if partly:
        text = (
            f"Na karcie nie mieściły się wszystkie warstwy modelu {', '.join(partly)}; resztę "
            "liczył procesor, więc czas tego modelu jest zawyżony."
        )
    else:
        text = (
            "Wszystkie modele mieściły się w całości w pamięci karty. Na słabszej karcie czas na "
            "opis będzie dłuższy."
        )
    results.sentences["sprzet"] = text
    documents = [d for r in records for d in r["documents"].values()]
    slow = sum(bool(d["throttled"]) for d in documents)
    again = sum(d["heat_retries"] or 0 for d in documents)
    results.values["sprzet.spowolnione"] = Value(str(slow), slow, n=len(documents))
    results.values["sprzet.powtorki"] = Value(str(again), again, n=len(documents))


# ---- Q0: noise -----------------------------------------------------------------------------------


def _noise(results: Results, records: list[dict[str, Any]]) -> None:
    by = {(r["model"], r["dataset"], r["repeat"]): r["documents"] for r in records}
    rows = []
    for model in LABEL:
        runs = []
        for repeat in (1, 2, 3):
            parts = [by.get((model, name, repeat)) for name in ("real_dev", "synthetic_dev")]
            if all(parts):
                runs.append({k: d for part in parts if part for k, d in part.items()})
        if len(runs) < 3:
            continue
        scores = [stats.estimate(d, "field_accuracy").value for d in runs]
        spread = max(scores) - min(scores)
        same = [len({d[k]["answer_sha"] for d in runs}) == 1 for k in runs[0]]
        results.values[f"Q0.{model}.rozstep"] = Value(
            number(spread), spread, n=len(same), runs=f"{model}__*__r1-3"
        )
        rows.append(
            [LABEL[model], *map(number, scores), number(spread), f"{sum(same)}/{len(same)}"]
        )
    if rows:
        header = ["Model", "Przebieg 1", "Przebieg 2", "Przebieg 3", "Rozstęp"]
        results.tables["T1"] = Table([*header, "Opisy z identyczną odpowiedzią"], rows)


# ---- comparison of models ------------------------------------------------------------------------


def _comparison(
    results: Results,
    records: list[dict[str, Any]],
    prefix: str,
    groups: dict[str, tuple[str, ...]],
    out: Path,
) -> str | None:
    """Scores of each model and differences of each pair. Returns the chosen model (only Q1,
    and only when all three have answered the test set)."""
    runs = _Runs(records)
    chart = []
    for group, names in groups.items():
        found = {m: d for m in LABEL if (d := runs.documents(m, names))}
        for model, documents in found.items():
            _scores(results, f"{prefix}.{group}.{model}", documents, _names([model], names))
        if found:
            regex = stats.estimate(next(iter(found.values())), "birads_regex")
            results.values[f"{prefix}.{group}.regex.birads"] = with_interval(regex)
        for a, b in PAIRS:
            if a in found and b in found:
                e = stats.difference(found[a], found[b], "field_accuracy", Q1_LEVEL)
                source = _names([a, b], names)
                results.values[f"{prefix}.{group}.{a}_{b}"] = with_interval(e, runs=source)
                if group in ("syn", "dev"):
                    chart.append((f"{LABEL[a]} − {LABEL[b]}", e.value, e.low, e.high))
    if len(chart) == len(PAIRS):
        name = "W1" if prefix == "Q1" else "WB1"
        charts.differences(chart, out, name)
        results.charts.add(name)
    if prefix != "Q1":
        return None
    main = {m: d for m in LABEL if (d := runs.documents(m, groups["syn"]))}
    if len(main) < len(LABEL):
        return None
    chosen, results.sentences["Q1"] = choose(main)
    return chosen


def _scores(results: Results, key: str, documents: stats.Documents, source: str) -> None:
    for score in SCORES:
        results.values[f"{key}.{score}"] = with_interval(
            stats.estimate(documents, score), runs=source
        )
    e = stats.estimate(documents, "czas")
    results.values[f"{key}.czas"] = Value(
        number(e.value, 1), e.value, e.low, e.high, e.n, "s", source
    )
    unread = sum(not d["ok"] for d in documents.values())
    sides = sum(d["side_errors"] for d in documents.values())
    for name, count in (("bledy", unread), ("strona_bledy", sides)):
        results.values[f"{key}.{name}"] = Value(str(count), count, n=e.n, runs=source)


def choose(documents: dict[str, stats.Documents]) -> tuple[str, str]:
    """The model by the criteria fixed before the test, and the sentence for the report:
    accuracy; without a clear difference, fewer wrong sides and BI-RADS; then time."""
    outcome = {}
    for a, b in combinations(documents, 2):
        clear = stats.difference(documents[a], documents[b], "field_accuracy", Q1_LEVEL).clear
        outcome[a, b], outcome[b, a] = clear, -clear
    others = {m: [o for o in documents if o != m] for m in documents}
    winner = next((m for m in documents if all(outcome[m, o] == 1 for o in others[m])), None)
    loser = next((m for m in documents if all(outcome[m, o] == -1 for o in others[m])), None)
    if winner:
        text = f"Najdokładniejszy był {LABEL[winner]}."
    elif loser and outcome[others[loser][0], others[loser][1]] == 0:
        a, b = (LABEL[m] for m in others[loser])
        text = (
            f"{LABEL[loser]} był mniej dokładny od pozostałych; między {a} a {b} nie wykazaliśmy "
            "różnicy."
        )
    else:
        text = (
            "Nie wykazaliśmy, że jeden z modeli jest najdokładniejszy; nie oznacza to, że są "
            "równie dobre."
        )

    def rank(model: str) -> tuple[int, float]:
        found = documents[model].values()
        serious = sum(d["side_errors"] + d["birads"][1] - d["birads"][0] for d in found)
        return serious, stats.estimate(documents[model], "czas").value

    best = max(documents, key=lambda m: stats.estimate(documents[m], "field_accuracy").value)
    candidates = [m for m in documents if m == best or outcome[best, m] == 0]
    chosen = min(candidates, key=rank)
    return chosen, f"{text} Zgodnie z przyjętymi kryteriami wybraliśmy {LABEL[chosen]}."


def _baseline_tables(results: Results, records: list[dict[str, Any]], out: Path) -> None:
    scores = {
        "field_accuracy": "Dokładność pól",
        "paired_accuracy": "Dokładność pól w parach",
        "zmiany_f1": "F1 zmian",
        "wezly_f1": "F1 węzłów",
        "birads": "BI-RADS wniosku",
        "strona_bledy": "Błędna strona",
        "obce_slowa": "Słowa spoza tekstu",
        "czas": "Czas na opis [s]",
        "bledy": "Nieczytelne odpowiedzi",
    }
    rows = []
    for group in BASELINE:
        for score, label in scores.items():
            cells = [results.values.get(f"B.{group}.{m}.{score}") for m in LABEL]
            if any(cells):
                texts = (c.text if c else "BRAK" for c in cells)
                rows.append([SET_LABELS.get(group, "**razem**"), label, *texts])
    if rows:
        results.tables["TB"] = Table(["Zbiór", "Miara", *LABEL.values()], rows)
    runs = _Runs(records)
    if found := {m: d for m in LABEL if (d := runs.documents(m, BASELINE["dev"]))}:
        _error_tables(results, found, out, "TB8", "WB5")


def _error_tables(
    results: Results, found: dict[str, stats.Documents], out: Path, table: str, chart: str
) -> None:
    bars, rows = [], []
    for model, documents in found.items():
        bars.append((LABEL[model], *_errors(documents).values()))
        for name, (correct, bad, left_out, added) in _fields(documents)[:8]:
            total = correct + bad + left_out + added
            counts = [str(n) for n in (left_out, added, bad, total)]
            rows.append([LABEL[model], _field_name(name), *counts])
    header = ["Model", "Pole", "Pominięte", "Nadmiarowe", "Złe wartości", "Wszystkie porównania"]
    results.tables[table] = Table(header, rows)
    charts.errors(bars, out, chart)
    results.charts.add(chart)


def _field_name(name: str) -> str:
    return name if name in WHOLE.values() else f"`{name}`"


def _errors(documents: stats.Documents) -> dict[str, int]:
    """missed, spurious, wrong"""
    found = [stats.errors(d) for d in documents.values()]
    return {kind: sum(f[kind] for f in found) for kind in ("missed", "spurious", "wrong")}


def _fields(documents: stats.Documents) -> list[tuple[str, list[int]]]:
    """[correct, wrong, missed, spurious] of each field with errors, most errors first."""
    total: dict[str, list[int]] = {}
    for d in documents.values():
        whole = {
            name: [matched, 0, gold - matched, predicted - matched]
            for entity, name in WHOLE.items()
            for gold, predicted, matched in (d[entity],)
        }
        for name, counts in (d["fields"] | whole).items():
            old = total.get(name, [0, 0, 0, 0])
            total[name] = [a + b for a, b in zip(old, counts, strict=True)]
    wrong = [item for item in total.items() if sum(item[1][1:])]
    return sorted(wrong, key=lambda item: (-sum(item[1][1:]), item[0]))


# ---- Q2: prompt and rules ------------------------------------------------------------------------


def _prompt_and_rules(
    results: Results,
    asked: list[dict[str, Any]],
    corrected: list[dict[str, Any]],
    chosen: str | None,
) -> None:
    values, names = results.values, GROUPS["syn"]
    current = _Runs([r for r in asked if _prompt(r) == CURRENT])
    reference = _Runs([r for r in asked if _prompt(r) == REFERENCE])
    ruled = _Runs(corrected)
    effects, rows = {}, {}
    for m in LABEL:
        before, after = current.documents(m, names), ruled.documents(m, names)
        for key, documents, source in (
            ("v8", reference.documents(m, names), f"{_names([m], names)}__{REFERENCE}"),
            ("prompt", before, _names([m], names)),
            ("final", after, f"{_names([m], names)}__reguly"),
        ):
            if documents:
                values[f"Q2.syn.{m}.{key}"] = with_interval(
                    stats.estimate(documents, "field_accuracy"), runs=source
                )
        if not (before and after):
            continue
        effects[m] = stats.difference(after, before, "field_accuracy")
        values[f"Q2.syn.{m}.reguly.diff"] = with_interval(effects[m])
        if m == chosen:
            values["Q2.syn.wybrany.reguly.diff"] = with_interval(effects[m])
        record = ruled.by[m, names[0]]
        results.tables["TR"] = Table(
            ["Reguła", "Co poprawia", "Opisy, które ją uzasadniły"],
            [[f"`{r}`", *RULE_TEXT[r]] for r in record["rules"]],
        )
        for rule, left in record["without"].items():
            # the records of a rule left out hold only the counts of field_accuracy
            full = {k: {**d, **left[k]} for k, d in record["documents"].items()}
            effect = stats.difference(record["documents"], full, "field_accuracy")
            rows.setdefault(rule, {})[m] = with_interval(effect).text
    if rows:
        results.tables["T3"] = Table(
            ["Reguła (spadek po jej usunięciu)", *LABEL.values()],
            [[f"`{rule}`", *(cells.get(m, "BRAK") for m in LABEL)] for rule, cells in rows.items()],
        )
    if len(effects) == len(LABEL):
        better = [LABEL[m] for m, e in effects.items() if e.clear == 1]
        worse = [LABEL[m] for m, e in effects.items() if e.clear == -1]
        if len(better) == len(LABEL):
            text = "Reguły zwiększyły dokładność wszystkich trzech modeli."
        elif better or worse:
            parts = [f"zwiększyły dokładność: {', '.join(better)}"] if better else []
            parts += [f"zmniejszyły dokładność: {', '.join(worse)}"] if worse else []
            text = f"Reguły {'; '.join(parts)}. Dla pozostałych modeli nie wykazaliśmy zmiany."
            if len(better) + len(worse) == len(LABEL):
                text = f"Reguły {'; '.join(parts)}."
        else:
            text = "Nie wykazaliśmy, że reguły zmieniły dokładność."
        results.sentences["Q2"] = text


# ---- the chosen model on the test set ------------------------------------------------------------


def _chosen(
    results: Results, records: list[dict[str, Any]], model: str, data_root: Path, out: Path
) -> None:
    runs, values = _Runs(records), results.values
    for group in ("syn", "real"):
        if found := values.get(f"Q1.{group}.{model}.field_accuracy"):
            values[f"Q3.{group}.wybrany"] = found
    _by_trait(results, runs.by[model, "synthetic_test"]["documents"], data_root)

    everything = runs.documents(model, GROUPS["all"])
    if everything is None:
        return
    n = len(everything)
    if rho := stats.correlation(everything):
        values["Q5.all.wybrany.rho"] = with_interval(rho, 2)
        results.sentences["Q5"] = (
            "Niepewność pomaga wskazać opisy z większą liczbą błędów."
            if rho.clear == 1
            else "Nie wykazaliśmy, że niepewność wskazuje opisy z błędami."
        )
    top = min(20, n)
    share = stats.errors_found(everything, top)
    values["Q5.all.wybrany.top20"] = Value(f"{share:.0%}", share, n=n)
    values["Q5.all.losowo20"] = Value(f"{top / n:.0%}", top / n, n=n)
    left = [1 - stats.errors_found(everything, k) for k in range(n + 1)]
    charts.errors_left(left, out, "W4")
    results.charts.add("W4")
    results.tables["T6"] = Table(
        ["Sprawdzone opisy", "Znalezione błędy", "Przy losowej kolejności"],
        [[str(k), f"{1 - left[k]:.0%}", f"{k / n:.0%}"] for k in range(10, n + 1, 10)],
    )

    errors = _errors(everything)
    total = sum(errors.values())
    for key, kind in (("brak", "missed"), ("nadmiar", "spurious"), ("zle", "wrong")):
        count = errors[kind]
        values[f"bledy.wybrany.{key}"] = Value(str(count), count, n=n)
    values["bledy.wybrany.razem"] = Value(str(total), total, n=n)
    if worst := _fields(everything):
        values["bledy.wybrany.pole1"] = Value(_field_name(worst[0][0]))
    test = {m: d for m in LABEL if (d := runs.documents(m, GROUPS["all"]))}
    _error_tables(results, test, out, "T8", "W5")


def _by_trait(results: Results, documents: stats.Documents, data_root: Path) -> None:
    about = datasets.load("synthetic_test", data_root).about
    rows = []
    for trait, label in (("author", "autor"), ("style", "styl")):
        for value in sorted({about[k][trait] for k in documents}):
            part = {k: d for k, d in documents.items() if about[k][trait] == value}
            found = with_interval(stats.estimate(part, "field_accuracy"))
            name = AUTHORS.get(value, value)
            rows.append([label, name, str(found.n), found.text])
            if trait == "author":
                results.values[f"Q3.{name.lower()}.wybrany"] = found
    results.tables["T4"] = Table(["Podział", "Grupa", "Opisy", "Dokładność pól"], rows)
