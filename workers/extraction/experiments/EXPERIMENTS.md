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
| „dobrze odgraniczona / ograniczony” | `brzeg: obwiedziony`, like „ostro odgraniczona” (`checks.py` knows both) | The BI-RADS „circumscribed”; the radiologists' common wording |
| Typos of the source in text values (`typ`, `lokalizacje`, `uwagi`, `wniosek.tekst`) | Corrected in the gold („kwadarnatów” → „kwadrantów”); quotes stay verbatim | The form shows the value to the doctor; a quote must still be found in the text |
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
(second-state). Model chosen for now: **Qwen3-4B** with the post-processing rules (see
`postprocess-rules`, `postprocess-pipeline` and `holdout` in the log); Bielik stays the fallback.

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
| ~~008–010~~ | Done as prompt v7 (`prompt-v7` in the log) | No effect on the errors they targeted |
| 011 | `polaczenie-explicit` – stronger rule / example for `polaczenie_obserwacji.pewne` | Low priority: the field is not shown in the review form and is out of the pooled scores |
| ~~012–013~~ | Done: `structuring/postprocess.py` in the pipeline (`postprocess-pipeline` in the log) | Gain kept on the cached v7 answers; `wezel.strona` above v7 |
| ~~014~~ | Done: `holdout` in the log (17 reports from the web, gold drafted by Claude) | Rules hold for flags and text; nodes barely fire; Qwen3 stays |
| 017 | `modality-cue` – a report without a header is read as USG when it uses USG-only words (echogeniczność, elastografia, głębokość) | Qwen3 calls 5/17 USG reports `mammografia` on `holdout`, which costs half of `zmiany_f1`; prompt rule 7 says a report without a header may be mammography |
| 018 | `holdout-2` – a second fresh set (hospital reports with their headers, or the web again) for any rule changed after `holdout` | `holdout` was looked at; a rule fixed on it needs new reports to be scored |
| 015 | `rerun-noise` – the same model and prompt run twice on `real` | How much the scores move between runs at `temperature: 0` (seen in `repeat-penalty`); differences smaller than that are noise |
| 016 | `qwen-lesions` – read where Qwen3 loses `zmiany_f1` on `synthetic` (−0.14 vs Bielik, v7) | A systematic error (merged / dropped lesions) or synthetic-only; not seen on `real` |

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

### `scoring-places` – 2026-12-15 (scoring change, no model run)

- **Why:** the gold of the tuning sets copies a location with „w” or „na” in front (34 times) and
  without (36 times), so a right answer was often counted as wrong.
- **Change:** `place()` in `evaluation/comparison.py` drops a leading „w”, „we” or „na”. All 21 runs
  of the baseline were scored again from their saved answers (`study-rescore`).
- **Result:** baseline on 69 reports: Qwen3 0.519 → 0.524, Bielik 0.472 → 0.476, Gemma 0.486 →
  0.488. With the rules, mean of the three models: 39 reports 0.502 → 0.730, 15 check reports
  0.492 → 0.796, `real_dev` 0.382 → 0.574, `synthetic_v1` 0.489 → 0.732. The scores in the entries
  below are from before this change.
- **Decision:** kept (author of the project).

### `prompt-v9` – 2026-12-15 (iteration 1 of the study, no model run yet)

- **Hypothesis:** after the rules the largest error left is a missed lesion. Qwen3 does not list
  groups of microcalcifications (s005, s105), and all three models put separate lesions of one
  breast into one (s016, s902, s907). Examples can show this; a rule cannot repair it.
- **Change:** two new invented examples instead of one: (1) mammography without a header and USG,
  two lesions of one breast, one of them joined with the mammography in words, nodes of both
  examinations; (2) two groups of microcalcifications, normal nodes, a conclusion in one sentence.
  The instructions are still those of v6.
- **Checked:** no shared 7-word sequence with any set (counts only). Three examples were tried on
  the tokenizers first: with Bielik they left 1423 of the 8192 tokens for the answer, while its
  longest one took about 1700.
- **Result:** not measured. Run: `study-run --stage tuning` (39 reports, three models).

