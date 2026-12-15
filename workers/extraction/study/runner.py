"""Asks the models. Every answer goes to disk at once, so the same command goes on after a crash,
a break or Ctrl+C. Output: ``answers/`` (texts and answers, never to be published) and
``runs/`` (numbers only)."""

import json
import os
import platform
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ..evaluation.tracking import prompt_sha, schema_sha, sha_of
from ..llm.local_http import LocalHttpChatClient
from ..pipeline import Extractor
from ..schema import SCHEMA_VERSION, ExtractionResult
from ..structuring.prompting import PROMPT_VERSION
from . import datasets, freeze, gpu, hardware, records
from .plan import CONTEXT, CURRENT, MODELS, REFERENCE, Model, Run, StudyError, runs
from .server import URL, LmStudio, ensure_file, identifier

TIMEOUT = 600  # s per request; a normal answer takes 5-100 s
MAX_HEAT_RETRIES = 3
MAX_CRASHES = 2


@dataclass
class Paths:
    answers: Path
    runs: Path
    report: Path


@dataclass
class Options:
    cool_at: int | None = None
    cool_to: int | None = None
    abort_at: int | None = None
    limit: int | None = None  # only the first reports of each set: a trial
    ignore_crashes: bool = False


def rescore(data_root: Path, paths: Paths) -> int:
    """New records from the saved answers of the tuning sets, after a change of the scoring."""
    done = 0
    sets: dict[str, datasets.Dataset] = {}
    for run in runs("baseline"):
        if not _answers_path(run, paths).exists():
            continue
        if run.dataset not in sets:
            sets[run.dataset] = datasets.load(run.dataset, data_root)
        if _left(run, sets, paths):
            print(f"{run.name}: niepełny, pomijam")
            continue
        records.save(run, sets[run.dataset], paths, trial=False)
        done += 1
    return done


def require_freeze(final: bool) -> None:
    """The test set is scored once, after prompt and rules are frozen."""
    if not final:
        raise StudyError("Zbiór testowy wymaga dodatkowo opcji --final")
    freeze.frozen()


@cache
def reference_prompt() -> dict[str, Any]:
    """Prompt v8 as it was: its whole system message and its example."""
    found = json.loads((Path(__file__).parent / "prompt_v8.json").read_text(encoding="utf-8"))
    return {"system": found["system"], "examples": [tuple(e) for e in found["examples"]]}


def _prompt_identity(prompt: str) -> dict[str, str]:
    if prompt == CURRENT:
        return {"prompt_version": PROMPT_VERSION, "prompt_sha": prompt_sha()}
    found = reference_prompt()
    sha = sha_of(json.dumps([found["system"], found["examples"]], ensure_ascii=False))
    return {"prompt_version": prompt, "prompt_sha": sha}


def run_stage(stage: str, data_root: Path, paths: Paths, options: Options) -> None:
    todo = runs(stage)
    sets = {name: datasets.load(name, data_root) for name in dict.fromkeys(r.dataset for r in todo)}
    if options.limit:
        for data in sets.values():
            data.gold = dict(list(data.gold.items())[: options.limit])
    paths.answers.mkdir(parents=True, exist_ok=True)
    pending = [m for m in MODELS if any(_left(r, sets, paths) for r in todo if r.model == m)]
    if not pending:
        print("Wszystkie przebiegi tego etapu są już gotowe.")
    else:
        _ask_models(pending, todo, sets, paths, options)
    rules = tuple(freeze.frozen()["rules"]) if stage == "final" else ()
    for run in todo:
        records.save(run, sets[run.dataset], paths, trial=bool(options.limit), rules=rules)


