"""The study tools without a GPU, a model or a real report."""

import json
from datetime import UTC, datetime

import pytest

from workers.extraction.schema import EkstrakcjaBadania, ExtractionResult, Provenance
from workers.extraction.structuring import postprocess
from workers.extraction.structuring.checks import check_extraction
from workers.extraction.structuring.prompting import load_few_shot
from workers.extraction.study import (
    datasets,
    freeze,
    gpu,
    quality,
    records,
    report,
    results,
    runner,
    stats,
)
from workers.extraction.study.plan import MODELS, Run, StudyError, runs

TEXT = "USG: w piersi lewej torbiel 8 mm. BI-RADS 2."
MODEL = MODELS[0]


def reading(temperature=60, left=27, reasons=0):
    return gpu.Reading(temperature, left, 40.0, 2000, 90, 4000, 2000, reasons)


def answer(key="a", status="ok", error=None, birads="2"):
    data = EkstrakcjaBadania.model_validate({"modalnosci": ["usg"], "wniosek": {"birads": birads}})
    return ExtractionResult(
        source=key,
        status=status,
        data=data if status == "ok" else None,
        error=error,
        text=TEXT,
        provenance=Provenance(llm_provider="x", llm_model="x", prompt_version="v6"),
        attempts=1,
        llm_seconds=2.0,
        created_at=datetime.now(UTC),
    )


def dataset(*keys):
    gold = EkstrakcjaBadania.model_validate({"modalnosci": ["usg"], "wniosek": {"birads": "2"}})
    return datasets.Dataset(
        "synthetic_dev", dict.fromkeys(keys, gold), dict.fromkeys(keys, TEXT), ""
    )


class Server:
    def __init__(self):
        self.loads = self.unloads = 0

    def load(self, model, offload):
        self.loads += 1

    def unload(self):
        self.unloads += 1

    def start(self):
        pass


class Llm:
    def __init__(self, alive=True):
        self.alive = alive

    def complete(self, messages):
        if not self.alive:
            raise OSError


class Extractor:
    """Returns the prepared results one after another."""

    def __init__(self, *answers, alive=True):
        self.answers, self.llm, self.asked = list(answers), Llm(alive), 0

    def extract_text(self, text, *, source):
        self.asked += 1
        result = self.answers.pop(0)
        return result() if callable(result) else result


def guard(tmp_path, *readings, stop=lambda: None):
    """The last reading stays; time spent waiting is collected instead of slept."""
    left = list(readings)
    waited = []
    made = gpu.Guard(
        gpu.Limits.of(reading()),
        tmp_path / "gpu.csv",
        stop,
        reader=lambda: left.pop(0) if len(left) > 1 else left[0],
        sleep=waited.append,
        say=lambda text: None,
    )
    made.waited = waited
    return made


def asker(tmp_path, extractor, watch=None):
    server = Server()
    marks = runner.CrashMark(tmp_path)
    made = runner.Asker(
        MODEL, 1.0, server, watch or guard(tmp_path, reading()), marks, extractor=extractor
    )
    return made, server


# ---- GPU -----------------------------------------------------------------------------------------


def test_limits_count_down_from_the_slowdown_temperature():
    assert gpu.Limits.of(reading(66, 21)) == gpu.Limits(75, 68, 86)
    assert gpu.Limits.of(reading(40, 50)) == gpu.Limits(78, 71, 89)  # a card that slows at 90
    assert gpu.Limits.of(reading(40, None)) == gpu.Limits(75, 68, 86)


def test_limits_in_the_wrong_order_are_refused():
    with pytest.raises(StudyError):
        gpu.Limits.of(reading(), cool_at=90)


def test_parse_drops_impossible_power():
    line = "66, 21, 588.21, 45.00, 210, 5, 86, 5835, 0x0000000000000004"
    found = gpu.parse(line)
    assert (found.temperature, found.left, found.power, found.reasons) == (66, 21, None, 4)
    assert gpu.parse("70, [N/A], 40.0, [N/A], 210, 5, 86, 5835, 0x0").left is None
    assert gpu.parse("Unable to determine the device handle") is None


