# Extraction study: protocol

**Version 1, 2026-12-14;** the author of the project accepts it by committing it. Written before the
first model run of the study. It fixes the questions, data, metrics and comparisons, so that each
section below becomes a section of the research report. Once accepted, changes go to "Changes to the
protocol" with a date and a reason. The runs themselves are logged in `EXPERIMENTS.md`.

Everything run before this protocol is the **exploratory phase**. It suggested the models and the
hypothesis; none of its scores is a result of this study. The prompt and the rules are built again
from the tuning sets.

## Questions

| | Question | Runs on | Answer is |
|---|---|---|---|
| Q0 | How much do scores move when nothing changes? | `real_dev` + `synthetic_dev`, 3 identical runs per model | range of `field_accuracy`; share of reports with identical answers |
| Q1 | Which of the three models, Qwen3-4B, Bielik 4.5B or Gemma 3 4B, does the task best? (**primary**) | `synthetic_test`, once; next to it `real_test` and all 68 | differences in `field_accuracy` between the three pairs, with CIs |
| Q2 | What do the new prompt and each rule give? | tuning sets and test | difference to the reference configuration |
| Q3 | Do the results carry over between kinds of reports? | `real_test`, `synthetic_test` by style and author | scores side by side |
| Q4 | What does reading a scan cost? | 8 scans of `real_test`, 60 images of `synthetic_test` (20 per quality level) | score drop against the same text without OCR, next to CER |
| Q5 | Does the uncertainty point at the wrong results? | all 68 test reports | Spearman ρ with the share of errors; share of errors found in the 20 most uncertain reports |
| Q6 | Does the model follow a single change in the text? | behaviour tests | share of passed cases per kind of change |

Hypothesis, from the exploratory phase: Qwen3-4B has the highest `field_accuracy`.

Q1, Q2 and Q6 are answered for all three models; Q3, Q4 and Q5 for the model chosen in Q1.

## Data

| Set | Reports | Role | Limits |
|---|---|---|---|
| `real_dev` (`data/ground_truth`) | 4 hospital, scans (patient01, patient03, patient07, patient10) | tuning, Q0 | gold by one person |
| `synthetic_dev` | 35 | tuning, Q0 | written by GPT (15), Gemini (15) and Claude (5); five scenarios are written by both GPT and Gemini |
| `synthetic_v1` (`data/synthetic`) | 30 | tuning, only at its start and end; Q6 | repeats the same sentences, so no rule may rest on it alone; written by Claude, gold not checked by a person |
| `real_test` (`data/ground_truth`) | the other 8 hospital reports, scans | test | too few for conclusions; used in the exploratory phase, see below |
| `synthetic_test` | 60 | test, **primary** | written by GPT (30) and Gemini (30); seed 51408, plan SHA-256 `34ea8a4c4751`; checked by a program, not by a radiologist |

Tuning: 69 reports. Test: 68 reports.

**State of the sets, 2026-12-14** (SHA-256 over the names and contents of gold and text files;
`study-run` refuses a set with another checksum):

| Set | Reports | SHA-256 |
|---|---|---|
| `real_dev` | 4 | `52270b0cf5792513` |
| `synthetic_dev` | 35 | `68fe6a8cf18830f3` |
| `synthetic_v1` | 30 | `820f6455018f2274` |
| `real_test` | 8 | `2a8fe80f229fd6da` |
| `synthetic_test` | 60 | `9dda054d580704d3` |

### The test sets are closed until the freeze

- Whoever tunes does not open their texts, gold, plan, prompts or model answers. Scripts may read
  them to compute checksums and to describe the sets, and print only totals.
- They are scored once, after the freeze. Until the final scores exist, nothing is printed per
  report.
- `synthetic_test` was written before the tuning and its texts were saved unread: 48 of 60 passed
  the checks at once, 58 after one correction round, 60 after two, mostly because of wrong tags.
  Two of them (s051, s055) were seen by the session that prepared the data. The tuning is done in
  another session that has not seen them, and the scores are also given without these two.