def _ask_models(
    pending: list[Model],
    todo: list[Run],
    sets: dict[str, datasets.Dataset],
    paths: Paths,
    options: Options,
) -> None:
    gpu.require_mains()
    for model in pending:
        for file in (model.file, *model.extra):
            ensure_file(file, download=False)
    reading = gpu.read()
    if reading is None:
        raise StudyError("Nie działa nvidia-smi; potrzebna jest karta NVIDIA ze sterownikiem")
    limits = gpu.Limits.of(reading, options.cool_at, options.cool_to, options.abort_at)
    print(f"Chłodzenie: pauza od {limits.cool_at} °C do {limits.cool_to} °C, "
          f"przerwanie przy {limits.abort_at} °C")  # fmt: skip
    crashes = CrashMark(paths.answers, ignore=options.ignore_crashes)
    server = LmStudio()
    server.start()
    machine = hardware.describe()
    log = paths.answers / f"gpu__{datetime.now():%Y%m%d-%H%M%S}.csv"
    with gpu.KeepAwake(), gpu.Guard(limits, log, _quiet(server.unload)) as guard:
        try:
            for model in pending:
                server.unload()
                time.sleep(3)
                guard.max_used_mb = 0
                mine = [r for r in todo if r.model == model]
                offload = _offload(model, mine, server, paths)
                common = {
                    "hardware": machine,
                    "offload": offload,
                    "engine": server.engine(),
                    "limits": asdict(limits),
                }
                asker = Asker(model, offload, server, guard, crashes)
                before = reading.used_mb if (reading := gpu.read()) else None
                asker.load()
                _require_on_gpu(model, before, offload)
                for run in mine:
                    _make(run, sets[run.dataset], common, asker, paths)
        finally:
            crashes.clear()
            _quiet(server.unload)()


def _require_on_gpu(model: Model, before: int | None, offload: float) -> None:
    """LM Studio without a CUDA runtime silently computes on the processor."""
    reading = gpu.read()
    if reading is None or reading.used_mb is None or before is None:
        return
    if reading.used_mb - before < 0.5 * offload * model.file.size / 2**20:
        raise StudyError(
            f"{model.label} nie trafił do pamięci karty. W LM Studio (Settings, Runtime) wybierz "
            "silnik 'CUDA llama.cpp' i uruchom ponownie."
        )


def _offload(model: Model, mine: list[Run], server: LmStudio, paths: Paths) -> float:
    """An interrupted run keeps its share of layers on the GPU: it changes the timing."""
    reading = gpu.read()
    free = (reading.free_mb or 0) / 1024 if reading else 0.0
    used = {m["offload"] for r in mine if (m := _meta(r, paths))}
    if not used:
        return server.offload(model, free)
    offload = used.pop()
    need = server.needed_gb(model, offload)
    if need > free:
        raise StudyError(
            f"{model.label}: potrzeba {need:.1f} GB pamięci karty, wolne {free:.1f} GB. "
            "Zamknij programy, które jej używają, i uruchom ponownie."
        )
    return offload