def test_waits_until_the_card_is_cool(tmp_path):
    g = guard(tmp_path, reading(80), reading(74), reading(70), reading(68))
    g.cool_down()
    assert g.waited == [5, 5, 5]


def test_no_wait_below_the_limit(tmp_path):
    g = guard(tmp_path, reading(74))
    g.cool_down()
    assert g.waited == []


def test_a_card_that_stays_hot_ends_the_run(tmp_path):
    g = guard(tmp_path, reading(80))
    with pytest.raises(StudyError, match="nie ostygła"):
        g.cool_down()
    assert sum(g.waited) == gpu.MAX_COOLING


def test_goes_on_when_an_idle_card_gets_no_cooler(tmp_path):
    g = guard(tmp_path, reading(80), reading(70))
    g.cool_down()
    assert sum(g.waited) == gpu.PLATEAU + 5


def test_no_temperature_ends_the_run(tmp_path):
    with pytest.raises(StudyError, match="temperatury"):
        guard(tmp_path, None).cool_down()


@pytest.mark.parametrize("hot", [reading(86), reading(70, reasons=gpu.HW_THERMAL)])
def test_overheating_stops_the_answer_once(tmp_path, hot):
    stops = []
    g = guard(tmp_path, hot, stop=lambda: stops.append(1))
    g.check(hot)
    assert not stops  # idle: nothing to stop
    g.begin("qwen/a")
    g.check(hot)
    g.check(hot)
    assert g.aborted.is_set() and stops == [1]


def test_lost_readings_stop_the_answer(tmp_path):
    stops = []
    g = guard(tmp_path, None, stop=lambda: stops.append(1))
    g.begin("qwen/a")
    for _ in range(5):
        g.check(None)
    assert stops == [1]


# ---- asking --------------------------------------------------------------------------------------


def test_overheated_answer_is_repeated_after_cooling(tmp_path):
    watch = guard(tmp_path, reading(80), reading(60))

    def overheats():
        watch.check(reading(88))
        return answer(status="error", error="LLM: connection lost")

    a, server = asker(tmp_path, Extractor(overheats, answer()), watch)
    result, about = a.ask("a", TEXT)
    assert result.status == "ok"
    assert (about["heat_retries"], about["restarts"], server.loads) == (1, 0, 1)


def test_server_failure_is_repeated_and_not_counted_as_an_answer(tmp_path):
    a, server = asker(tmp_path, Extractor(answer(status="error", error="LLM: HTTP 500"), answer()))
    result, about = a.ask("a", TEXT)
    assert (result.status, about["restarts"], server.loads) == ("ok", 1, 1)


def test_dead_server_ends_the_run(tmp_path):
    broken = [answer(status="error", error="LLM: HTTP 500")] * 2
    a, _ = asker(tmp_path, Extractor(*broken, alive=False))
    with pytest.raises(StudyError, match="Serwer"):
        a.ask("a", TEXT)


def test_a_report_the_model_cannot_finish_is_its_own_error(tmp_path):
    broken = [answer(status="error", error="LLM: no answer within 600s")] * 2
    a, _ = asker(tmp_path, Extractor(*broken, alive=True))
    assert a.ask("a", TEXT)[0].status == "error"


def test_an_unreadable_answer_is_not_repeated(tmp_path):
    extractor = Extractor(answer(status="error", error="Parsing: not JSON"))
    a, _ = asker(tmp_path, extractor)
    assert a.ask("a", TEXT)[0].status == "error"
    assert extractor.asked == 1


def common(card="RTX"):
    return {"hardware": {"gpu": card}, "offload": 1.0, "engine": "e", "limits": {}}