### `rules-v1` – 2026-12-15 (saved answers of the baseline, no model run)

- **Hypothesis:** many errors of the baseline repeat and can be repaired from the text of the report.
- **Change:** 15 rules in `structuring/postprocess.py`; each docstring names its reports. Errors were
  read only on the 20 read reports of `synthetic_dev`, for all three models.
- **Result** (`study-rules`, mean `field_accuracy` of the three models): 39 reports 0.496 → 0.721;
  15 check reports 0.483 → 0.782; `real_dev` 0.382 → 0.572; `synthetic_v1` 0.489 → 0.731. On the 39:
  Qwen3 0.558 → 0.737, Bielik 0.477 → 0.744, Gemma 0.454 → 0.681. No rule lowers the mean of any
  group.
- **Below 0.005 on the 39 reports:** `puste_wartosci` (0.003), `jednostki` (0.002),
  `lokalizacja_bez_godziny` (0.003), `polaczenie` (0: its field is not counted).
- **Decision:** kept, all 15 as one change (author of the project, 2026-12-15). The set is far above
  the threshold of the protocol (0.028, the noise of Gemma 3); taken one by one, only `badania` and
  `prawidlowe_wezly` are. See "Changes to the protocol".

### `prompt-v8` – 2026-12-14 (no model run yet)

- **Why:** the old few-shot example shared 33 distinct 7-word sequences with the hospital reports
  (7 of the 8 test ones) and 3 with the synthetic test set. It also left the BI-RADS of the lesion
  empty, while the gold fills it in for 88 of 99 tuning lesions.
- **Change:** a new, invented example; the instructions are those of v6. The field conventions come
  from the tuning sets only. The test sets were only compared with the finished example by a script
  that prints counts: no shared 7-word sequence with any set.
- **Result:** not measured. v8 without rules is the baseline of the study.

### `holdout` – 2026-11-30 (`data/web_reports`, no run record) = queue 014
- **Hypothesis:** the frozen rules of `postprocess-pipeline` keep their gain on real reports
  nobody tuned them on, and Qwen3 is not worse than Bielik there.
- **Data:** 19 real Polish breast reports pasted by patients into Q&A pages (16 from
  znanylekarz.pl, 3 pasted in chat), text only (no OCR): almost all USG, short, many without a
  header or a conclusion line, with abbreviations and phone autocorrect noise („zmian
  gotówkowych”, „doły puchowe bez zmian węglowych”). Git-ignored, never pushed. 17 have gold
  (web06, web10 give no lesion side): 39 lesions, 19 nodes. **The gold was drafted by Claude**,
  the model that also wrote the 012–013 rules, before any model run and to the prompt rules, with
  the user deciding the open cases („dobrze odgraniczona” = `obwiedziony`, typos corrected in
  values, web14 flags `false`). So it is not a fully independent gold.
- **Change:** none – frozen rules, prompt v7, 1 few-shot, structured output, context 8192,
  Q6_K, as notebook 03. Raw answers saved (`data/exports/llm_comparison/holdout/`), rules applied
  offline (`data/web_reports/_tools/run_holdout.py`, `score_holdout.py`). 34/34 answers parsed.
