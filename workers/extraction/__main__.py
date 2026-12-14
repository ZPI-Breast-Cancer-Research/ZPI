import argparse
import json
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import TextIO

from .config import Settings
from .documents import Document, find_documents
from .errors import ExtractionError
from .evaluation import (
    evaluate,
    format_experiment_diff,
    format_experiments,
    format_report,
    load_gold,
    load_predictions,
    load_transcripts,
    tracking,
)
from .pipeline import Extractor
from .schema import EkstrakcjaBadania, ExtractionResult

GOLD_DIR = Path("data/ground_truth")
PREDICTIONS_DIR = Path("data/eval/runs")


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    try:
        return args.handler(args, _settings(args))
    except (ExtractionError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


def cmd_models(args: argparse.Namespace, settings: Settings) -> int:
    for model in _extractor(settings).llm.list_models():
        print(model)
    return 0


def cmd_ping(args: argparse.Namespace, settings: Settings) -> int:
    response = _extractor(settings).llm.complete(
        [{"role": "user", "content": "Odpowiedz jednym słowem: OK"}], temperature=0.0
    )
    print(f"{settings.llm_base_url} | model: {response.model} | {response.seconds:.1f}s")
    print(response.text.strip())
    return 0


def cmd_ocr(args: argparse.Namespace, settings: Settings) -> int:
    extractor = _extractor(settings)
    if args.out_dir:
        args.out_dir.mkdir(parents=True, exist_ok=True)
    for document in find_documents(args.input):
        if document.is_text:
            continue
        result = extractor.run_ocr(document.files)
        confidence = result.mean_confidence
        rotations = ", ".join(f"{page.rotation}°" for page in result.pages if page.rotation)
        print(
            f"===== {document.source} | {result.engine} {result.engine_version} | "
            f"confidence: {confidence:.2f} | {result.seconds:.1f}s"
            if confidence is not None
            else f"===== {document.source} | {result.engine} {result.engine_version}"
        )
        if rotations:
            print(f"rotated: {rotations}")
        print(result.text)
        if args.out_dir:
            out = args.out_dir / f"{Path(document.source).stem}.txt"
            out.write_text(result.text, encoding="utf-8")
    return 0


def cmd_render(args: argparse.Namespace, settings: Settings) -> int:
    from .datagen import RenderOptions, render_directory

    options = None
    if args.level is not None:
        options = RenderOptions(
            level=args.level,
            rotation=args.rotation,
            marks=args.marks,
            crop=args.crop,
            seed=args.seed,
        )
    manifest = render_directory(args.input, args.out_dir, seed=args.seed, options=options)
    for item in manifest:
        print(
            f"{item['image']}: level {item['level']}, rotation {item['rotation']}°, "
            f"marks {'yes' if item['marks'] else 'no'}, crop {'yes' if item['crop'] else 'no'}",
            file=sys.stderr,
        )
    print(f"{len(manifest)} images in {args.out_dir} (options in render.json)", file=sys.stderr)
    return 0


def cmd_synth_plan(args: argparse.Namespace, settings: Settings) -> int:
    from .datagen.dataset import create

    prompts = create(
        args.directory, count=args.count, seed=args.seed, pilot=args.pilot, dev=args.dev
    )
    print(f"{args.count} scenarios, {len(prompts)} prompts in {args.directory}", file=sys.stderr)
    return 0


def cmd_synth_build(args: argparse.Namespace, settings: Settings) -> int:
    from .datagen.dataset import build

    summary = build(args.directory, real=args.real)
    # Details quote the report, and whoever tunes the rules must not read the test split.
    for what in ("rejected", "to_check"):
        for name, notes in summary[what].items():
            hidden = name in summary["test"]
            details = ["test split, details in build.json"] if hidden else notes
            print(f"{name} {what.replace('_', ' ')}:", *details, sep="\n  ", file=sys.stderr)
    print("facts copied word for word:", summary["copied_facts"], file=sys.stderr)
    print(
        f"{summary['written']} reports written, {len(summary['rejected'])} rejected, "
        f"{summary['unanswered']} without an answer",
        file=sys.stderr,
    )
    return 1 if summary["rejected"] else 0


def cmd_extract(args: argparse.Namespace, settings: Settings) -> int:
    text = args.input.read_text(encoding="utf-8")
    result = _extractor(settings).extract_text(text, source=args.input.name)
    print(result.model_dump_json(indent=2))
    return 0 if result.status == "ok" else 1


def cmd_run(args: argparse.Namespace, settings: Settings) -> int:
    documents = _require_documents(args.input)
    if not documents:
        return 1
    out = args.out.open("w", encoding="utf-8") if args.out else sys.stdout
    try:
        results = _run_documents(documents, _extractor(settings), out)
    finally:
        if args.out:
            out.close()
    return 0 if all(r.status == "ok" for r in results) else 1


def cmd_gold_init(args: argparse.Namespace, settings: Settings) -> int:
    args.out_dir.mkdir(parents=True, exist_ok=True)
    created = kept = failed = 0
    for key, result in load_predictions(args.predictions).items():
        out = args.out_dir / f"{key}.json"
        if result.status != "ok" or result.data is None:
            failed += 1
        elif out.exists():
            kept += 1
        else:
            gold = {"source": result.source, "data": result.data.model_dump(mode="json")}
            out.write_text(json.dumps(gold, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            created += 1
    print(
        f"{created} created, {kept} already existed (kept), {failed} failed predictions skipped "
        f"-> {args.out_dir}. Correct them by hand before running eval.",
        file=sys.stderr,
    )
    return 0


def cmd_eval(args: argparse.Namespace, settings: Settings) -> int:
    gold = _require_gold(args.gold)
    if not gold:
        return 1
    report = evaluate(
        gold,
        load_predictions(args.predictions),
        transcripts=load_transcripts(args.gold),
        include_leaked=args.include_leaked,
    )
    print(format_report(report))
    if args.report:
        args.report.write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return 0


def cmd_experiment(args: argparse.Namespace, settings: Settings) -> int:
    gold = _require_gold(args.gold)
    if not gold:
        return 1
    exp_id = tracking.next_id()

    if args.predictions:
        predictions_path = args.predictions
        results = list(load_predictions(predictions_path).values())
    else:
        documents = _require_documents(args.input)
        if not documents:
            return 1
        PREDICTIONS_DIR.mkdir(parents=True, exist_ok=True)
        predictions_path = PREDICTIONS_DIR / f"{exp_id}_{tracking.slugify(args.name)}.jsonl"
        with predictions_path.open("w", encoding="utf-8") as out:
            results = _run_documents(documents, _extractor(settings), out)

    report = evaluate(
        gold,
        {Path(r.source).stem: r for r in results},
        transcripts=load_transcripts(args.gold),
    )
    previous = tracking.load_records()
    record = tracking.build_record(
        exp_id,
        args.name,
        hypothesis=args.note,
        settings=settings,
        results=results,
        report=report,
        gold_dir=args.gold,
        predictions=predictions_path,
    )
    path = tracking.save_record(record)

    print(format_report(report))
    print()
    if previous:
        print(format_experiment_diff(previous[-1], record))
    print(f"Saved experiment {exp_id} -> {path}", file=sys.stderr)
    return 0


def cmd_experiments(args: argparse.Namespace, settings: Settings) -> int:
    print(format_experiments(tracking.load_records()))
    return 0


def cmd_study_models(args: argparse.Namespace, settings: Settings) -> int:
    from .study import plan, server

    for model in plan.MODELS:
        for file in (model.file, *model.extra):
            server.ensure_file(file, download=True)
    print("Wszystkie modele są gotowe.")
    return 0


def cmd_study_run(args: argparse.Namespace, settings: Settings) -> int:
    from .study import runner

    paths = _study_paths(args)
    if args.stage == "final":
        runner.require_freeze(args.final)
    if args.dry_run:
        runner.estimate(args.stage, args.data_root, paths)
        return 0
    options = runner.Options(
        args.cool_at, args.cool_to, args.abort_at, args.limit, args.ignore_crashes
    )
    try:
        runner.run_stage(args.stage, args.data_root, paths, options)
    except KeyboardInterrupt:
        print("\nPrzerwano. Ta sama komenda dokończy pozostałe opisy.", file=sys.stderr)
        return 130
    return cmd_study_report(args, settings)


def cmd_study_report(args: argparse.Namespace, settings: Settings) -> int:
    from .study import report

    paths = _study_paths(args)
    missing = report.build(args.data_root, paths)
    print(f"Raport: {paths.report / 'raport.md'}; pola bez wyniku (BRAK): {len(missing)}")
    if getattr(args, "check", False) and missing:
        print("\n".join(f"  {m}" for m in missing))
        return 1
    return 0


def cmd_study_pack(args: argparse.Namespace, settings: Settings) -> int:
    from .study import pack

    password = pack.pack(args.data_root, args.target)
    note = args.target.with_suffix(".haslo.txt")
    note.write_text(password + "\n", encoding="utf-8")
    print(f"{args.target}: {args.target.stat().st_size / 1e6:.1f} MB; hasło: {note}")
    return 0


def _study_paths(args: argparse.Namespace):
    from .study.runner import Paths

    if args.out:
        return Paths(args.out / "odpowiedzi", args.out / "przebiegi", args.out / "raport")
    experiments = tracking.EXPERIMENTS_DIR.parent
    return Paths(
        args.data_root / "eval" / "study", experiments / "study_runs", experiments / "report"
    )


def _run_documents(
    documents: list[Document], extractor: Extractor, out: TextIO
) -> list[ExtractionResult]:
    """Extract every document, writing one JSON line per result as soon as it is ready."""
    results = []
    started = time.perf_counter()
    for i, document in enumerate(documents, start=1):
        result = extractor.extract(document)
        results.append(result)
        out.write(result.model_dump_json() + "\n")
        out.flush()
        print(f"[{i}/{len(documents)}] {document.source}: {_summary(result)}", file=sys.stderr)

    failures = sum(r.status != "ok" for r in results)
    print(
        f"Done: {len(results) - failures} ok, {failures} failed, "
        f"{time.perf_counter() - started:.0f}s",
        file=sys.stderr,
    )
    return results


def _summary(result: ExtractionResult) -> str:
    if result.status != "ok":
        return f"ERROR – {result.error}"
    assert result.data is not None
    parts = [
        f"{len(result.data.zmiany)} lesions",
        f"{len(result.data.wezly)} lymph nodes",
        f"LLM {result.llm_seconds}s",
    ]
    if result.ocr_seconds is not None:
        parts.append(f"OCR {result.ocr_seconds}s")
    if result.warnings:
        parts.append(f"{len(result.warnings)} warnings")
    return "ok – " + ", ".join(parts)


def _extractor(settings: Settings) -> Extractor:
    return Extractor.from_settings(settings, log=lambda message: print(message, file=sys.stderr))


def _require_documents(path: Path) -> list[Document]:
    documents = find_documents(path)
    if not documents:
        print(f"No .txt files or images in {path}", file=sys.stderr)
    return documents


def _require_gold(directory: Path) -> dict[str, EkstrakcjaBadania]:
    gold = load_gold(directory)
    if not gold:
        print(f"No gold files (*.json) in {directory}", file=sys.stderr)
    return gold


def _settings(args: argparse.Namespace) -> Settings:
    settings = Settings.from_env()
    # gold-init / eval have no LLM or OCR options.
    overrides = {
        "ocr_engine": getattr(args, "ocr", None),
        "ocr_orientation": getattr(args, "orientation", None),
        "llm_base_url": getattr(args, "base_url", None),
        "llm_model": getattr(args, "model", None),
        "few_shot_examples": getattr(args, "few_shot", None),
    }
    settings = replace(settings, **{k: v for k, v in overrides.items() if v is not None})
    if getattr(args, "no_structured", False):
        settings = replace(settings, llm_structured_output=False)
    return settings


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--ocr", help="OCR engine (env OCR_ENGINE, default: paddle)")
    common.add_argument(
        "--orientation",
        help="page orientation detector: paddle, none (env OCR_ORIENTATION, default: paddle)",
    )
    common.add_argument("--base-url", help="local LLM server URL (env LLM_BASE_URL)")
    common.add_argument("--model", help="model id on the server (env LLM_MODEL)")
    common.add_argument("--few-shot", type=int, help="few-shot examples (env EXTRACTION_FEW_SHOT)")
    common.add_argument(
        "--no-structured",
        action="store_true",
        help="do not ask the server to enforce the JSON Schema",
    )

    parser = argparse.ArgumentParser(
        prog="python -m workers.extraction",
        description="Extract structured data from mammography / USG reports.",
    )
    sub = parser.add_subparsers(required=True)

    p = sub.add_parser("models", parents=[common], help="list models on the LLM server")
    p.set_defaults(handler=cmd_models)

    p = sub.add_parser("ping", parents=[common], help="check the LLM server answers")
    p.set_defaults(handler=cmd_ping)

    p = sub.add_parser("ocr", parents=[common], help="OCR only: print recognised text")
    p.add_argument("input", type=Path, help="image, or directory of images / page folders")
    p.add_argument("--out-dir", type=Path, help="also save each text as <name>.txt here")
    p.set_defaults(handler=cmd_ocr)

    p = sub.add_parser(
        "render", help="images of report texts, like phone photos (synthetic test data)"
    )
    p.add_argument("input", type=Path, help="directory of <name>.txt reports")
    p.add_argument("--out-dir", type=Path, required=True, help="where <name>.jpg go")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument(
        "--level",
        type=int,
        choices=(0, 1, 2),
        help="0 clean scan, 1 decent photo, 2 poor photo; default: a random mix per report",
    )
    p.add_argument(
        "--rotation",
        type=int,
        choices=(0, 90, 180, 270),
        default=0,
        help="with --level: page rotation",
    )
    p.add_argument("--marks", action="store_true", help="with --level: pen marks")
    p.add_argument("--crop", action="store_true", help="with --level: no header in the frame")
    p.set_defaults(handler=cmd_render)

    p = sub.add_parser("synth-plan", help="scenarios and author prompts of a synthetic test set")
    p.add_argument("directory", type=Path, help="new directory, e.g. data/synthetic_v2")
    p.add_argument("--count", type=int, default=100)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--pilot", type=int, default=10, help="dev reports written first")
    p.add_argument("--dev", type=float, default=0.4, help="share for changing rules; rest is test")
    p.set_defaults(handler=cmd_synth_plan)

    p = sub.add_parser("synth-build", help="checked reports and gold from the authors' answers")
    p.add_argument("directory", type=Path, help="with plan.json and answers/*.md")
    p.add_argument(
        "--real", type=Path, default=GOLD_DIR, help="real reports no sentence may resemble"
    )
    p.set_defaults(handler=cmd_synth_build)

    p = sub.add_parser("extract", parents=[common], help="LLM only: extract from a .txt file")
    p.add_argument("input", type=Path)
    p.set_defaults(handler=cmd_extract)

    p = sub.add_parser("run", parents=[common], help="full pipeline over a file or directory")
    p.add_argument("input", type=Path)
    p.add_argument("--out", type=Path, help="JSONL output file (default: stdout)")
    p.set_defaults(handler=cmd_run)

    p = sub.add_parser("gold-init", help="gold file skeletons from predictions, to correct by hand")
    p.add_argument("predictions", type=Path, help="JSONL from run --out")
    p.add_argument("--out-dir", type=Path, required=True)
    p.set_defaults(handler=cmd_gold_init)

    p = sub.add_parser("eval", help="score predictions against gold files")
    p.add_argument("predictions", type=Path, help="JSONL from run --out")
    p.add_argument(
        "--gold",
        type=Path,
        default=GOLD_DIR,
        help=f"gold <name>.json + text/<name>.txt transcripts (default: {GOLD_DIR})",
    )
    p.add_argument("--report", type=Path, help="also save the scores as JSON")
    p.add_argument(
        "--include-leaked",
        action="store_true",
        help="also score documents that are a few-shot example",
    )
    p.set_defaults(handler=cmd_eval)

    p = sub.add_parser(
        "experiment",
        parents=[common],
        help="run + eval + save a record in experiments/runs/ (the history of what was tried)",
    )
    p.add_argument("name", help="short name, e.g. baseline, few-shot-0, bielik-11b")
    p.add_argument("--note", help="hypothesis: what was changed and what should improve")
    p.add_argument(
        "--input",
        type=Path,
        default=GOLD_DIR / "text",
        help="documents to extract: transcripts (LLM alone, default) or data/reports (OCR + LLM)",
    )
    p.add_argument(
        "--predictions", type=Path, help="record an existing run (JSONL) instead of running"
    )
    p.add_argument("--gold", type=Path, default=GOLD_DIR)
    p.set_defaults(handler=cmd_experiment)

    p = sub.add_parser("experiments", help="table of all recorded experiments")
    p.set_defaults(handler=cmd_experiments)

    study = argparse.ArgumentParser(add_help=False)
    study.add_argument("--data-root", type=Path, default=Path("data"))
    study.add_argument("--out", type=Path, help="one folder for answers, runs and the report")

    p = sub.add_parser("study-models", help="download the model files of the study (11 GB)")
    p.set_defaults(handler=cmd_study_models)

    p = sub.add_parser(
        "study-run", parents=[study], help="ask the models for one stage of the study, then report"
    )
    p.add_argument("--stage", choices=("baseline", "final"), default="baseline")
    p.add_argument("--final", action="store_true", help="needed for the test set")
    p.add_argument("--dry-run", action="store_true", help="only show what is left to run")
    p.add_argument("--limit", type=int, help="a trial: only the first reports of each set")
    p.add_argument("--cool-at", type=int, help="°C: wait before the next report")
    p.add_argument("--cool-to", type=int, help="°C: wait until")
    p.add_argument("--abort-at", type=int, help="°C: stop the running answer, cool, repeat")
    p.add_argument("--ignore-crashes", action="store_true", help="go on after repeated crashes")
    p.set_defaults(handler=cmd_study_run)

    p = sub.add_parser("study-report", parents=[study], help="fill the report, without the models")
    p.add_argument("--check", action="store_true", help="list the places without a result")
    p.set_defaults(handler=cmd_study_report)

    p = sub.add_parser("study-pack", help="encrypted ZIP with code and data for another computer")
    p.add_argument("target", type=Path, help="the .zip to write")
    p.add_argument("--data-root", type=Path, default=Path("data"))
    p.set_defaults(handler=cmd_study_pack)
    return parser


if __name__ == "__main__":
    sys.exit(main())