def test_an_interrupted_run_goes_on_after_a_cut_off_line(tmp_path):
    paths = runner.Paths(tmp_path, tmp_path / "runs", tmp_path / "report")
    run = Run(MODEL, "synthetic_dev", 1)
    data = dataset("a", "b")
    cut = answer("b").model_dump_json()[:50]
    (tmp_path / f"{run.name}.jsonl").write_text(answer("a").model_dump_json() + "\n" + cut)
    extractor = Extractor(answer("b"))
    a, _ = asker(tmp_path, extractor)
    runner._make(run, data, common(), a, paths)
    assert extractor.asked == 1
    assert runner.answers(run, paths).keys() == {"a", "b"}


def test_a_run_does_not_go_on_on_another_card(tmp_path):
    paths = runner.Paths(tmp_path, tmp_path / "runs", tmp_path / "report")
    run = Run(MODEL, "synthetic_dev", 1)
    first, _ = asker(tmp_path, Extractor(answer("a")))
    runner._make(run, dataset("a"), common(), first, paths)
    second, _ = asker(tmp_path, Extractor(answer("b")))
    with pytest.raises(StudyError, match="gpu"):
        runner._make(run, dataset("a", "b"), common("5090"), second, paths)


def test_two_crashes_on_a_model_stop_the_study(tmp_path):
    runner.CrashMark(tmp_path).begin(MODEL)
    runner.CrashMark(tmp_path).begin(MODEL)
    with pytest.raises(StudyError, match="2 razy"):
        runner.CrashMark(tmp_path)
    runner.CrashMark(tmp_path, ignore=True)
    runner.CrashMark(tmp_path)


def test_a_clean_end_is_not_a_crash(tmp_path):
    for _ in range(3):
        mark = runner.CrashMark(tmp_path)
        mark.begin(MODEL)
        mark.clear()


# ---- the test set --------------------------------------------------------------------------------


def test_test_set_is_closed_before_the_freeze(tmp_path, monkeypatch):
    frozen = tmp_path / "FREEZE.json"
    monkeypatch.setattr(freeze, "FREEZE_FILE", frozen)
    with pytest.raises(StudyError, match="--final"):
        runner.require_freeze(False)
    with pytest.raises(StudyError, match="zamknięty"):
        runner.require_freeze(True)
    frozen.write_text('{"prompt_sha": "other"}')
    with pytest.raises(StudyError, match="Prompt"):
        runner.require_freeze(True)
    frozen.write_text(json.dumps({"prompt_sha": runner.prompt_sha(), "rules_sha": "other"}))
    with pytest.raises(StudyError, match="reguł"):
        runner.require_freeze(True)


def test_freeze_is_written_once_from_a_clean_commit(tmp_path, monkeypatch):
    monkeypatch.setattr(freeze, "FREEZE_FILE", tmp_path / "FREEZE.json")
    state = {"git_commit": "abc", "git_dirty": True}
    monkeypatch.setattr(freeze, "git_state", lambda: state)
    with pytest.raises(StudyError, match="zacommituj"):
        freeze.write([])
    state["git_dirty"] = False
    with pytest.raises(StudyError, match="Nie ma reguł"):
        freeze.write(["nieznana"])
    assert "jednostki" not in freeze.write(["jednostki"])["rules"]
    runner.require_freeze(True)
    with pytest.raises(StudyError, match="już istnieje"):
        freeze.write([])


def test_the_reference_is_prompt_v8():
    found = runner._prompt_identity("v8")
    assert found == {"prompt_version": "v8", "prompt_sha": "c647b20b89e4f79e"}


def test_the_final_stage_asks_both_prompts_about_the_same_reports():
    final = runs("final")
    by_prompt = {p: {(r.model.key, r.dataset) for r in final if r.prompt == p} for p in
                 ("current", "v8")}  # fmt: skip
    assert by_prompt["current"] == by_prompt["v8"]
    assert len({r.name for r in final}) == len(final) == 12


