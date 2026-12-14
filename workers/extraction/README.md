# Report extraction (OCR + local LLM)

Extracts structured data from mammography / USG breast reports (text or scanned):

```
JPG → orientation → OCR → normalize → prompt → local LLM → parse + validate → checks → ExtractionResult (JSON)
```

Pure Python with no Django imports, so the module can be developed and run on its own (CLI,
notebooks); `tasks.py` is the only file that needs Django/Celery. It depends only on its own `requirements*.txt`
and does not change the backend's dependencies.

**Data never leaves the machine.** The LLM client sends requests only to hosts on
`LLM_ALLOWED_HOSTS` (default: `localhost`, `127.0.0.1`, `host.docker.internal`), ignores proxy
environment variables, and does not use any cloud SDK. Logs contain file names only, never
report text.

## Running the extraction worker (Windows / PowerShell)

The whole pipeline runs locally from the CLI, without Docker and without the rest of the app:
photo of a report → orientation → OCR → local LLM → JSON with warnings.

### 1. LLM server (LM Studio)

1. *Discover* → `second-state/Bielik-4.5B-v3.0-Instruct-GGUF` → download **Q6_K** (~3.9 GB).
   The official speakleash repo has only q8_0, which with an 8k context needs ~6 GB of VRAM and
   does not fit a 6 GB GPU. Keep a single quantisation downloaded, so the model id stays
   `bielik-4.5b-v3.0-instruct`.