- **Result:**

  | model | variant | field_accuracy | zmiany_f1 | wezly_f1 | wniosek | spurious flags | words outside text | s / report |
  |---|---|---|---|---|---|---|---|---|
  | Qwen3 | raw | 0.625 | 0.381 | 0.467 | 0.55 | 23 | 1.2% | 19 |
  | Qwen3 | rules | 0.679 | 0.381 | 0.500 | 0.55 | 1 | 0.0% | 19 |
  | Bielik | raw | 0.478 | 0.531 | 0.524 | 0.28 | 63 | 8.3% | 29 |
  | Bielik | rules | 0.547 | 0.531 | 0.524 | 0.28 | 7 | 4.0% | 29 |

  Paired bootstrap (10 000 draws of reports): rules − raw `field_accuracy` +0.055 [0.019, 0.099]
  Qwen3 and +0.071 [0.049, 0.103] Bielik, both significant; `wezly_f1` not significant.
  Qwen3 − Bielik with rules: `field_accuracy` +0.130 [0.063, 0.207] (significant), `zmiany_f1`
  −0.13 [−0.38, 0.16] and `wezly_f1` −0.03 [−0.27, 0.22] (not significant).
  - *Modality:* Qwen3 calls 5 of 17 USG reports `mammografia` (no header, prompt rule 7); Bielik
    adds `mammografia` to 11 of 17 (the few-shot example is MMG+USG). A wrong modality moves the
    observations under the other modality, so lesions and nodes do not match. With the gold
    modality put on every answer (a diagnostic, not a score): `zmiany_f1` Qwen3 0.38 → 0.64,
    Bielik 0.53 → 0.75; `wezly_f1` 0.50 → 0.63 and 0.52 → 0.71.
  - *Flags (013):* the rule that generalises best – spurious `false` 23 → 1 (Qwen3) and 63 → 7
    (Bielik); most of the `field_accuracy` gain.
  - *Text (snap):* Bielik's words outside the text 8.3% → 4.0% (12 reports had 5.5% → 0.4%).
  - *Nodes:* the rule added only 2 nodes (Qwen3), one with the wrong side: „…9mm.Doły pachowe bez
    zmian.” has no space after the period, so the sentence is not split and the side comes from
    „w piersi lewej”. The web wordings are mostly outside its phrase list („bez cech
    limfadenopatii”, „wolne od struktur patologicznych”, „bez patologicznych węzłów”, „w
    normie”), so Qwen3's missing normal nodes are mostly not fixed here.
  - Also seen: Qwen3 makes an intramammary node a node (the gold makes it a lesion), and gives
    `okolica` the location of a lesion („obwodowo”); Bielik `wniosek.tekst` 0.08.
- **Decision:** rules kept – the flag and text rules hold on unseen reports; the node rule does
  not transfer beyond its phrase list (expected for a list written on 12 reports). **Qwen3
  stays** the model: significantly better in `field_accuracy`, about 1.5× faster, no worse in
  lesions or nodes. Caveats: the set is not like the hospital reports (no headers, retyped,
  mostly USG, fragments), 17 reports, gold by Claude. Next: 017 (modality from USG-only words),
  then the node phrases and the sentence split without a space after the period – but any rule
  changed now must be scored on new reports (018), not on these.

### `postprocess-pipeline` – 2026-11-30 (cached v7 answers, no LLM run) = queue 012, 013
- **Hypothesis:** the rules of `postprocess-rules` keep their gain as pipeline code; adding a
  node per region of a sentence fixes the side of added nodes; a yes/no flag set to `false` for a
  feature the text never names is the models' error, not the report's, and can be set to `null`.
- **Change:** `structuring/postprocess.py`, called in `extract_from_text` after parsing
  (`postprocess` = normal nodes → verbatim text → flags), unit tests in
  `tests/unit/test_postprocess.py`.
  - *nodes:* same trigger as in notebook 05, but a sentence is split into regions („,” and
    „oraz”), each region its own node with the side from its own words; a region other than the
    axilla keeps its name from the text („nad- i podobojczyce”, „okolica podobojczykowa”), as in
    the gold. All 5 wrong sides of notebook 05 were such sentences („Dół pachowy prawy, nad- i
    podobojczyce lewe bez cech patologii.” → one `obustronnie` node, gold: two nodes). The USG
    part also starts at „W USG” (no change on either set).
  - *flags (013):* `false` → `null` when the folded text has no word of the feature: `obrzek`,
    `zwapn`/`kalcyf` (not after „mikro”), `mikrozwapn`, `ognisk|zmian|guz|torbiel|zageszcz`,
    `naciek` (for `skora.naciek` and `naciek_skory`). `true` is never changed. Checked first on
    the gold: the rule changes none of its values on either set.
  - *text:* as in notebook 05.
