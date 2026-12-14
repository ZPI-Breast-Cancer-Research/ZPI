# Extraction study: protocol

**Draft, 2026-12-14.** Written before the test runs. It fixes the questions, data, metrics and
comparisons, so that each section below becomes a section of the research report. Once accepted,
changes go to "Changes to the protocol" with a date and a reason. The runs themselves are logged
in `EXPERIMENTS.md`.

Everything run until now (`llm-comparison` … `holdout`) is the **exploratory phase**: it chose the
model, the prompt and the rules. Phases 1–3 below are the **confirmatory phase**. The report keeps
the two apart.

## Questions

| | Question | Runs on | Answer is |
|---|---|---|---|
| Q0 | How much do scores move when nothing changes? | dev, 5 identical runs per model | range of each metric; share of documents with identical answers |
| Q1 | Is Qwen3-4B better than Bielik 4.5B in the final pipeline? (**primary**) | test, once | difference in `field_accuracy` with 95% CI |
| Q2 | What does each part of the pipeline give? | dev; rules on/off also on test | difference to the reference configuration |
| Q3 | Do the results carry over between kinds of reports? | `real`, `web`, test by style and author | scores side by side, no pooling |
| Q4 | What does reading a scan cost? | `real` scans, synthetic images at levels 0–2 | score drop against the same text without OCR, next to CER |
| Q5 | Does the uncertainty point at the wrong results? | test, `real` | Spearman ρ with the error; error left after checking the k most uncertain reports |

| Q6 | Does the model follow a single change in the text? | behaviour tests | share of passed cases per kind of change |

## Data

| Set | Reports | Role | Limits to state in the report |
|---|---|---|---|
| `real_dev` (`data/ground_truth`) | 4 hospital, scans (patient01, patient03, patient07, patient10) | tuning | patient01 was used in the notebook, the other three were drawn at random |
| `real_test` (`data/ground_truth`) | the other 8, scans | test: Q1, Q3–Q5 | **seen before:** prompt v7 and the old rules were written after reading its errors |
| `web` (`data/web_reports`) | 17 from Q&A pages, text | Q3 | gold drafted by Claude, which also wrote the rules; already looked at |
| `synthetic` v1 | 30 | tuning, scored apart from `synthetic_dev` | repeats the same sentences, so a rule needs a case outside it; written by Claude, its gold read again against the text by Claude on 2026-12-14 (no error found), by no person |
| `synthetic_dev` | 35 | Q0, Q2, tuning | written by GPT (15), Gemini (15) and Claude (5); five scenarios are written by both GPT and Gemini |
| `synthetic_test` | 60 | Q1 (**primary**), Q2 (rules), Q3–Q5 | written by GPT and Gemini; seed 51408, plan SHA-256 `34ea8a4c4751`; no radiologist checked it |

Rules:
- `synthetic_test` is written before the tuning, but its texts and facts are not read by whoever
  tunes the prompt and the rules: the answers are saved straight to files and the build prints
  counts only. It is scored once, after the freeze. A text read by whoever tunes is dropped.
- **The prompt and the rules are built again from the tuning sets only** (`real_dev`,
  `synthetic_dev`, `synthetic` v1), starting from prompt v6 with no rules. A prompt line or a rule is added only when an error on the tuning sets or a gold
  convention asks for it, and the log names that report.
- This does not make `real_test` unseen: the people and the assistant who tune have read it. Its scores
  are given next to `synthetic_test`, and for all 68 reports together, always with that remark. The old
  configuration (v7 with the old rules) is scored on both sets for comparison.
- The few-shot example comes from none of the evaluated sets.
- **Gold quality:** there is no second annotator, so agreement between people is not measured. The
  author of the project reads 8 `web` reports, whose gold was drafted by Claude, and writes down the
  main fields (side, size, clock position, BI-RADS, nodes, conclusion) without seeing that gold.
  Agreement is reported for those fields only; disagreements are settled against the text and
  counted. The gold of `real` is not checked by anybody else, and the report says so.
- Synthetic reports: the number rejected by the checks and corrected by hand is reported.

**State of the sets, 2026-12-14** (SHA-256 over the names and contents of gold and text files):

| Set | Reports | SHA-256 |
|---|---|---|
| real_dev | 4 | `52270b0cf5792513` |
| real_test | 8 | `2a8fe80f229fd6da` |
| synthetic_dev | 35 | `68fe6a8cf18830f3` |
| synthetic_test | 60 | `9dda054d580704d3` |
| synthetic v1 | 30 | `820f6455018f2274` |