- The exploratory phase read the errors on all 12 hospital reports, so `real_test` is not unseen
  data. The primary answer therefore rests on `synthetic_test`, the two are always scored apart as
  well, and "not used for tuning" is claimed only for the 60 synthetic reports.

### Hospital reports

All 12 are processed only by local scripts. No text, quote, gold or answer of them goes to the
repository or into the tuning session; those get numbers only. The author of the project reads the
errors on the 4 reports of `real_dev` and describes them in their own words.

### Split of `synthetic_dev`

20 reports are read for errors; for the other 15 only the scores are looked at. Both versions of a
shared scenario are in the same part. The split was drawn from the plan (seed 51408, the most even
of 20 000 draws by author, style and BI-RADS); s007 and s008 were put in the first part because
they were read while the few-shot example was written.

- **Read (20):** s001, s003, s004, s005, s007, s008, s012, s014, s015, s016, s017, s020, s026, s101,
  s104, s105, s107, s902, s905, s907
- **Check (15):** s002, s006, s009, s010, s011, s013, s018, s019, s021, s022, s023, s024, s102, s903,
  s931

### Gold

There is no second annotator, so agreement between people is not measured. An error found in the
gold of a tuning set is corrected openly: an entry in the log, a new checksum here, and all earlier
runs scored again from their saved answers.

## Reference configuration

**Prompt v8 without rules**, the same for all three models. Every later configuration is compared
with it.

| | |
|---|---|
| Models | Qwen3-4B-Instruct-2507, Bielik-4.5B-v3.0-Instruct, Gemma-3-4B-it; all Q6_K, files fixed by SHA-256 in `study/plan.py` |
| Prompt | v8 = the instructions of v6 and a new, invented few-shot example (1 example); `prompt_sha` `c647b20b89e4f79e` |
| Schema | 4, enforced as JSON schema; `schema_sha` `75fa9ab239879587` |
| Server | LM Studio, temperature 0, context 8192 |
| Rules | none |
| Input | text, without OCR (OCR only in Q4) |

The example of v8 shares no sequence of 7 words with any set; a script checked this and printed
counts only. This holds for every later example too: it is written from the tuning sets and the
gold conventions, never from the test sets.

**Baseline without a model:** the highest BI-RADS category found in the text by a regular
expression, scored as `wniosek.birads` on every set. If it matches the models there, the report
says so.

**Comparisons in Q2,** each on the same reports:

| Configuration | Models | New model run |
|---|---|---|
| prompt v8, no rules (reference) | all three | yes |
| new prompt, no rules | all three | yes |
| new prompt, new rules | all three | no, the answers of the row above |
| each new rule left out in turn | all three | no |
| old configuration (prompt v7, old rules) | Qwen3, Bielik | yes, run from `master` |

The old configuration is background, not a fair competitor: its rules were written after reading
errors on reports of `real_test`, and its few-shot example shares 7-word sequences with both test
sets. Its row in the report carries the second remark.

## Tuning

No model is trained. "Tuning" is changing the prompt and the rules, on the 69 tuning reports only.

1. **Baseline:** the reference configuration on all 69 reports, three times on `real_dev` and
   `synthetic_dev` (Q0). These scores serve to find errors, not to choose a model.
2. **Iterations:** at most **6** with new model runs, each on the 39 reports of `real_dev` and
   `synthetic_dev` with all three models. Rules are tried on saved answers; every rule tried is
   logged, also the rejected ones.
3. **End:** the final configuration once on `synthetic_v1`.

One iteration is one change. The log names the tuning report (or the gold convention) that asked
for it, and the errors of **all three** models are read, so that the prompt is not fitted to one of
them. A change is proposed in the tuning session and approved by the author of the project.

**A change is adopted when all of these hold:**

- its target (`field_accuracy`, or another metric named before the run) rises on the 39 reports, as
  the mean of the three models, by more than the noise;
- `field_accuracy` on the 15 check reports, as the mean of the three models, does not fall;
- no secondary metric of any model falls by more than its noise;
- for a rule: it is justified by a report outside `synthetic_v1`.

Noise is the range over the three runs of Q0, computed for each metric and model; for the mean of
the models, the largest of the three ranges. If the runs are identical the range is 0, so a rise
below 0.005 is never adopted.