def test_baseline_never_touches_the_test_set():
    assert {r.dataset for r in runs("baseline")} == {"real_dev", "synthetic_dev", "synthetic_v1"}


# ---- records -------------------------------------------------------------------------------------


def test_a_record_holds_no_text(tmp_path):
    paths = runner.Paths(tmp_path, tmp_path / "runs", tmp_path / "report")
    run = Run(MODEL, "synthetic_dev", 1)
    a, _ = asker(tmp_path, Extractor(answer("a")))
    runner._make(run, dataset("a"), common(), a, paths)
    records.save(run, dataset("a"), paths, trial=False)
    text = (tmp_path / "runs" / f"{run.name}.json").read_text(encoding="utf-8")
    assert "torbiel" not in text
    assert json.loads(text)["documents"]["a"]["birads"] == [1, 1]


def test_rules_are_scored_next_to_the_answers_as_they_are(tmp_path):
    paths = runner.Paths(tmp_path, tmp_path / "runs", tmp_path / "report")
    run = Run(MODEL, "synthetic_dev", 1)
    a, _ = asker(tmp_path, Extractor(answer("a", birads="3")))
    runner._make(run, dataset("a"), common(), a, paths)
    records.save(run, dataset("a"), paths, trial=False, rules=("birads_wniosku", "badania"))
    raw, ruled = (json.loads((tmp_path / "runs" / f"{run.name}{s}.json").read_text("utf-8"))
                  for s in ("", "__reguly"))  # fmt: skip
    assert (raw["rules"], raw["documents"]["a"]["birads"]) == ([], [0, 1])
    assert ruled["documents"]["a"]["birads"] == [1, 1]
    assert ruled["without"]["birads_wniosku"]["a"]["wrong"] == 1
    assert ruled["without"]["badania"]["a"]["wrong"] == 0


def test_rescoring_needs_no_model_and_skips_unfinished_runs(tmp_path, monkeypatch):
    paths = runner.Paths(tmp_path, tmp_path / "runs", tmp_path / "report")
    whole, part = Run(MODEL, "synthetic_dev", 1), Run(MODEL, "synthetic_dev", 2)
    for run, keys in ((whole, "ab"), (part, "a")):
        a, _ = asker(tmp_path, Extractor(*map(answer, keys)))
        runner._make(run, dataset(*keys), common(), a, paths)
    monkeypatch.setattr(datasets, "load", lambda name, root: dataset("a", "b"))
    assert runner.rescore(tmp_path, paths) == 1
    assert [p.name for p in (tmp_path / "runs").iterdir()] == [f"{whole.name}.json"]


def record(model, dataset, documents, prompt="current", rules=(), **more):
    return {"model": model, "dataset": dataset, "repeat": 1, "prompt": prompt,
            "rules": list(rules), "documents": documents,
            "identity": {"prompt_version": "v9"}, **more}  # fmt: skip


def test_every_rule_is_described_for_the_report():
    assert results.RULE_TEXT.keys() == postprocess.RULES.keys()


def test_effect_of_prompt_and_rules():
    made = []
    for m in MODELS:
        made.append(record(m.key, "synthetic_test", group(4), "v8"))
        made.append(record(m.key, "synthetic_test", group(6)))
    without = {"jednostki": group(7)}
    ruled = [record(m.key, "synthetic_test", group(8), rules=["jednostki"], without=without)
             for m in MODELS]  # fmt: skip
    found = results.Results()
    results._prompt_and_rules(found, made, ruled, "qwen")
    texts = [found.values[f"Q2.syn.qwen.{k}"].value for k in ("v8", "prompt", "final")]
    assert texts == pytest.approx([0.4, 0.6, 0.8])
    assert found.values["Q2.syn.wybrany.reguly.diff"].value == pytest.approx(0.2)
    assert found.tables["T3"].rows[0][1].startswith("0,100")
    assert found.sentences["Q2"] == "Reguły zwiększyły dokładność wszystkich trzech modeli."