`synthetic_test`: 48 of 60 reports passed the checks at once, 58 after one correction round, 60 after
two; mostly wrong tags. Two of them (s051, s055) were shown to the assistant that prepared the data.
The tuning is done in a separate session that has not seen them; the test is also scored without
these two.

## Reference configuration

Qwen3-4B-Instruct-2507 Q6_K, prompt v7, schema 4, 1 few-shot, JSON schema enforced,
`temperature: 0`, context 8192, post-processing rules on, text input. Each run in Q2 changes
**one** thing.

| Variant (Q2) | Why |
|---|---|
| no few-shot example | does it help, and does it leak? Bielik adds `mammografia` to 11 of 17 USG reports on `web`, and the example is MMG+USG |
| no enforced schema | format restrictions can cost quality |
| rules off | the main claim of the exploratory phase; scored on the same raw answers, no new run |
| modality cue (queue 017) | only if it is adopted on dev |

**Baseline without a model:** a regular expression for the BI-RADS of the conclusion
(`wniosek.birads`), scored on every set. If it matches the LLM there, the report says so.

## Training

No model is trained in this study. "Training" here is tuning the prompt and the rules on dev.
There are 29 real reports with gold; the studies that fine-tuned used about 1000 reports or more
(Nowak et al. 2025, Sheng et al. 2026), and a model trained on our synthetic reports and scored on
synthetic reports would mostly learn the style of their authors.

Optional extension, after phase 3: LoRA of Qwen3-4B on a **separate** synthetic set (about 300 new
scenarios, another seed), scored once on `real`, `web` and the test set.

## Iterations on dev

| # | Run | Models | New LLM run |
|---|---|---|---|
| I0 | reference configuration, 5 times (Q0) | Qwen3, Bielik | yes |
| I1 | no few-shot example | Qwen3, Bielik | yes |
| I2 | no enforced schema | Qwen3 | yes |
| I3 | rules off | Qwen3, Bielik | no, answers of I0 |
| I4 | false warnings of `check_extraction` fixed | – | no, answers of I0 |
| I5 | modality cue (queue 017) as a rule in code | Qwen3, Bielik | no, answers of I0 |
| I6 | few-shot example with the lesion BI-RADS taken from the conclusion (queue 005) | Qwen3 | yes |

A change is adopted when `field_accuracy` or the metric it targets rises by more than the range
of I0, and no secondary metric falls by more than that range. No further iterations are added
after I6: each look at dev makes its scores more optimistic. Then the configuration is frozen.

## Behaviour tests

One thing is changed in a synthetic v1 report; the answers before and after are compared. The
expected effect follows from the change, so the test does not depend on the quality of the gold.

| Change | Expected |
|---|---|
| left ↔ right everywhere | only the sides swap |
| another size of one lesion | only that size changes |
| another BI-RADS in the conclusion | only `wniosek.birads` and the BI-RADS that follow from it |
| „bez mikrozwapnień” ↔ „widoczne mikrozwapnienia” | only that flag changes |
| the sentence about nodes removed | no nodes of that examination |
| the USG header removed | nothing changes (known error of Qwen3) |
| no Polish characters, a few typos | nothing changes but the copied text |

Run with the reference configuration and again with the frozen one, both models.

## Metrics

- **Primary:** `field_accuracy` per report (the fields the review form uses).
- **Secondary:** `zmiany_f1`, `wezly_f1`, `wniosek.birads`, seconds per report.
- **Errors by kind:** missing, spurious and wrong value, counted separately; words outside the
  source text. Over-reporting and omission mean different work for the doctor.
- Failed answers (no valid JSON) count as errors and are reported.

## Statistics

- Paired bootstrap over reports, 10 000 resamples, 95% percentile CI, fixed seed.
- One primary comparison (Q1). All others are secondary: reported with CIs, without claims of
  significance across many fields.
- "No significant difference" is never written as "equal".
- What the test set can show (from the variance of `holdout`, 17 reports, scaled by √n; rough,
  the variance of synthetic reports may differ):

  | Reports | `field_accuracy`: detectable difference (80% power) | `zmiany_f1` | `wezly_f1` |
  |---|---|---|---|
  | 12 | 0.12 | 0.46 | 0.42 |
  | 17 | 0.10 | 0.39 | 0.35 |
  | 60 | 0.055 | 0.21 | 0.19 |

  So 60 reports are enough for Q1 if the difference is like that on `web` (+0.13), and **not**
  enough to confirm the −0.14 in `zmiany_f1` seen on synthetic v1.
- A difference smaller than the range found in Q0 is treated as noise.

## Order

