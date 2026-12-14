import random
import re
from collections import Counter

import pytest

from workers.extraction.datagen.authoring import (
    _parts,
    as_in_text,
    assemble,
    copied_words,
    parse_answers,
    prompt,
    retype,
    similar_sentences,
    write_prompts,
)
from workers.extraction.datagen.dataset import build, create
from workers.extraction.datagen.notes import ENGLISH, english
from workers.extraction.datagen.scenarios import CATEGORIES, Fact, Scenario, Style, place, plan
from workers.extraction.errors import EvaluationDataError
from workers.extraction.schema import EkstrakcjaBadania, Strona

ANSWER = """\
### s001
USG.
[Z1U]Pierś lewa, godz. 2: owalna torbiel prosta 12 x 8 mm, gładko odgraniczona, bezechowa.[/Z1U]
[W1]Torbiel prosta piersi lewej. BI-RADS 2.[/W1]
---
Z1U typ = torbiel prosta
W1 tekst = Torbiel prosta piersi lewej
"""


def scenario(**changes) -> Scenario:
    observation = {
        "modalnosc": "usg",
        "godzina": "2",
        "wymiary": {"wartosci": [12, 8], "jednostka": "mm", "kwalifikator": "dokładny"},
        "ksztalt": "owalny",
        "brzeg": "obwiedziony",
        "echogenicznosc": "bezechowa",
        "jednorodnosc": None,
        "cytat": "",
    }
    return Scenario(
        **{
            "id": "s001",
            "style": Style.BRIEF,
            "category": "2",
            "split": "dev",
            "author": "A",
            "facts": [
                Fact(
                    id="Z1U",
                    part="usg",
                    say="torbiel prosta, pierś lewa; godzina 2; wymiar 12 x 8 mm; kształt owalny; "
                    "brzeg obwiedziony; echogeniczność bezechowa",
                    targets=["zmiany.0.obserwacje.0"],
                    copied=["typ"],
                    quoted=True,
                ),
                Fact(
                    id="W1",
                    part="wniosek",
                    say="torbiel prosta w piersi lewej; BI-RADS 2; bez zalecenia",
                    targets=["wniosek"],
                    copied=["tekst"],
                ),
            ],
            "gold": {
                "modalnosci": ["usg"],
                "zmiany": [{"id": 1, "strona": "lewa", "birads": "2", "obserwacje": [observation]}],
                "wniosek": {"birads": "2"},
            },
            **changes,
        }
    )


def problems(answer: str) -> list[str]:
    return assemble(scenario(), *parse_answers(answer)["s001"]).problems


# ---- plan ----------------------------------------------------------------------------------------


def test_plan_is_the_same_for_the_same_seed():
    # Act
    first, second, other = plan(40, seed=3), plan(40, seed=3), plan(40, seed=4)

    # Assert
    assert first == second
    assert first != other


def test_plan_keeps_the_quotas_and_balances_the_authors():
    # Act
    scenarios = plan(100, seed=1)

    # Assert
    assert Counter(s.category for s in scenarios) == CATEGORIES
    assert set(Counter(s.style for s in scenarios).values()) == {20}
    assert Counter((s.split, s.author) for s in scenarios) == {
        ("dev", "A"): 20,
        ("dev", "B"): 20,
        ("test", "A"): 30,
        ("test", "B"): 30,
    }
    assert all(s.split == "dev" for s in scenarios if s.pilot)


@pytest.mark.parametrize("seed", range(5))
def test_planned_gold_is_valid_and_consistent(seed):
    for s in plan(100, seed):
        # Act
        gold = EkstrakcjaBadania.model_validate(s.gold)

        # Assert
        assert len({f.id for f in s.facts}) == len(s.facts)
        for lesion in gold.zmiany:
            assert getattr(gold.piersi, lesion.strona).zmiany_ogniskowe is True
            assert (len(lesion.obserwacje) > 1) == (lesion.polaczenie_obserwacji is not None)
        if gold.wniosek.birads:
            assert gold.wniosek.birads == s.category


def test_outer_quadrant_is_on_opposite_hours_of_the_two_breasts():
    assert place(Strona.PRAWA, 10) == place(Strona.LEWA, 2) == "kwadrant górno-zewnętrzny"
    assert place(Strona.PRAWA, 12) == place(Strona.LEWA, 12) == "granica kwadrantów górnych"


# ---- answers -------------------------------------------------------------------------------------