2. *Developer* → select the model → *Load* settings:
   - **Context Length** `8192` (the model's maximum; the prompt + report + answer need ~6k tokens),
   - **GPU Offload** max (all layers on the GPU),
   - **Flash Attention** on.
3. *Load Model* → *Status: Running* (`http://localhost:1234`).

The model must have at least an 8k-token window: Bielik-7B-Instruct v0.1 (4k) does not fit the
prompt.

### 2. Python environment (once)

Python 3.12 – PaddlePaddle has no wheels for newer versions yet. From the repo root:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r workers/extraction/requirements-paddle.txt
# text reports only, without OCR: pip install -r workers/extraction/requirements.txt
```

On the first OCR run PaddleOCR downloads its models (~150 MB) to `%USERPROFILE%\.paddlex`; after
that it works offline. The worker image downloads them at build time (`fetch_models.py`), so the
worker itself never needs the internet.

### 3. Run

```powershell
.venv\Scripts\activate
$env:LLM_MODEL = "bielik-4.5b-v3.0-instruct"   # LM Studio lists every downloaded model

python -m workers.extraction models            # model ids on the server
python -m workers.extraction ping              # the LLM answers
python -m workers.extraction ocr data/reports/skan.jpg     # OCR only: rotation + text
python -m workers.extraction run data/reports/skan.jpg     # full extraction → JSON on stdout
python -m workers.extraction run data/reports --out data/exports/ext.jsonl   # whole folder
python -m workers.extraction extract opis.txt              # LLM only, from a text file
```

`run` prints one JSON per document to stdout (or `--out`, one line each) and a summary to stderr,
e.g. `ok – 1 lesions, 2 lymph nodes, LLM 34s, OCR 66s, 2 warnings`. Check `warnings` first: they point
at fields that do not follow from the report. `provenance` says which model, prompt and rotation
produced the result (the CLI output; the backend keeps these in columns of the report row and
in the versions it points at).

Input: a single file, or a directory where every `.jpg`/`.png`/`.txt` file is one document and
every subdirectory is one multi-page document (pages = images sorted by name). A failed document
is recorded with `"status": "error"` and the batch continues.

Every result also has `uncertainty` in [0, 1] (higher = less certain, 1.0 for an error), which
orders the review queue, and `uncertainty_components` that say where it comes from:

| Component | Value |
|---|---|
| `error` | 1.0 when the extraction failed (the uncertainty is then 1.0) |
| `warnings` | `1 − exp(−2 · Σ weights / items)`: weight 1 for a quote or number not in the text, 0.5 for shape / margin / echogenicity not in the quote, a USG-only field in MMG, a lesion in a breast without focal lesions, 0.25 for verbatim words not in the text and structural warnings; items = 1 + observations + nodes, so a long report is not doubted for its length |
| `ocr` | `(0.95 − mean OCR confidence) / 0.15`, clipped to [0, 1]; 0 for text input |
| `retry` | 0.2 when the first LLM answer was not valid JSON |

They are joined with a noisy-OR, `1 − Π(1 − c)`: one strong signal is enough to put a document
high in the queue. The weights are fixed in `structuring/uncertainty.py`, not tuned on the 12
gold documents. `uncertainty` is computed from the saved fields, so reading an older result back
gives the current formula. The LLM's token probabilities are not used: LM Studio returns
`logprobs: null`, also with structured output.

Useful flags: `--few-shot 0` (no example, shorter prompt), `--orientation none` (upright scans,
faster), `--model <id>` (instead of `LLM_MODEL`), `--no-structured` (do not enforce the JSON
Schema on the server).

Keep real reports under `data/` (git-ignored) and write results to `data/exports/`. Never commit
them – the output contains the report text.

### Troubleshooting

| Symptom | Fix |
|---|---|
| `Several models available … Choose one with LLM_MODEL or --model` | set `$env:LLM_MODEL` (see `models`) |
| `Cannot connect to http://localhost:1234` | LM Studio: *Developer* → *Status: Running* |
| `HTTP 400 … context` or `Parsing: …` after 2 attempts | context too small: reload with 8192, or `--few-shot 0` |
| `ConvertPirAttribute2RuntimeAttribute not support` | PaddlePaddle 3.3 oneDNN bug on Windows CPU; the engine disables oneDNN – update this module |
| `paddlepaddle` install fails with a long path error | enable Windows long paths or use a short venv path |
| LM Studio: *0 GPUs detected* / `nvidia-smi`: *GPU access blocked by the operating system* | the dGPU is switched off: plug in the charger, set a non-battery power mode in the laptop vendor tool (e.g. MSI Center *User Scenario*), restart LM Studio |
| LLM takes 30–40 s per report | the model runs on the CPU – check *GPU Offload* and *GPU Settings* in LM Studio |

## Evaluation

`warnings` only say that a field does not follow from the text; accuracy needs hand-checked
ground truth. It lives in `data/ground_truth/` (git-ignored as a whole – it contains report text):

```
data/ground_truth/<scan>.json       # {"source": "<scan>.jpg", "data": EkstrakcjaBadania}, read by hand from the scan
data/ground_truth/text/<scan>.txt   # hand-typed report text from „Opis badania:” – reference for OCR
```

```powershell
# full pipeline (OCR + LLM) – scores extraction and OCR (character error rate vs text/)
python -m workers.extraction run data/reports --out data/eval/runs/full.jsonl
python -m workers.extraction eval data/eval/runs/full.jsonl --report data/eval/runs/full.report.json
# LLM alone on the perfect text – the gap to the run above is what OCR costs
python -m workers.extraction run data/ground_truth/text --out data/eval/runs/llm.jsonl
python -m workers.extraction eval data/eval/runs/llm.jsonl
```

`eval` uses `data/ground_truth` unless `--gold` says otherwise. New scans: `gold-init <run.jsonl>
--out-dir data/ground_truth` writes skeletons from a run (never overwrites), which must then be
corrected by hand against the scan.

Annotation conventions (where the schema leaves a choice):
- Every finding with its own size, location or BI-RADS is a lesion, including microcalcification
  clusters/areas and benign findings (cysts, lipomas; `strona` = `obustronnie` when both breasts).
  A biopsy marker or a pacemaker shadow is not.
- `zmiana.birads` comes from the conclusion line that names the lesion (the body rarely gives it).
- One `wniosek` per report: with several conclusion lines it holds the line with the highest
  BI-RADS (`tekst` without the category and the recommendation, `zalecenie` verbatim).
- Nodes are recorded per modality and side; `okolica` is the region in the nominative
  („dół pachowy”, „okolica podobojczykowa”), negated regions get `patologiczne = false`.
- `godzina` is the clock position only (`godz 9-2cm` → `"9"`, distance 2 cm).
- `piersi.zmiany_ogniskowe` is true when any lesion of that breast is described in either modality.

Documents are matched by file stem (`skan.jpg` ↔ `skan.txt` ↔ `skan.json`). Lesions, their
observations and nodes are paired by quote overlap (same modality), and `eval` reports
precision / recall / F1 for them. For each field of the paired items it reports accuracy plus
`missed` (gold has a value, prediction is null) and `spurious` (the reverse). Fields of unpaired
items are not scored, because recall already counts them. A failed document is scored as an
empty extraction. Verbatim text fields count as correct at ≥ 90 % similarity after folding case
and diacritics, and `wymiary.max_mm` compares sizes after unit conversion. A document whose text
is a few-shot example is skipped, since it would inflate the scores (`--include-leaked` to keep it).
For runs with OCR, the character error rate (CER) is the edit distance to `text/<scan>.txt` after
normalisation, with whitespace collapsed. CER counts a line read in the wrong place twice, so next
to it is an order-insensitive word error rate (`ocr_bow_wer`: the words of both texts compared as
bags). High CER with low `ocr_bow_wer` means the text is right but out of order; both high means
misread characters. The output contains file names and numbers only.

`uncertainty` is checked against the error rate of each document (share of its compared fields
and paired items that are not correct, unpaired items included): the Spearman correlation
(`uncertainty_rho`; 1.0 = the queue order matches the errors exactly) for the whole value and
for each component, and how many of the 3 most uncertain documents are among the 3 worst. The
queue needs the order, not calibrated values, so both are rank-based. With 12 documents only a
clear correlation (above ~0.58) is more than noise.

The top of the output is a `summary`: pooled accuracy over all scored fields, accuracy per field
group (`piersi`, MMG / USG observations, `zmiana`, `wezel`, `wniosek`), entity F1, conclusion
BI-RADS accuracy and `uncertainty_rho`. Use it to compare runs.

### Experiments

To keep a history of what improves the results, run changes as experiments instead of plain
`run` + `eval`:

```powershell
python -m workers.extraction experiment baseline --note "hypothesis"   # transcripts (LLM alone)
python -m workers.extraction experiment baseline-ocr --input data/reports
python -m workers.extraction experiment old-run --predictions data/eval/runs/x.jsonl  # record an existing run
python -m workers.extraction experiments                               # table of all experiments
```

Each one saves `experiments/runs/<id>_<name>.json`: the configuration (model, few-shot,
structured output, OCR, prompt / schema version **and hash**, git commit, ground-truth hash), runtime
and all scores – no report text, so records are committed with the code. Predictions go to
`data/eval/runs/<id>_<name>.jsonl` (git-ignored). The command prints the difference to the previous
experiment. The reasoning (hypothesis → result → decision) goes into
[`experiments/EXPERIMENTS.md`](experiments/EXPERIMENTS.md), and
`notebook/02_extraction_experiments.ipynb` plots the history (needs `matplotlib` and `jupyter` –
the `dev` dependency group).

### Synthetic reports

`data/synthetic/` (git-ignored) holds made-up reports in the layout of `data/ground_truth`:
`<name>.json` gold and `text/<name>.txt` with a fictional header and footer. They are written in
the clinic's style but describe no patient. `render` turns them into images that look like phone
photos of printouts, so the whole pipeline (orientation, OCR, LLM) can be tested on them:

```powershell
python -m workers.extraction render data/synthetic/text --out-dir data/synthetic/images --seed 0
python -m workers.extraction run data/synthetic/images --out data/eval/runs/synthetic.jsonl
python -m workers.extraction eval data/eval/runs/synthetic.jsonl --gold data/synthetic
```

Each image gets its own mix, picked from the seed and saved in `images/render.json`:
- `level`: 0 is a clean scan; 1 and 2 are photos of the page on a squared-paper desk, with
  perspective, tilt, uneven light, blur, noise and JPEG artefacts, stronger at 2;
- `rotation`: 0, 90, 180 or 270°, for the orientation detector;
- `marks`: red or blue pen notes over the text (a bracket in the margin, dates and roman
  numerals next to the conclusion, a circled number), which OCR tends to read in;
- `crop`: the photo starts at „Opis badania:”, without the header.

`--level` with `--rotation`, `--marks` and `--crop` renders all images the same way, e.g. one
folder per level to see how scores fall as photos get worse. Rendering needs `matplotlib` (for
its DejaVu fonts) and `numpy`.

`data/synthetic_dev/` and, later, `data/synthetic_test/` (git-ignored) are the planned sets: what
each report says is decided first, and the text is written from it (method: [Bose et al. 2026](https://arxiv.org/abs/2601.03232),
[Doremus et al. 2025](https://arxiv.org/abs/2508.02771)).

```powershell
python -m workers.extraction synth-plan data/synthetic_test --count 60 --seed <new> --pilot 0 --dev 0
# paste each prompts/A-*.md and B-*.md into a chat, save the answer under the same name in answers/
python -m workers.extraction synth-build data/synthetic_test
python -m workers.extraction eval <predictions> --gold data/synthetic_test/test
```

1. **Plan** (`scenarios.py`): fixed quotas of BI-RADS categories, kinds of examination and five
   writing styles, with rare cases oversampled; the rest is drawn from the seed within what BI-RADS
   allows for a finding. Each scenario is a list of facts and the gold they make.
2. **Text** (`authoring.py`, `notes.py`): two language models, A and B, neither of them one we
   evaluate, write half of the reports each. They get the facts as English notes, so that no Polish
   wording can be copied, with a style and a drawn way of writing. They never see a real report.
3. **Checks**: a report with a missing fact, another number, side or feature is rejected.
   Warnings of `check_extraction`, sentences like a real one and repeated ones go to `build.json`
   for a person to look at; they do not reject, or the set would keep only wording our rules know.
   Rejected reports get a new prompt in `prompts/<author>-retry<round>-<n>.md`. Corrections made by hand are
   listed in `corrections.md` of the set.
4. **Split**: `synthetic_dev` (35) is for changing rules and prompts. The test set (60) is written
   only after they are frozen and is scored once (`experiments/PROTOCOL.md`).

Synthetic reports were written by a language model, so they are likely easier than real ones.
Use them for broad checks (does a change break a kind of report, how OCR copes with bad photos)
and keep the headline scores on `data/ground_truth`. Never copy them into `data/ground_truth` or
the few-shot examples.

## Configuration

Environment variables; the CLI flags `--ocr`, `--orientation`, `--base-url`, `--model`, `--few-shot` and
`--no-structured` override them.

| Variable | Default | |
|---|---|---|
| `OCR_ENGINE` | `paddle` | key in `ocr/registry.py` |
| `OCR_LANG` | `pl` | |
| `OCR_ORIENTATION` | `paddle` | page rotation detector: `paddle` (document orientation classifier), `none` |
| `LLM_PROVIDER` | `local_http` | key in `llm/registry.py` |
| `LLM_BASE_URL` | `http://localhost:1234/v1` | LM Studio; vLLM `:8000/v1`, Ollama `:11434/v1`; from Docker `http://host.docker.internal:1234/v1` |
| `LLM_MODEL` | empty | empty = the only model loaded on the server |
| `LLM_ALLOWED_HOSTS` | `localhost,127.0.0.1,host.docker.internal` | add only trusted on-premise servers |
| `LLM_TIMEOUT` | `300` | seconds |
| `LLM_STRUCTURED_OUTPUT` | `true` | the server constrains output to the JSON Schema |
| `EXTRACTION_FEW_SHOT` | `1` | few-shot examples per request |

The Celery worker takes the LLM model, structured output and the few-shot examples from the
extraction version in use (`module_version`, module `ext`) and the OCR engine and its settings
from the OCR version in use; the variables above decide only for the CLI and for a database
without versions. A version with another `prompt_version` than `PROMPT_VERSION` fails the
report instead of running with the wrong prompt.

## Swapping components

- **Another model:** load it on the server and pass `--model`.
- **Another server with the same API** (vLLM, Ollama, llama.cpp server): change `LLM_BASE_URL`.
- **Another LLM backend** (e.g. `transformers` in-process): a new module in `llm/` implementing
  `LLMClient` (`llm/base.py`) and one entry in `llm/registry.py`; its constructor options are filled
  in `Extractor.from_settings` (`pipeline.py`).
- **Another OCR engine:** a new module in `ocr/` implementing `OcrEngine` (`ocr/base.py`, method
  `read_page(image) -> OcrPage`), one entry in `ocr/registry.py`, and its own
  `requirements-<engine>.txt`. Import the engine library inside the class, not at module level,
  so other engines work without it installed.
- **Page orientation** is a separate step before OCR (`orientation/`), so it works with any OCR
  engine: a detector returns the correction angle (0/90/180/270), our code rotates the page
  (Pillow), and the OCR engine reads an upright image. The `paddle` detector is a separate
  classifier (PP-LCNet document orientation), not part of the OCR engine, so it keeps working when
  another OCR engine reads the text. Another detector is a new module in `orientation/`
  implementing `OrientationDetector` and one entry in `orientation/registry.py`. OCR confidence is
  not a usable orientation signal: PaddleOCR reads rotated text with full confidence.

Every result stores what produced it (`provenance`: OCR engine + version, OCR confidence,
orientation detector and per-page rotation, LLM model, prompt version, schema version), so runs with different components can be compared. In the backend there is no `provenance` column: the
per-run values are columns of the report row, the rest comes from the `ocr` and `ext` versions
the row points at (`docs/database.md`).

## Layout

| File | Role |
|---|---|
| `schema.py` | data contract: `EkstrakcjaBadania` (what the LLM returns – per-breast findings, lesions with MMG/USG observations, nodes, conclusion), `ExtractionResult` (envelope) |
| `pipeline.py` | `Extractor` – the pipeline built from `Settings` (LLM client, OCR and orientation loaded on first use), used by the CLI and the Celery task; plain functions `extract_from_images`, `extract_from_text`, `run_ocr` |
| `documents.py` | input documents: `find_documents` (file / directory / page folders), `Document`, supported suffixes |
| `errors.py` | all exceptions; `ExtractionError` is the base of `LLMError`, `OcrError`, `OrientationError`, `ParseError` |
| `ocr/` | OCR interface, PaddleOCR engine, registry |
| `utils/` | technical helpers: `plugins.py` loads a registered class by name on demand (used by the registries); `<library>.py` holds helpers for one library shared by several components, e.g. `paddle.py` (PaddleOCR import and result format for `ocr/paddle.py` and `orientation/paddle.py`) |
| `orientation/` | page orientation detector (PaddleOCR document classifier), rotation, registry |
| `llm/` | LLM interface + local-host guard, HTTP client for `/v1/chat/completions`, registry |
| `normalize.py` | layout-only clean-up of OCR text (never changes words or numbers); drops the form header before „Opis badania” and the footer („Wykonał/a:”, „Opis:”) |
| `matching.py` | fuzzy text matching tolerant to OCR noise, case and diacritics: `fold`, `quote_similarity`, `text_similarity`; shared by checks and evaluation |
| `structuring/` | report text → structured data: `prompting.py` + `prompts/` prompt, field list generated from the schema, few-shot examples; `parsing.py` JSON extraction from the answer + schema validation (one retry with feedback); `checks.py` warnings: quote not found in the report, verbatim fields not in the report, numbers not in the observation's quote, shape / margin / echogenicity not supported by the quote, USG-only fields in a mammography observation, inconsistent observation links, lesion in a breast marked without focal lesions; `uncertainty.py` uncertainty of a result from its error, warnings, OCR confidence and retries |
| `datagen/` | synthetic test data: `render.py` report text → image like a phone photo of a printout (`render`), with levels of difficulty, rotation, pen marks and cropping; `scenarios.py`, `notes.py`, `authoring.py`, `dataset.py` the planned synthetic set (`synth-plan`, `synth-build`); never used by the worker |
| `evaluation/` | scoring predictions against gold files (`eval`): `scoring.py` `evaluate` – which documents are scored (skipped, few-shot leak) and run-level data; `comparison.py` `Comparison` of one document – entity matching, per-field comparison; `scores.py` counters and metrics of one field (`FieldScore`), entity type (`EntityScore`) or OCR text (`OCRScore`: character error rate against the transcripts); `report.py` `Report` – all scores of a run, summary, JSON export; `loading.py` gold, transcript and prediction files; `formatting.py` text tables of a report and of the experiment history; `tracking.py` experiment history – records with configuration fingerprints and scores, journal (`experiment`, `experiments`) |
| `experiments/` | experiment records (`runs/`) and journal `EXPERIMENTS.md` |
| `__main__.py` | CLI |
| `tasks.py` | Celery task `extraction.run` (worker entry point, needs `backend/` on the path): sets the backend report row (`reports`) to PROCESSING and pins the `ocr` and `ext` versions in use, runs the pipeline set up the way those versions say, and saves the result in the columns of its step: OCR (`ocr_text`, `ocr_confidence`, `ocr_seconds`, `ocr_engine_version`, `page_rotations`), then LLM (`generated_report` – the `EkstrakcjaBadania` JSON for the review form, `warnings`, `llm_seconds`, `attempts`, `schema_version`) and `uncertainty` (the column the review queue sorts by; 1.0 when the task itself fails) with status COMPLETED, or the reason and `failed_step` with FAILED. Rows a doctor already reviewed are never overwritten |

Changing `structuring/prompts/` or `structuring/prompting.py`: bump `PROMPT_VERSION`. Changing `schema.py`: bump
`SCHEMA_VERSION` and update `structuring/prompts/few_shot/` (examples are validated against the schema at
load time). Few-shot reports must be synthetic.