## Freeze

When the tuning ends: a commit, the tag `extraction-study-freeze`, and `experiments/FREEZE.json`
with the `prompt_sha`; the commit, prompt version and list of rules are written here. `study-run`
does not open the test sets without that file. Afterwards only bugs in the code are fixed; the run
is then repeated and both results are reported.

| Frozen | |
|---|---|
| Commit | – |
| Prompt | – |
| Rules | – |

## Behaviour tests (Q6)

One thing is changed in a `synthetic_v1` report; the answers before and after are compared. The
expected effect follows from the change, so the test does not depend on the quality of the gold.
10 reports × 7 changes, with the frozen configuration and all three models.

| Change | Expected |
|---|---|
| left ↔ right everywhere | only the sides swap |
| another size of one lesion | only that size changes |
| another BI-RADS in the conclusion | only `wniosek.birads` and the BI-RADS that follow from it |
| „bez mikrozwapnień” ↔ „widoczne mikrozwapnienia” | only that flag changes |
| the sentence about nodes removed | no nodes of that examination |
| the USG header removed | nothing changes |
| no Polish characters, a few typos | nothing changes but the copied text |

## Metrics

- **Primary:** `field_accuracy`, the share of correct fields among all counted fields of the review
  form, summed over the reports of a set. Lesions, observations and nodes of the gold and the answer
  are paired by their quotes. In a pair, a field is counted when the gold or the answer fills it in.
  Without a pair, the fields filled in the gold (left out) or in the answer (made up) count as
  errors; fields empty there are not counted. An item found with a quote too different to pair is
  therefore counted on both sides.
- **Secondary:** `paired_accuracy`, the same share without the items that have no pair (called
  `field_accuracy` in the exploratory phase and by the `experiment` command); `zmiany_f1`,
  `wezly_f1`, `wniosek.birads`, wrong sides, seconds per report.
- **Errors by kind:** missing, spurious and wrong value, counted separately; a whole lesion,
  observation or node left out or made up is one error here and in Q5. Words outside the source
  text. Over-reporting and omission mean different work for the doctor.
- Failed answers (no valid JSON) count as errors and are reported. A failure of the server or the
  card is not an answer: that report is asked again.

## Statistics

- Paired bootstrap over reports, 10 000 resamples, percentile CI, fixed seed.
- **Q1 is the only primary comparison.** It has three pairs of models, so their CIs are at 98.3%
  (Bonferroni). Everything else is secondary: 95% CIs, without claims of significance across many
  fields.
- **Choice of the model, fixed before the test,** on `synthetic_test`: (1) the highest
  `field_accuracy`; (2) among the models not shown to be worse than that one, the fewest wrong
  sides and wrong BI-RADS; (3) then the shorter time per report.
- "No significant difference" is never written as "equal".
- A difference smaller than the noise of Q0 is not interpreted.
- What the test can show (80% power; rough: the variance comes from old answers of the three models,
  prompt v6, on the 30 reports of `synthetic_v1`, scaled by √n, and other reports may vary
  differently). The range is over the three pairs of models.

  | Reports | `field_accuracy`, 98.3% CI | `zmiany_f1`, 95% CI | `wezly_f1`, 95% CI |
  |---|---|---|---|
  | 60 | 0.05–0.08 | 0.11–0.14 | 0.12–0.21 |
  | 8 | 0.14–0.23 | 0.29–0.39 | 0.32–0.56 |

  So `real_test` describes, it does not decide.

## Order

| Phase | Steps | Done when |
|---|---|---|
| 0. Protocol | this text | accepted by the author of the project |
| 1. Tools | run records with conditions and counts per report, bootstrap, GPU protection, report script | a trial on 2 tuning reports fills the report |
| 2. Baseline | `study-run --stage baseline` | Q0 and the baseline tables exist |
| 3. Tuning | at most 6 iterations | no change left to try, or the limit reached |
| 4. Freeze | commit, tag, `FREEZE.json` | table above filled in |
| 5. Test | all models on the 68 reports, once: frozen and reference configuration, old configuration; then Q4 and Q6 | tables and figures generated from the records |
| 6. Report | data and method chapters are written before phase 5 | – |