def test_prompt_file_holds_reports_of_one_split(tmp_path):
    scenarios = plan(100, seed=1)
    files = [p.read_text(encoding="utf-8") for p in write_prompts(scenarios, tmp_path)]
    splits = [{s.split for s in scenarios if f"### {s.id}" in text} for text in files]
    assert all(len(found) == 1 for found in splits)
    assert all(sum(f"### {s.id}" in text for text in files) == 1 for s in scenarios)


@pytest.mark.parametrize("seed", range(5))
def test_notes_for_the_author_have_no_polish_left(seed):
    known = set(re.findall(r"[A-Za-z]+", " ".join(ENGLISH.values()))) | {"x", "mm", "cm"}
    for s in plan(100, seed):
        for fact in s.facts:
            note = re.sub(r"BI-RADS \d\w?", "", english(fact.say))
            assert set(re.findall(r"[^\W\d_]+", note)) <= known, note


def test_rejected_report_is_asked_for_again_and_replaced(tmp_path):
    # Arrange
    create(tmp_path, count=100, seed=1)
    first = next(s for s in plan(100, seed=1) if s.author == "A")
    (tmp_path / "answers" / "A-01.md").write_text(f"### {first.id}\nnic\n", encoding="utf-8")

    # Act
    summary = build(tmp_path, real=tmp_path / "none")

    # Assert
    assert list(summary["rejected"]) == [first.id]
    retry = (tmp_path / "prompts" / "A-retry1-1.md").read_text(encoding="utf-8")
    assert f"### {first.id}" in retry
    assert "Poprzednia wersja odrzucona" in retry

    # Act: the second version is no better
    (tmp_path / "answers" / "A-retry1-1.md").write_text(f"### {first.id}\nnic\n", encoding="utf-8")
    build(tmp_path, real=tmp_path / "none")

    # Assert: a new round, the answered prompt stays
    names = {p.name for p in (tmp_path / "prompts").glob("*-retry*.md")}
    assert names == {"A-retry1-1.md", "A-retry2-1.md"}


def test_prompt_names_facts_and_words_to_copy():
    # Act
    text = prompt([scenario()])

    # Assert
    assert "- Z1U: simple cyst, left breast; clock position 2; size 12 x 8 mm" in text
    assert "(przepisz: typ)" in text


def test_answer_fills_the_gold():
    # Act
    report = assemble(scenario(), *parse_answers(ANSWER)["s001"])

    # Assert
    observation = report.gold.zmiany[0].obserwacje[0]
    assert report.problems == []
    assert "[" not in report.text
    assert observation.typ == "torbiel prosta"
    assert observation.cytat in report.text
    assert report.gold.wniosek.tekst == "Torbiel prosta piersi lewej"


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        ("12 x 8", "12 x 9", "numbers"),
        ("owalna", "okrągła", "ksztalt"),
        ("gładko odgraniczona", "nieostro odgraniczona", "brzeg"),
        (", bezechowa", "", "echogenicznosc"),
        ("BI-RADS 2", "BI-RADS 3", "BI-RADS"),
        ("lewa", "prawa", "side"),
        ("USG.", "USG z 3 marca.", "outside"),
        ("[W1]", "", "missing"),
        ("typ = torbiel prosta", "typ = cysta", "verbatim"),
        ("Z1U typ = torbiel prosta\n", "", "no „typ”"),
    ],
)
def test_answer_that_differs_from_the_scenario_is_rejected(old, new, problem):
    # Act
    found = problems(ANSWER.replace(old, new, 1))

    # Assert
    assert any(problem in p for p in found), found


def test_typing_errors_leave_marks_numbers_and_copied_words():
    # Arrange
    marked = "[Z1U]W piersi lewej widoczna torbiel prosta o wymiarach 12 x 8 mm, BI-RADS 2.[/Z1U]"

    # Act
    result = retype(marked, ["torbiel prosta"], random.Random(0), rate=1)

    # Assert
    assert result != marked
    for kept in ("[Z1U]", "[/Z1U]", "torbiel prosta", "12 x 8 mm", "BI-RADS 2"):
        assert kept in result