- **Result (v7 → all rules; notebook 05 both rules in brackets):**

  | model | set | field_accuracy | wezly_f1 | wezel.strona | spurious flags |
  |---|---|---|---|---|---|
  | Qwen3 | real | 0.786 → 0.820 (0.792) | 0.458 → 0.862 (0.806) | 0.91 → 0.96 (0.84) | 12 → 5 |
  | Bielik | real | 0.734 → 0.763 (0.739) | 0.780 → 0.909 (0.857) | 0.91 → 0.93 (0.81) | 16 → 10 |
  | Qwen3 | synthetic | 0.850 → 0.898 | 0.505 → 0.882 (0.873) | 1.00 → 1.00 | 40 → 5 |
  | Bielik | synthetic | 0.831 → 0.875 | 0.871 → 0.923 | 0.96 → 0.93 | 54 → 11 |

  Added nodes: Qwen3 17 on `real` (32 on `synthetic`), Bielik 7 (6); every added node has the
  side of a gold node quoting the same sentence. The flag rule alone: Qwen3 `real` 0.786 → 0.799,
  `piersi.zwapnienia` 0.57 → 0.81. Bielik's `wezel.strona` on `synthetic` drops because of
  matching, not added nodes: its own USG node with a MMG quote (synthetic19) pairs with a
  different gold node once the new ones are there. The spurious flags left are features the text
  names elsewhere (the rule looks at the whole report, not the breast) – mostly
  `zmiany_ogniskowe`, as nearly every report says „zmian”. No bootstrap this time.
- **Decision:** kept, in the pipeline for every model. Rules frozen from here: the region split
  and the flag words were written after looking at the same reports (3 sentences, the gold
  convention), so the caveats of `postprocess-rules` hold; queue 014 is the independent check.

### `postprocess-rules` – 2026-11-29 (notebook 05, no run record)
- **Hypothesis:** the systematic errors that prompt v7 did not fix are regular enough to be fixed
  in code after the LLM: Qwen3's missing normal nodes and Bielik's corrupted copies.
- **Change:** two rules applied to the cached v7 predictions (no LLM run), prototype in
  `notebook/05_postprocessing.ipynb`:
  - *normal nodes:* split the OCR text into the MMG part and the USG part (prompt rule 7); for
    each sentence about the axilla that is normal („bez cech patologii”, „niepowiększone” …) and
    has no node of that modality with a similar quote (0.6, the scoring threshold), add a node
    `okolica: "dół pachowy"`, `patologiczne: false`, side from the sentence, else `obustronnie`;
  - *verbatim text:* a text value not found in the OCR text is replaced by the most similar run
    of OCR words (n−1 … n+1 words, similarity ≥ 0.8 after folding). Applied to quotes, `typ`,
    `lokalizacje`, `uwagi`, `skora.stan`, `wniosek.tekst`, `zalecenie`. **Not** to `okolica` and
    `budowa`: the gold writes them normalised („dół pachowy” for „Doły pachowe”), and snapping
    them dropped `wezel.okolica` from 0.87 to 0.35 (Bielik, `real`) in a first try.
- **Result (`real`, both rules):**

  | model | field_accuracy | wezly_f1 | wniosek | words outside OCR |
  |---|---|---|---|---|
  | Qwen3 | 0.786 → 0.792 | 0.458 → 0.806 (sig.) | 0.833 → 0.833 | 0.2% → 0.0% |
  | Bielik | 0.734 → 0.739 | 0.780 → 0.857 (sig.) | 0.556 → 0.667 | 5.5% → 0.4% |

  Qwen3 got 14 nodes added on `real` (31 on `synthetic`), Bielik 4 (4); the text rule replaced
  8 of 102 values for Qwen3 and 34 of 123 for Bielik. Bielik `wniosek.tekst` 0.42 → 0.75,
  `obserwacja.mammografia.typ` 0.71 → 0.86. On `synthetic` Qwen3 `wezly_f1` 0.505 → 0.873 and
  `field_accuracy` +0.014 (sig.), Bielik `field_accuracy` +0.011 (sig.). Cost: added nodes take
  the side from the sentence, so `wezel.strona` drops (Qwen3 0.91 → 0.84, Bielik 0.91 → 0.81).
  **Qwen3 − Bielik after both rules:** `wezly_f1` −0.05 [−0.16, 0.08] on `real`, −0.03 on
  `synthetic` – no longer significant (was −0.33 / −0.37). The only significant difference left
  is Bielik > Qwen3 in `zmiany_f1` on `synthetic` (+0.14), not on `real`.