@pytest.mark.parametrize(
    "text, expected",
    [
        ("BI-RADS 2", "2"),
        ("birads: 4A.", "4a"),
        ("BIRADS kat. 4 b", "4b"),
        ("BI-RADS 4A po lewej, torbiel BI-RADS 2.", "4a"),
        ("bez kategorii", None),
    ],
)
def test_regex_birads(text, expected):
    assert records.regex_birads(text) == expected


# ---- statistics ----------------------------------------------------------------------------------


def counts(correct, wrong=0, seconds=1.0, sides=0, uncertainty=0.0):
    return {
        "ok": True, "correct": correct, "wrong": wrong, "missed": 0, "spurious": 0,
        "unpaired": [0, 0], "zmiany": [1, 1, 1], "obserwacje": [1, 1, 1], "wezly": [0, 0, 0],
        "birads": [1, 1], "birads_regex": [1, 1],
        "foreign_words": [0, 5], "seconds": seconds, "side_errors": sides,
        "uncertainty": uncertainty, "error_rate": wrong / (correct + wrong),
    }  # fmt: skip


def test_bootstrap_on_known_values():
    even = {str(i): counts(9, 1) for i in range(20)}
    e = stats.estimate(even, "field_accuracy")
    assert (e.value, e.low, e.high, e.n) == pytest.approx((0.9, 0.9, 0.9, 20))
    mixed = {str(i): counts(10 if i % 2 else 0, 0 if i % 2 else 10) for i in range(100)}
    e = stats.estimate(mixed, "field_accuracy")
    assert e.value == 0.5
    assert (e.low, e.high) == pytest.approx((0.4, 0.6), abs=0.02)  # 0.5 ± 1.96 * 0.05


def test_difference_is_paired():
    a = {str(i): counts(i % 10 + 1, 10 - i % 10) for i in range(40)}
    b = {k: {**d, "correct": d["correct"] - 1, "wrong": d["wrong"] + 1} for k, d in a.items()}
    e = stats.difference(a, dict(reversed(b.items())), "field_accuracy")
    assert (e.low, e.value, e.high) == pytest.approx((1 / 11,) * 3)
    assert e.clear == 1
    with pytest.raises(StudyError):
        stats.difference(a, {"0": b["0"]}, "field_accuracy")


def test_the_few_shot_example_follows_its_own_text():
    for text, answer in load_few_shot():
        assert check_extraction(EkstrakcjaBadania.model_validate_json(answer), text) == []


def test_a_missed_lesion_is_an_error():
    document = {**counts(9, 1), "zmiany": [3, 2, 1]}  # 2 missed, 1 made up
    assert stats.errors(document) == {"missed": 2, "spurious": 1, "wrong": 1}


def test_fields_of_unpaired_items_lower_only_the_primary_metric():
    documents = {str(i): {**counts(9, 1), "unpaired": [6, 4]} for i in range(5)}
    assert stats.estimate(documents, "field_accuracy").value == pytest.approx(9 / 20)
    assert stats.estimate(documents, "paired_accuracy").value == pytest.approx(9 / 10)


LESION = {
    "id": 1,
    "strona": "lewa",  # 1
    "birads": "2",  # 2
    "obserwacje": [
        {
            "modalnosc": "usg",
            "typ": "torbiel",  # 3
            "naciek_skory": False,  # 4: a denial is a filled field
            "wymiary": {"wartosci": [8], "jednostka": "mm", "kwalifikator": "dokładny"},  # 5-8
            "cytat": "torbiel 8 mm",
        }
    ],
}
NODE = {"modalnosc": "usg", "strona": "lewa", "okolica": "dół pachowy", "cytat": "węzeł"}


def with_items(**items):
    base = {"modalnosci": ["usg"], "wniosek": {"birads": "2"}}
    return EkstrakcjaBadania.model_validate(base | items)


