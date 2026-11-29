# Extraction experiments

The journal of what was tried in `workers/extraction`, why, and what it did to the scores. The
numbers live in `runs/<id>_<name>.json` (written by `python -m workers.extraction experiment`);
this file holds the reasoning. Plots: `notebook/02_extraction_experiments.ipynb`.

## How to run an experiment

1. Make **one** change (model, prompt, few-shot, schema, OCR setting …). Bump `PROMPT_VERSION` /
   `SCHEMA_VERSION` if you touched the prompt / schema (the record also stores their hashes, so a
   forgotten bump is still visible).
2. Run it against the ground truth (`data/ground_truth/`, git-ignored):
   ```powershell
   # LLM alone, on hand-typed text (fast, isolates the LLM)
   python -m workers.extraction experiment <name> --note "<hypothesis>"
   # OCR + LLM, on the scans
   python -m workers.extraction experiment <name>-ocr --input data/reports --note "<hypothesis>"
   # list all experiments
   python -m workers.extraction experiments
   ```
   The command prints the scores and the difference to the previous experiment.
3. Add an entry below: **hypothesis → change → result → decision** (kept / reverted).
4. Commit the record together with the code change, so the record's `git_commit` points at it.

Reading the scores: the gold set has 12 reports, so one document moves a field's accuracy by ~8 pp.
Differences of a few points are noise until confidence intervals are added (queued below).
Records with a different `gold_sha` were scored against another version of the ground truth and
are not directly comparable.

## Gold conventions

What the ground truth (and the model) writes where a report can be read in more than one way.
The scores measure what the review form uses (`frontend/src/review/rows.ts`).

| Case | Convention | Why |
|---|---|---|
| Yes/no fields (`piersi.*` flags, `skora.naciek`, `naciek_skory`, `wezel.patologiczne`) | `true` – the report states it; `false` – it denies it („bez”, „nie stwierdza się”); `null` – it does not mention it. Prompt rule 5 | The form shows `null` as empty: „the report is silent” stays visible to the doctor instead of a `false` the report never said. Checked: the gold has `false` only where the text mentions the feature |
| „Doły pachowe bez cech patologii” | A node with `patologiczne: false`, side `obustronnie` when no side is given. Prompt rules 6, 9 | The form shows every node with its place and „pathological”; a normal node tells „assessed, normal” apart from „not assessed” |
| `obserwacja.typ` | Copied from the text; **scored by kind** (`lesion_type`: mass, cyst, calcifications, distortion, other) | The form keeps only the kind, decides from it which fields to show, and writes a normalised name when the doctor corrects it |
| `polaczenie_obserwacji.pewne` | `true` only when the report links the observations explicitly. Prompt rule 8 | Not shown in the form: listed per field, left out of the pooled scores (`DIAGNOSTIC_FIELDS`) |

## Before measurements (not measured)

State reached before the ground truth existed; changes were judged by reading outputs and the
`warnings`, not by scores.

| When | Change |
|---|---|
| 2026-10-23 (`1badc49`) | Schema v3 for MMG/USG reports (per-breast findings, lesions with MMG and USG observations, nodes, conclusion); text-based checks (`checks.py`); page orientation detector |
| 2026-10-28 (`a10c7d5`) | Prompt v6 (dimension qualifier moved from the rules into the schema description); `plugins.load_class`; error result no longer fails when the LLM server is down; readable errors for bad env vars |
| 2026-10-28 (uncommitted) | Strict JSON schema for structured output (all keys required, no extras – llama.cpp / vLLM); EXIF applied before orientation detection; checks accept „obniżonej echogeniczności” / „normoechogeniczne” |
| 2026-10-28 | Ground truth: 12 reports read by hand from `data/reports` (24 lesions, 33 observations, 33 nodes) + transcripts for OCR scoring; `eval` with per-field accuracy, entity P/R/F1, OCR CER |

Known gap before the first measurement: the few-shot example leaves `zmiana.birads` null when the
BI-RADS is only in the conclusion, while the ground truth takes it from the conclusion line that
names the lesion – expect a low `zmiana.birads` score in the baseline.

## Queue

Bielik 4.5B q8_0 does not fit a 6 GB GPU with an 8k context; the experiments run on **Q6_K**
(second-state). Model choice is open between Bielik and Qwen3-4B (see `llm-comparison` in the log),
so the prompt experiments below run on both.