- **Decision:** kept as the way to fix systematic errors. **Qwen3-4B chosen for now**: after the
  rules it is not significantly worse than Bielik in anything on `real`, it is 1.5–2× faster and
  copies text faithfully without any rule (0.2% words outside OCR in every run). It is *not*
  shown to be better: every Qwen3 − Bielik interval still contains 0. Bielik stays the fallback
  (better uncertainty ρ, better `zmiany_f1` on `synthetic`).
- **Caveats (overfitting):** the rules were written after looking at the errors on the same 12
  reports they are scored on; the phrase list, the 0.8 threshold and leaving out `okolica` /
  `budowa` were chosen on this data, so the gain is optimistic. The synthetic set is no
  independent check (48 of 63 nodes are the same sentence). The node rule was written for
  Qwen3's error, so „both models with the rules” is not a neutral comparison. For it: all 14
  nodes added to Qwen3 on `real` match gold nodes, and the rules use generic report phrases and
  the source text, not the gold. Rules are frozen as they are; checks still owed: queue 014–016.
- **Next:** move both rules into the pipeline after parsing, with unit tests (012), and fix the
  side of added nodes.

### `prompt-v7` – 2026-11-29 (notebook 04, removed; results in `data/exports/llm_comparison/prompt-v7/`) = queue 008, 009, 010
- **Hypothesis:** three prompt rules fix the systematic errors of `llm-comparison`: Qwen3 lists
  normal nodes (008), Bielik copies text letter by letter with Polish characters (009), both
  write `null` instead of `false` for a feature the report does not mention (010).
- **Change:** prompt v7 (`structuring/prompts/system.md`): rule 5 adds „brak wzmianki to zawsze
  null”; rule 6 makes every sentence about the axilla a node, also a normal one, separately for
  MMG and USG; new rule 14 – text values copied letter by letter, with Polish characters, while
  the schema keys have none. Qwen3 and Bielik, same OCR text and settings as `llm-comparison`.
- **Result:**

  | model | set | field_accuracy v6 → v7 | wezly_f1 v6 → v7 | words outside OCR | spurious flags | s / report |
  |---|---|---|---|---|---|---|
  | Qwen3 | real | 0.770 → 0.786 | 0.542 → 0.458 | 0.2% → 0.2% | 14 → 12 | 25 → 24 |
  | Qwen3 | synthetic | 0.849 → 0.850 | 0.361 → 0.505 (sig.) | 0.3% → 0.4% | 40 → 40 | 18 → 19 |
  | Bielik | real | 0.741 → 0.734 | 0.807 → 0.780 | 4.4% → 5.5% | 14 → 16 | 47 → 35 |
  | Bielik | synthetic | 0.830 → 0.831 | 0.862 → 0.871 | 4.1% → 4.4% | 54 → 54 | 28 → 26 |

  The only significant change is Qwen3's nodes on `synthetic`, and Qwen3 still lists fewer than
  half of them (32/63). On `real` it gives 7 normal nodes for 25 in the gold. The few-shot example
  already shows exactly this case (two nodes for „Doły pachowe bez cech patologii”), so the
  model has both the rule and the pattern and still drops them. Bielik still writes `mri` nodes.
  Qwen3 − Bielik unchanged: no significant difference in `field_accuracy` (+0.05 on `real`),
  Bielik better in nodes on both sets and, with v7, in `zmiany_f1` on `synthetic` (+0.14).
  Uncertainty ρ: Bielik 0.82, Qwen3 0.24 on `real` (v6: 0.51, 0.27 – unstable with 12 reports).
  Bielik's speed-up is most likely the run (GPU temperature, fewer cool-down pauses), not the
  prompt.
- **Decision:** v7 kept – neutral on the scores, and its rules state the gold conventions. Adding
  rules to the prompt no longer moves the systematic errors of the 4B models (third change in a
  row with no effect, after `repeat-penalty`); next: fix them in code (`postprocess-rules`).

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
