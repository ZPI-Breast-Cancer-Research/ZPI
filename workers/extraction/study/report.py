"""``study-report``: CSV files, charts and the report filled from its template. The template is
the only place for hand-written text; ``raport.md`` is made anew every time."""

import csv
import re
import shutil
from pathlib import Path

from . import records as run_records
from . import results as study
from .plan import StudyError
from .runner import Paths

TEMPLATE = Path(__file__).resolve().parents[3] / "docs" / "extraction_report" / "raport.szablon.md"
MARK = re.compile(r"\{\{\s*(.+?)\s*\}\}")
MISSING = "**BRAK**"
NOTE = (
    "<!-- Ten plik tworzy program (study-report) od nowa przy każdym uruchomieniu. "
    "Tekst poprawiaj w raport.szablon.md. -->\n\n"
)


def build(data_root: Path, paths: Paths, *, template: Path = TEMPLATE) -> list[str]:
    """Write everything to ``paths.report``; returns the places left without a result."""
    records = run_records.load(paths.runs)
    study.require_one_prompt(records)
    out = paths.report
    out.mkdir(parents=True, exist_ok=True)
    found = study.compute(records, data_root, out)
    _write_values(out, found.values)
    for name, table in found.tables.items():
        _write_csv(out / f"{name}.csv", table.header, table.rows)
    if (template.parent / "figures").is_dir():
        shutil.copytree(template.parent / "figures", out / "figures", dirs_exist_ok=True)
    text, missing = fill(template.read_text(encoding="utf-8"), found)
    warnings = "".join(f"> **Uwaga:** {w}\n\n" for w in found.warnings)
    (out / "raport.md").write_text(NOTE + warnings + text, encoding="utf-8", newline="\n")
    return missing


def fill(template: str, found: study.Results) -> tuple[str, list[str]]:
    """Put results in the marked places and touch nothing else."""
    missing: list[str] = []

    def replace(match: re.Match[str]) -> str:
        text = _result(match[1], found)
        if text is None:
            missing.append(match[1])
        return MISSING if text is None else text

    return MARK.sub(replace, template), missing


def _result(mark: str, found: study.Results) -> str | None:
    kind, _, rest = mark.partition(" ")
    name, _, description = (part.strip() for part in rest.partition(":"))
    if kind == "TABELA":
        table = found.tables.get(name)
        return markdown(table) if table else None
    if kind == "WYKRES":
        return f"![{description or name}]({name}.png)" if name in found.charts else None
    if kind == "zdanie:":
        return found.sentences.get(name)
    if rest:
        raise StudyError(f"Nieznane pole szablonu: {mark}")
    value = found.values.get(mark)
    return value.text if value else None


def markdown(table: study.Table) -> str:
    lines = [table.header, ["---"] * len(table.header), *table.rows]
    return "\n".join("| " + " | ".join(row) + " |" for row in lines)


def _write_values(out: Path, values: dict[str, study.Value]) -> None:
    def cell(number: float | int | None) -> str:
        return "" if number is None else f"{number:.6g}".replace(".", ",")

    commit = values["konf.commit"].text if "konf.commit" in values else ""
    rows = []
    for key, v in sorted(values.items()):
        numbers = [cell(x) for x in (v.value, v.low, v.high, v.n)]
        rows.append([key, *numbers, v.unit, v.text, v.runs, commit])
    header = "klucz wartosc ci_dol ci_gora n jednostka tekst przebiegi commit".split()
    _write_csv(out / "wyniki.csv", header, rows)
    tex = [
        f"\\expandafter\\def\\csname wynik:{key}\\endcsname{{{_tex(v.text)}}}"
        for key, v in sorted(values.items())
    ]
    (out / "wyniki.tex").write_text("\n".join(tex) + "\n", encoding="utf-8", newline="\n")


def _tex(text: str) -> str:
    text = re.sub(r"([%_&#$])", r"\\\1", text.replace("`", ""))
    return text.replace("−", "$-$").replace("±", "$\\pm$")


def _write_csv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    """For the Polish Excel: semicolons, decimal commas, UTF-8 with a mark."""
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f, delimiter=";").writerows([header, *rows])