def scored(gold, predicted, status="ok"):
    data = datasets.Dataset("synthetic_dev", {"a": gold}, {"a": TEXT}, "")
    result = answer(status=status).model_copy(
        update={"data": predicted if status == "ok" else None}
    )
    document = records.counts(data, "a", result)
    both = (stats.estimate({"a": document}, m).value for m in ("field_accuracy", "paired_accuracy"))
    return document["unpaired"], *both


def test_left_out_and_made_up_items_count_by_their_filled_fields():
    full, empty = with_items(zmiany=[LESION], wezly=[NODE]), with_items()
    assert scored(full, full) == ([0, 0], 1, 1)
    # 8 fields of the lesion and 2 of the node; 2 fields outside them are right
    assert scored(full, empty) == ([10, 0], pytest.approx(2 / 12), 1)
    assert scored(empty, full) == ([0, 10], pytest.approx(2 / 12), 1)


def test_a_left_out_observation_of_a_found_lesion_counts():
    mmg = {"modalnosc": "mammografia", "ksztalt": "owalny", "cytat": "cień owalny"}
    two = {**LESION, "obserwacje": [*LESION["obserwacje"], mmg]}
    unpaired, primary, paired = scored(with_items(zmiany=[two]), with_items(zmiany=[LESION]))
    assert (unpaired, primary, paired) == ([1, 0], pytest.approx(10 / 11), 1)


def test_a_failed_answer_misses_the_fields_of_every_item():
    unpaired, primary, _ = scored(with_items(zmiany=[LESION], wezly=[NODE]), None, "error")
    assert (unpaired, primary) == ([10, 0], 0)


def test_errors_found_follows_the_uncertainty():
    documents = {"a": counts(5, 5, uncertainty=0.9), "b": counts(9, 1, uncertainty=0.1)}
    assert stats.errors_found(documents, 1) == pytest.approx(5 / 6)


def group(correct, **more):
    return {str(i): counts(correct, 10 - correct, **more) for i in range(30)}


def test_choice_of_the_model():
    chosen, text = results.choose({"qwen": group(9), "bielik": group(8), "gemma": group(7)})
    assert chosen == "qwen" and text.startswith("Najdokładniejszy był Qwen3-4B.")
    # equally accurate: fewer wrong sides first, then time
    chosen, text = results.choose(
        {"qwen": group(9, sides=1), "bielik": group(9, seconds=3.0), "gemma": group(9)}
    )
    assert chosen == "gemma" and text.startswith("Nie wykazaliśmy")
    chosen, text = results.choose({"qwen": group(9), "bielik": group(9), "gemma": group(7)})
    assert text.startswith("Gemma 3 4B był mniej dokładny") and chosen != "gemma"


# ---- sets and report -----------------------------------------------------------------------------


def test_quality_measures():
    same = [["guz", "w", "piersi", "lewej", "widoczny"]] * 2
    assert quality.similarities(same) == pytest.approx([1.0])
    assert quality.distinct(same) == 0.5
    assert quality.entropy(quality.Counter({str(i): 3 for i in range(10)})) == pytest.approx(1)


def test_fill_keeps_the_text_and_marks_what_is_missing():
    found = results.Results()
    found.values["Q1.a"] = results.Value("0,900")
    found.tables["T1"] = results.Table(["x"], [["1"]])
    found.sentences["Q1"] = "Zdanie."
    text, missing = report.fill(
        "✍ *mój tekst* {{Q1.a}} {{Q1.b}} {{zdanie: Q1}}\n{{TABELA T1: opis}} {{WYKRES W1: x}}",
        found,
    )
    assert text == "✍ *mój tekst* 0,900 **BRAK** Zdanie.\n| x |\n| --- |\n| 1 | **BRAK**"
    assert missing == ["Q1.b", "WYKRES W1: x"]


def test_fill_refuses_an_unknown_mark():
    with pytest.raises(StudyError):
        report.fill("{{TABLICA T1}}", results.Results())