| # | Experiment | Hypothesis |
|---|---|---|
| 001 | `baseline` – Bielik 4.5B Q6_K, prompt v6, schema 4, 1 few-shot, structured, transcripts | Reference point for the LLM alone |
| 002 | `baseline-ocr` – same, `--input data/reports` | Gap to 001 = cost of OCR; CER shows how bad OCR is |
| – | Confidence intervals in `eval` (bootstrap over documents) | Done in notebook 03 (paired bootstrap); still missing in the `eval` CLI |
| 003 | `few-shot-0` | Does the example help or only cost context? |
| 004 | `no-structured` | Does enforcing the JSON schema change accuracy (not only parse failures)? |
| 005 | `few-shot-birads` – few-shot example takes lesion BI-RADS from the conclusion | `zmiana.birads` up, nothing else down (all three models miss it in llm-comparison) |
| 006 | `schema-4-wnioski` – `wnioski: list[Wniosek]` | 6/12 reports have several conclusion lines; the single `wniosek` loses recommendations |
| 007 | Bigger / other model (e.g. Bielik 11B) | Upper bound for prompt-only work |
| 008 | `normal-nodes` – rule: „doły pachowe bez cech patologii” is a node with `patologiczne: false` | Qwen3 `wezly_f1` up (it lists 15/33 nodes); deciding for the model choice |
| 009 | `verbatim-diacritics` – rule: copy values letter by letter, with Polish characters | Bielik's words outside the source text (4%) down; `wniosek.tekst`, `lokalizacje` up |
| 010 | `flags-null` – yes/no fields: repeat the null rule in the schema descriptions / few-shot | Spurious `false` in `piersi.zwapnienia` (38/60 on synthetic) and other flags down; the convention is settled (see Gold conventions) |
| 011 | `polaczenie-explicit` – stronger rule / example for `polaczenie_obserwacji.pewne` | Low priority: the field is not shown in the review form and is out of the pooled scores |

Commands for 001 and 002 (LM Studio running, model loaded):

```powershell
$env:LLM_MODEL = "bielik-4.5b-v3.0-instruct"
python -m workers.extraction experiment baseline --note "reference: Bielik 4.5B Q6_K, prompt v6, schema 4, 1 few-shot, structured, transcripts"
python -m workers.extraction experiment baseline-ocr --input data/reports --note "reference with OCR: same config on the scans"
```

## Log

<!-- Newest first. Template:

### 00N `name` – YYYY-MM-DD
- **Hypothesis:** …
- **Change:** … (commit / files)
- **Result:** field_accuracy a% → b%, … (from `experiment` output); notable fields: …
- **Decision:** kept / reverted – why
-->

### `scoring-form-fields` – 2026-11-29 (scoring change, no model run)
- **Hypothesis:** the scores penalise differences the review form does not see, which hides the
  differences it does see.
- **Change:** `obserwacja.*.typ` compared by kind of lesion (same patterns as the form's
  `lesionType`) instead of verbatim text; `zmiana.polaczenie_obserwacji.pewne` kept per field but
  left out of the pooled and per-document scores. Re-scored the cached `llm-comparison`
  predictions.
- **Result (`real`):** `field_accuracy` Bielik 0.711 → 0.741 [0.688, 0.799], Qwen3 0.745 → 0.770
  [0.686, 0.861], Gemma 0.702 → 0.740 [0.692, 0.786]. `obserwacja.usg.typ` Bielik 0.38 → 0.85,
  Qwen3 0.57 → 0.93, Gemma 0.44 → 0.94; `obserwacja.mammografia.typ` Bielik still the lowest
  (0.57). Which differences are significant did not change.
- **Decision:** kept. Scores from before this change are not comparable with later ones.

### `repeat-penalty` – 2026-11-29 (ad hoc script, no run record)
- **Hypothesis:** Bielik's corrupted copies („mikrozwwapnień”) come from LM Studio's default repeat
  penalty – the client sends only `temperature: 0`.
- **Change:** `repeat_penalty: 1.0` in the request; 6 synthetic reports with the most words outside
  the source text, plus 2 reruns with default sampling as a control.