| Phase | Steps | Done when |
|---|---|---|
| 0. Tools | run records store the missing items (below); bootstrap in `eval` instead of the notebook; BI-RADS baseline | one command gives a record with CIs |
| 1. Data | `synthetic_dev` and `synthetic` v1 reviewed, `synthetic_test` built unread; 8 `web` reports read by the author | `gold_sha` of every set written here |
| 2. Dev | I0–I6 and the behaviour tests (I4 before Q5: false warnings raise the uncertainty) | configuration and code frozen, commit written here |
| 3. Test | both models once on `synthetic_test` and `real_test`; Q1, Q3, Q4, Q5; behaviour tests again (Q6) | tables and figures generated from the records |

If a bug in the code is found in phase 3, it is fixed, the test run is repeated and both results
are reported.

**Run records.** `experiments/runs/` is empty: every result so far came from notebooks or ad hoc
scripts. From phase 2 each number in the report comes from a committed record. A record still
lacks: quantisation and SHA-256 of the model file, server name and version, temperature and
context size, scores per report (needed for the bootstrap), repeat number. It must hold no
report text or quotes.

## Report outline

1. Aim and questions – *Questions*
2. Related work – *Sources*
3. Data and gold standard – *Data*, check of the web gold
4. Pipeline and configuration – *Reference configuration*
5. Method – *Metrics*, *Statistics*
6. Exploratory phase – `EXPERIMENTS.md`, summary in `docs/extraction.md`
7. Results – one subsection per question, Q0–Q6, each with one table or figure
8. Error analysis – ten worst reports of the test set, by kind of error
9. Limitations – limits from *Data*, power, no radiologist
10. Appendix – prompt, schema, MI-CLEAR-LLM checklist

## Sources

Abstracts were read, not the full texts, unless noted. Read the full text before citing a detail.

| Source | Used for |
|---|---|
| Park et al. 2025, MI-CLEAR-LLM update, doi:10.3348/kjr.2025.1522 | what to report; covers self-hosted models |
| Gallifant et al. 2025, TRIPOD-LLM, doi:10.1038/s41591-024-03425-5 | wider reporting checklist |
| Górski et al. 2026 (preprint), doi:10.21203/rs.3.rs-11746138/v1 | Polish notes, Bielik, Qwen3; over-reporting, copying from the prompt |
| Obuchowski et al. 2023, aclanthology.org/2023.bsnlp-1.14 | extraction from Polish radiology reports before LLMs |
| Nowak et al. 2025, doi:10.1148/radiol.240895 | open models against rules and BERT; how many reports fine-tuning needs |
| Sheng et al. 2026, doi:10.1007/s00330-025-12147-2 | mammography, nested BI-RADS JSON, local fine-tuning |
| Cheng et al. 2026, doi:10.3390/diagnostics16213502 | breast ultrasound reports, 24 open models |
| Dennstädt et al. 2025, doi:10.1093/jamiaopen/ooaf128 | regular expressions as a baseline for BI-RADS |
| Spaanderman et al. 2025, arXiv:2511.10658 | prompting strategies, agreement of annotators as reference |
| Woźnicki et al. 2025, doi:10.1007/s00330-024-11074-y | model against two human readers |
| Bose et al. 2026, arXiv:2601.03232 | scenario-first synthetic reports |
| Tam et al. 2024, arXiv:2408.02442; Geng et al. 2025, arXiv:2501.10868 | effect of an enforced format |
| Atil et al. 2024, arXiv:2408.04667 | repeated runs at temperature 0 |
| Card et al. 2020, arXiv:2010.06595; Dror et al. 2018, doi:10.18653/v1/P18-1128 | power, choice of test |
| Schimmelpfennig et al. 2025 (CeRTS), doi:10.1016/j.jbi.2025.104900; Shrestha et al. 2026, arXiv:2603.00924 | confidence from token probabilities, calibration |
| Neveditsin et al. 2025, arXiv:2511.13523 | photographed reports, OCR against multimodal models |

## Changes to the protocol

Before acceptance:

- 2026-12-14: the authors get the facts as English notes and a drawn way of writing. With Polish
  facts GPT repeated four or more words in a row in 61% of them (334/549, 81 reports), and 63 of
  the 64 accepted reports shared a sentence with another one. That trial is not used.
- 2026-12-14: 41 test texts of that trial were shown to the assistant that writes the rules, so the
  test set is now written only after the freeze.
- 2026-12-14: no second annotator is available; replaced by a blind check of 8 `web` reports by the
  author of the project.
- 2026-12-14: the 60 test reports are written before the tuning, unread, instead of after the freeze.
- 2026-12-14: `real` is split into 4 reports for tuning and 8 for the test; prompt and rules are
  rebuilt without those 8.
  The sections "Reference configuration" and "Iterations on dev" have to follow this.