The ten worst test reports are read only after phase 5.

**Run records.** Every number in the report comes from a run record; tables are not copied by
hand. Records (`experiments/study_runs/`) hold conditions, counts and identifiers and may be
published. Texts and answers stay in `data/eval/study/`, outside the repository.

**One computer.** All runs that are compared come from one computer, whose hardware is stored in
each record; `study-run` does not continue a run on another card. Time per report leaves out the
pauses for cooling. If a model does not fit in the memory of the card, its time is reported with
that remark.

**Still missing in the tools,** needed before phase 5: scoring with rules, the reference prompt on
the test sets after the prompt has changed, the old configuration, Q4 and Q6. Until then their
places in the report say BRAK.

## Report outline

1. Aim and questions – *Questions*
2. Related work – *Sources*
3. Data: how the synthetic reports were written, how varied the sets are – *Data*
4. System, hardware and software – *Reference configuration*
5. Method – *Metrics*, *Statistics*, *Tuning*
6. Results – the baseline on the tuning sets, then Q1–Q6, each with one table or figure
7. Error analysis – kinds of errors; ten worst test reports, with examples from synthetic ones only
8. Discussion
9. Limitations – no radiologist, test mostly written by language models, power, one quantisation
10. Appendix – prompt, schema, MI-CLEAR-LLM checklist, all runs, changes to the protocol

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
| Bose et al. 2026, arXiv:2601.03232 (method checked in the text) | scenario-first synthetic reports |
| Doremus et al. 2025, arXiv:2508.02771 (method checked in the text) | clinical text from synthetic tables |
| Tam et al. 2024, arXiv:2408.02442; Geng et al. 2025, arXiv:2501.10868 | effect of an enforced format |
| Atil et al. 2024, arXiv:2408.04667 | repeated runs at temperature 0 |
| Card et al. 2020, arXiv:2010.06595; Dror et al. 2018, doi:10.18653/v1/P18-1128 | power, choice of test |
| Schimmelpfennig et al. 2025 (CeRTS), doi:10.1016/j.jbi.2025.104900; Shrestha et al. 2026, arXiv:2603.00924 | confidence from token probabilities, calibration |
| Neveditsin et al. 2025, arXiv:2511.13523 | photographed reports, OCR against multimodal models |

## Changes to the protocol

Before acceptance, all on 2026-12-14 and before any model run of the study:

- The authors of the synthetic reports get the facts as English notes and a drawn way of writing.
  With Polish facts GPT repeated four or more words in a row in 61% of them (334/549, 81 reports),
  and 63 of the 64 accepted reports shared a sentence with another one. That trial is not used; 41
  of its test texts had been shown to the assistant.
- The 60 test reports are written before the tuning, unread, instead of after the freeze.
- The hospital reports are split into 4 for tuning and 8 for the test; prompt and rules are rebuilt
  without those 8.
- **Reference configuration: prompt v8 without rules,** instead of v7 with the old rules. v8 has
  the instructions of v6. Its few-shot example is new, because the old one shared 33 distinct 7-word
  sequences with the hospital reports (7 of the 8 test ones) and 3 with `synthetic_test`.
- A third model, Gemma 3 4B. The primary question is now which of the three is best, with CIs at
  98.3% and a rule for choosing the model.
- The `web` reports are out of the study, and with them the blind check of 8 of them. There is no
  second annotator.
- 3 identical runs instead of 5.
- The fixed list of iterations (I0–I6) is replaced by at most 6, each asked for by an error. The
  planned runs without the example and without the enforced schema are dropped.
- `synthetic_dev` is split into 20 reports to read and 15 to check.
- The optional LoRA extension is dropped: it would have scored the test sets a second time.
- The primary metric counts the fields of left out and made up lesions, observations and nodes as
  errors. Before, an answer without any lesion scored 1.000 on the gold of `synthetic_v1`. The old
  metric stays as `paired_accuracy`, and the detectable differences are computed again.
- Corrected to what the code does: `field_accuracy` is summed over the fields of a set, not averaged
  over reports, and the regular expression takes the highest BI-RADS of the whole text.