- **Result:** words outside the source text 5, 6, 2, 3, 1, 1 vs 5, 4, 3, 3, 2, 2 before; control
  5 and 6 (cached run: 5 and 4). No effect. The errors are the model's own: lost Polish characters
  („chlonny”, „echogenicznosci”), typos („nacikająca”), added words („złośliwości”). Runs are not
  fully repeatable at `temperature: 0`.
- **Decision:** penalty left at the server default. Next: 009 `verbatim-diacritics` (the ASCII keys
  of the schema may push Bielik towards writing without Polish characters).

### `llm-comparison` – 2026-11-29 (notebook 03, no run record)
- **Hypothesis:** among local ~4B models that fit 6 GB of VRAM, the Polish Bielik extracts Polish
  MMG/USG reports best.
- **Change:** same OCR text (PaddleOCR) for every model; prompt v6, schema 4, 1 few-shot,
  structured output, context 8192. Bielik 4.5B v3.0 Q6_K, Qwen3-4B-Instruct-2507 Q6_K,
  Gemma 3 4B Q6_K (GPU offload 0.8: its times are not comparable). Paired bootstrap over
  documents, 10 000 resamples, 95% percentile intervals.
- **Result (`real`, 12 reports; scoring before `scoring-form-fields`, re-scored there):**

  | model | field_accuracy | zmiany_f1 | wezly_f1 | wniosek.birads | uncertainty ρ | s / report |
  |---|---|---|---|---|---|---|
  | Bielik | 0.711 [0.656, 0.770] | 0.700 [0.553, 0.875] | 0.807 [0.702, 0.917] | 0.833 | 0.467 | 47 |
  | Qwen3 | 0.745 [0.664, 0.834] | 0.718 [0.600, 0.848] | 0.542 [0.286, 0.746] | 1.000 | 0.302 | 25 |
  | Gemma | 0.702 [0.659, 0.746] | 0.471 [0.319, 0.609] | 0.759 [0.667, 0.875] | 0.583 | 0.364 | 90 |

  No significant difference in `field_accuracy` on `real`; on `synthetic` (30) Bielik and Qwen3
  beat Gemma (+0.07, +0.08), not each other. Significant on both sets: Bielik > Qwen3 in nodes
  (+0.28 / +0.51). Bielik, Qwen3 > Gemma in lesions on `real` (+0.23 borderline, +0.25).
  Systematic errors: Qwen3 drops normal nodes (15/33 predicted, 13 matched); Gemma splits
  lesions (61 predicted for 24 gold); Bielik corrupts copied text (4% of words not in the source,
  Qwen3 0.3%), which costs it `wniosek.tekst` (0.33 vs 0.83) and `lokalizacje`. Qwen3 is better
  in most single fields; Bielik's lead comes from nodes. Synthetic reports are 4–9 pp easier but
  reproduce each model's errors.

  Weakest fields, all models: `zmiana.polaczenie_obserwacji.pewne` (0.00–0.25: `true` without an
  explicit link), `zmiana.birads` (0.38–0.62: missed when the BI-RADS is only in the conclusion),
  `obserwacja.usg.typ` (0.38–0.57: generic „zmiana ogniskowa” instead of the quote),
  `piersi.zwapnienia` (0.54–0.62: gold `null` when the report is silent, models write `false` –
  a gold convention to settle, 38/60 cases on synthetic). `obserwacje_f1` counts observations of
  matched lesions only, so its denominator differs per model: not comparable across models.

  OCR input (PaddleOCR PP-OCRv6 medium, CPU): `real` CER 0.038, bag-of-words WER 0.040, worst
  0.111, 132 s/page; `synthetic` CER 0.011, WER 0.043, worst 0.038, 65 s/page – the synthetic
  scans are too clean.

  Run conditions: RTX 4050 Laptop 6 GB, LM Studio llama.cpp CUDA 12 runtime 2.14.0. The laptop
  hung several times under sustained load (`VIDEO_TDR_FAILURE`, later the GPU dropped off the PCIe
  bus at 84 °C / 45 W); the notebook now writes each result with `fsync`, pauses to cool down and
  logs the GPU every 5 s (`gpu__*.csv`).
- **Decision:** Gemma dropped. Choice between Bielik and Qwen3 deferred until 008 and 009; leaning
  to Qwen3 (faster, faithful copies, its weakness looks fixable in the prompt). Summary for the
  project report: `docs/extraction.md`.