class Asker:
    """One loaded model; turns heat and server trouble into a retry, never into a wrong answer."""

    def __init__(
        self,
        model: Model,
        offload: float,
        server: LmStudio,
        guard: gpu.Guard,
        crashes: "CrashMark",
        extractor: Extractor | None = None,
    ):
        self.model, self.offload = model, offload
        self._server, self._guard, self._crashes = server, guard, crashes
        client = LocalHttpChatClient(
            URL, identifier(model), allowed_hosts=("localhost",), timeout=TIMEOUT
        )
        self._extractors = {
            CURRENT: Extractor(client, orientation="none"),
            REFERENCE: Extractor(client, orientation="none", **reference_prompt()),
        }
        if extractor:
            self._extractors = dict.fromkeys(self._extractors, extractor)
        self.prompt = CURRENT

    def load(self) -> None:
        self._crashes.begin(self.model)
        print(f"Ładuję {self.model.label} (na karcie {self.offload:.0%} warstw) ...")
        self._server.load(self.model, self.offload)

    def ask(self, key: str, text: str) -> tuple[ExtractionResult, dict[str, Any]]:
        heat = restarts = 0
        while True:
            self._guard.begin(f"{self.model.key}/{key}")
            try:
                result = self._extractors[self.prompt].extract_text(text, source=key)
            finally:
                self._guard.end()
            about = {"source": key, "throttled": self._guard.throttled, "heat_retries": heat,
                     "restarts": restarts}  # fmt: skip
            if self._guard.aborted.is_set():
                heat += 1
                if heat > MAX_HEAT_RETRIES:
                    raise StudyError(
                        f"Karta przegrzała się {heat} razy na jednym opisie. Popraw chłodzenie "
                        "i uruchom tę samą komendę."
                    )
                self._guard.cool_down(force=True)
                self.load()
                continue
            if not (result.status == "error" and (result.error or "").startswith("LLM:")):
                return result, about
            # The server failed, not the model. Once more on a fresh model.
            if restarts == 0:
                print(f"  ! {key}: serwer nie odpowiedział, ładuję model jeszcze raz")
                restarts += 1
                self._restart()
                continue
            # Twice in a row: if the model answers a short question, this report is the problem
            # (an answer that never ends), and that is the model's own failure.
            self._restart()
            if self._answers():
                return result, about
            raise StudyError(
                "Serwer modeli nie działa mimo ponownego załadowania. Uruchom ponownie LM Studio "
                "i tę samą komendę; gotowe opisy są zapisane."
            )

    def _restart(self) -> None:
        self._guard.cool_down()
        self._server.start()
        self.load()

    def _answers(self) -> bool:
        try:
            llm = self._extractors[self.prompt].llm
            llm.complete([{"role": "user", "content": "Odpowiedz: OK"}])
        except Exception:  # any failure means the same: no answer
            return False
        return True