@pytest.mark.parametrize(
    ("value", "fragment", "expected"),
    [
        ("kwadrant górno-zewnętrzny", "w kwadrancie górno-zewnętrznym, 5 mm", None),
        ("lita zmiana", "widoczna litą zmianę o wymiarze 5 mm", "litą zmianę"),
        (
            "kwadrant górno-zewnętrzny",
            "w kwadrancie górno-wewnętrznym",
            "kwadrant górno-zewnętrzny",
        ),
        ("struktura jednorodna", "o strukturze niejednorodnej", "struktura jednorodna"),
    ],
)
def test_listed_words_take_the_form_of_the_text(value, fragment, expected):
    assert as_in_text(value, fragment) == (expected or "kwadrancie górno-zewnętrznym")


def test_fact_marked_sentence_by_sentence_is_one_fact():
    answer = ANSWER.replace(
        " piersi lewej. BI-RADS 2.[/W1]", " piersi lewej.[/W1] [W1]BI-RADS 2.[/W1]"
    )
    report = assemble(scenario(), *parse_answers(answer)["s001"])
    assert report.problems == []
    assert "Torbiel prosta piersi lewej. BI-RADS 2." in report.text


def test_conclusion_closed_before_the_category_is_extended():
    answer = ANSWER.replace(" piersi lewej. BI-RADS 2.[/W1]", " piersi lewej.[/W1]\nBI-RADS 2.")
    assert assemble(scenario(), *parse_answers(answer)["s001"]).problems == []


@pytest.mark.parametrize("words", ["ostre granice", "o ostrych granicach", "ostry zarys"])
def test_sharp_margin_is_found_in_any_form(words):
    answer = ANSWER.replace("gładko odgraniczona", words)
    assert assemble(scenario(), *parse_answers(answer)["s001"]).problems == []


def test_unsharp_margin_is_not_taken_for_a_sharp_one():
    answer = ANSWER.replace("gładko odgraniczona", "nieostre granice")
    assert assemble(scenario(), *parse_answers(answer)["s001"]).problems != []


def test_location_leaves_out_the_clock_and_distances():
    value = "w kwadrancie górnym zewnętrznym na godz. 11, 8 cm od brodawki"
    assert _parts("lokalizacje", value) == ["w kwadrancie górnym zewnętrznym"]


def test_copied_words_counts_the_longest_run():
    say = "zmiana o typowym wyglądzie raka, pierś lewa; godzina 4"
    assert copied_words(say, "Zmiana o typowym wyglądzie raka w piersi lewej") == 5
    assert copied_words(say, "Guz piersi lewej, na godzinie 4, o cechach raka") == 1


def test_similar_sentence_is_found_whatever_the_case():
    # Arrange
    real = ["W piersi lewej na godzinie drugiej owalna torbiel prosta."]

    # Act
    close = similar_sentences("w piersi lewej na godzinie drugiej owalna torbiel.", real, 0.85)
    far = similar_sentences("Skóra obu piersi ma zupełnie prawidłową grubość i zarys.", real, 0.85)

    # Assert
    assert len(close) == 1
    assert far == []


# ---- files ---------------------------------------------------------------------------------------


def test_build_writes_nothing_for_unanswered_or_wrong_reports(tmp_path):
    # Arrange
    prompts = create(tmp_path / "set", count=20, seed=1)
    answers = tmp_path / "set" / "answers" / "A-01.md"
    answers.write_text("### s001\nUSG.\n---\n", encoding="utf-8")

    # Act
    summary = build(tmp_path / "set", real=tmp_path)

    # Assert
    assert prompts
    assert (summary["written"], summary["unanswered"]) == (0, 19)
    assert list(summary["rejected"]) == ["s001"]
    assert not list((tmp_path / "set").glob("*/text/*.txt"))


def test_plan_is_not_replaced(tmp_path):
    # Arrange
    create(tmp_path, count=20, seed=1)

    # Act & Assert
    with pytest.raises(EvaluationDataError):
        create(tmp_path, count=20, seed=2)


def test_ultrasound_confirms_pathological_nodes_of_mammography():
    confirmed = 0
    for s in plan(300, seed=3):
        found = {w["modalnosc"]: w for w in s.gold["wezly"] if w["patologiczne"]}
        if "mammografia" not in found or not any(f.part == "usg" for f in s.facts):
            continue
        mmg, usg = found["mammografia"], found["usg"]
        assert usg["strona"] == mmg["strona"]
        assert abs(usg["wymiary"]["wartosci"][0] - mmg["wymiary"]["wartosci"][0]) <= 2
        assert mmg["liczba"] == "pojedynczy" or usg["liczba"] == "mnogie"
        confirmed += 1
    assert confirmed > 5