def _make(
    run: Run, data: datasets.Dataset, common: dict[str, Any], asker: Asker, paths: Paths
) -> None:
    done = answers(run, paths)
    left = [k for k in data.gold if k not in done]
    if not left:
        return
    identity = {
        **_prompt_identity(run.prompt),
        "schema_version": SCHEMA_VERSION,
        "schema_sha": schema_sha(),
        "dataset_sha": data.sha,
        "model_sha": run.model.file.sha256,
        "context": CONTEXT,
        "temperature": 0,
        "gpu": common["hardware"]["gpu"],
    }
    meta = _meta(run, paths)
    if meta is None:
        meta = {
            **common,
            "identity": identity,
            "code": records.code_state(),
            "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        _write_json(_meta_path(run, paths), meta)
    elif meta["identity"] != identity:
        changed = [k for k in identity if meta["identity"].get(k) != identity[k]]
        raise StudyError(
            f"{run.name}: zaczęty w innych warunkach ({', '.join(changed)}). Przenieś stare "
            f"wyniki z {paths.answers} w inne miejsce i zacznij od nowa."
        )
    guard = asker._guard
    asker.prompt = run.prompt
    print(f"\n== {run.model.label} | {run.dataset} | {_label(run)}: {len(left)} opisów ==")
    with (
        _append(_answers_path(run, paths)) as out,
        _append(_about_path(run, paths)) as about_out,
    ):
        for n, key in enumerate(left, start=1):
            guard.cool_down(pause=n > 1 and (n - 1) % gpu.PAUSE_EVERY == 0)
            result, about = asker.ask(key, data.texts[key])
            result.provenance.prompt_version = identity["prompt_version"]
            _line(out, result.model_dump_json())
            _line(about_out, json.dumps(about))
            # no content of the report or of the answer on the screen
            state = "ok" if result.status == "ok" else "NIECZYTELNA ODPOWIEDŹ"
            print(f"  [{n}/{len(left)}] {key}: {state}, {result.llm_seconds or 0:.0f} s")
    used = guard.max_used_mb
    meta["vram_mb"] = max(used, meta.get("vram_mb") or 0)
    meta["finished_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    _write_json(_meta_path(run, paths), meta)


class CrashMark:
    """A file that exists while a model works. Still there at the next start: the computer (or
    the program) died. Twice on one model, and the study stops for a human to look."""

    def __init__(self, directory: Path, *, ignore: bool = False):
        self._running = directory / "running.json"
        self._count = directory / "crashes.json"
        counts = _read_json(self._count) or {}
        if ignore:
            counts = {}
        if last := _read_json(self._running):
            counts[last["model"]] = 0 if ignore else counts.get(last["model"], 0) + 1
            self._running.unlink()
            print(f"Poprzednie uruchomienie zostało nagle przerwane (model: {last['model']}).")
        _write_json(self._count, counts)
        bad = [m for m, n in counts.items() if n >= MAX_CRASHES]
        if bad:
            raise StudyError(
                f"Komputer wyłączył się już {counts[bad[0]]} razy przy modelu {bad[0]}. Ostatnie "
                f"odczyty karty: {_last_readings(directory)}. Sprawdź chłodzenie i sterownik, "
                "potem uruchom z --ignore-crashes."
            )

    def begin(self, model: Model) -> None:
        _write_json(self._running, {"model": model.key, "pid": os.getpid()})

    def clear(self) -> None:
        self._running.unlink(missing_ok=True)


def _last_readings(directory: Path) -> str:
    logs = sorted(directory.glob("gpu__*.csv"))
    if not logs:
        return "brak"
    lines = logs[-1].read_text(encoding="utf-8", errors="replace").splitlines()[1:]
    return f"{lines[-1]} ({logs[-1].name})" if lines else "brak"


def _label(run: Run) -> str:
    text = f"przebieg {run.repeat}"
    return text if run.prompt == CURRENT else f"{text}, prompt {run.prompt}"


def estimate(stage: str, data_root: Path, paths: Paths) -> None:
    """--dry-run: what is left."""
    total = 0
    for run in runs(stage):
        data = datasets.load(run.dataset, data_root)
        left = len(data.gold) - len(answers(run, paths).keys() & data.gold.keys())
        total += left
        print(f"{run.model.label:12} {run.dataset:15} {_label(run)}: {left} opisów")
    print(f"Razem {total} opisów ({platform.node()})")


def answers(run: Run, paths: Paths) -> dict[str, ExtractionResult]:
    done = {}
    for line in _lines(_answers_path(run, paths)):
        try:
            result = ExtractionResult.model_validate_json(line)
        except ValidationError:  # cut off by a crash
            continue
        done[result.source] = result
    return done


def about(run: Run, paths: Paths) -> dict[str, dict[str, Any]]:
    found = {}
    for line in _lines(_about_path(run, paths)):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        found[item["source"]] = item
    return found


def _left(run: Run, sets: dict[str, datasets.Dataset], paths: Paths) -> bool:
    return bool(sets[run.dataset].gold.keys() - answers(run, paths).keys())


def _meta(run: Run, paths: Paths) -> dict[str, Any] | None:
    return _read_json(_meta_path(run, paths))


def _answers_path(run: Run, paths: Paths) -> Path:
    return paths.answers / f"{run.name}.jsonl"


def _about_path(run: Run, paths: Paths) -> Path:
    return paths.answers / f"{run.name}.about.jsonl"


def _meta_path(run: Run, paths: Paths) -> Path:
    return paths.answers / f"{run.name}.meta.json"


def _lines(path: Path) -> list[str]:
    if not path.exists():
        return []
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


def _append(path: Path):
    f = path.open("a+b")
    f.seek(0, os.SEEK_END)
    if f.tell():
        f.seek(-1, os.SEEK_END)
        if f.read(1) != b"\n":
            f.write(b"\n")  # a new line must not stick to a cut off one
    return f


def _line(f, text: str) -> None:
    f.write(text.encode("utf-8") + b"\n")
    f.flush()
    os.fsync(f.fileno())


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_json(path: Path, data: Any) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    part.replace(path)


def _quiet(action: Callable[[], None]) -> Callable[[], None]:
    """Unloading is also called when the server is already dead."""

    def call() -> None:
        try:
            action()
        except StudyError as exc:
            print(f"  ({exc})")

    return call
