"""The rules on invented sentences; no text of a data set is repeated here."""

import pytest

from workers.extraction.schema import EkstrakcjaBadania, Modalnosc, Strona
from workers.extraction.structuring.postprocess import RULES, apply_rules
from workers.extraction.structuring.prompting import load_few_shot
from workers.extraction.structuring.report_text import is_normal, read_report, side_of

BOTH = """Opis badania:
+ usg
W lewej piersi guzek 12 mm.
Doły pachowe bez odchyleń.

W badaniu usg:
Lewa pierś, godz 3 - guzek hipoechogeniczny 11 mm.
Doły pachowe bez odchyleń.

R. Guzek piersi lewej - BIRADS 4A - biopsja."""


def extraction(**fields):
    return EkstrakcjaBadania.model_validate({"modalnosci": ["mammografia"], **fields})


def observation(cytat, modalnosc="mammografia", **fields):
    return {"modalnosc": modalnosc, "cytat": cytat, **fields}


def lesion(*observations, strona="lewa", **fields):
    return {"id": 1, "strona": strona, "obserwacje": list(observations), **fields}


def node(cytat, strona="lewa", modalnosc="mammografia", **fields):
    return {
        "modalnosc": modalnosc,
        "strona": strona,
        "okolica": "pachowe",
        "patologiczne": False,
        "cytat": cytat,
        **fields,
    }


def run(name, data, text):
    return apply_rules(data, text, (name,))


def test_every_rule_leaves_the_few_shot_answers_as_they_are():
    # The examples follow the gold conventions, so no rule may change them.
    for text, output in load_few_shot():
        data = EkstrakcjaBadania.model_validate_json(output)
        for name in RULES:
            assert run(name, data, text) == data, name


def test_a_rule_does_not_change_its_input():
    data = extraction()
    run("birads_wniosku", data, BOTH)
    assert data.wniosek.birads is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (BOTH, {"mammografia", "usg"}),
        ("W lewej piersi torbiel bezechowa 8 mm.", {"usg"}),
        ("W lewej piersi guzek 8 mm.", {"mammografia"}),
        ("USG piersi.\nTorbiel 8 mm.\nWniosek: wskazana mammografia.", {"usg"}),
        ("Guzek 8 mm.\nWniosek: do oceny\nUSG kontrolne", {"mammografia"}),
    ],
)
def test_examinations_follow_from_the_headers(text, expected):
    assert {m.value for m in read_report(text).modalities} == expected


def test_observation_gets_the_examination_of_its_quote():
    quote = "Lewa pierś, godz 3 - guzek hipoechogeniczny 11 mm."
    found = run("badania", extraction(zmiany=[lesion(observation(quote))]), BOTH)
    assert found.modalnosci == [Modalnosc.MAMMOGRAFIA, Modalnosc.USG]
    assert found.zmiany[0].obserwacje[0].modalnosc == Modalnosc.USG


@pytest.mark.parametrize(
    ("sentence", "side"),
    [
        ("Doły pachowe wolne.", Strona.OBUSTRONNIE),
        ("Węzły w lewym dole pachowym powiększone.", Strona.LEWA),
        ("Węzły prawej pachy prawidłowe.", Strona.PRAWA),
        ("Węzły pachowe prawidłowe.", Strona.OBUSTRONNIE),  # "prawidłowe" is not "prawe"
        ("Dół pachowy wolny.", None),
        ("Lewa pacha wolna, w prawej węzeł 9 mm.", None),
    ],
)
def test_side_of_a_sentence_about_nodes(sentence, side):
    assert side_of(sentence) == side


@pytest.mark.parametrize(
    ("sentence", "normal"),
    [
        ("Węzły pachowe prawidłowe.", True),
        ("Nie uwidoczniono powiększonych węzłów pachowych.", True),
        ("Nieprawidłowe węzły pachowe.", False),
        ("Patologiczny węzeł pachowy 14 mm.", False),
        ("Węzeł pachowy 14 mm.", False),
    ],
)
def test_normal_nodes(sentence, normal):
    assert is_normal(sentence) is normal


def test_missing_normal_nodes_are_added_once_per_examination():
    names = ("strona_wezla", "prawidlowe_wezly")
    data = extraction(wezly=[node("Doły pachowe bez odchyleń.", "lewa")])
    found = apply_rules(data, BOTH, names)
    assert [(w.modalnosc, w.strona) for w in found.wezly] == [
        (Modalnosc.MAMMOGRAFIA, Strona.OBUSTRONNIE),
        (Modalnosc.USG, Strona.OBUSTRONNIE),
    ]
    assert apply_rules(found, BOTH, names) == found


def test_left_and_right_from_one_sentence_become_one_node():
    quote = "Doły pachowe bez odchyleń."
    found = run("strona_wezla", extraction(wezly=[node(quote), node(quote, "prawa")]), BOTH)
    assert [w.strona for w in found.wezly] == [Strona.OBUSTRONNIE]


def test_node_without_its_own_sentence_is_dropped():
    invented = [node(""), node("Węzły nadobojczykowe pachowe duże"), node("W lewej piersi guzek")]
    assert run("wezly_z_cytatu", extraction(wezly=invented), BOTH).wezly == []


def test_pathological_node_keeps_its_description():
    data = extraction(
        wezly=[node("Węzeł pachowy", patologiczne=True, uwagi="kulisty", liczba="pojedynczy")]
    )
    found = run("opis_wezla", data, BOTH).wezly[0]
    assert (found.okolica, found.uwagi, found.liczba) == ("dół pachowy", "kulisty", "pojedynczy")


def test_calcifications_need_the_word_and_not_only_the_micro_ones():
    data = extraction(piersi={"lewa": {"zwapnienia": False, "mikrozwapnienia": False}})
    found = run("cechy_nieopisane", data, "Bez mikrozwapnień.").piersi.lewa
    assert (found.zwapnienia, found.mikrozwapnienia) == (None, False)
    assert run("cechy_nieopisane", data, "Bez zwapnień.").piersi.lewa.zwapnienia is False


def test_denials_nodes_and_repeats_are_not_lesions():
    size = {"wartosci": [12], "jednostka": "mm", "kwalifikator": "dokładny"}
    real = observation("W lewej piersi guzek 12 mm.", typ="guzek", wymiary=size)
    data = extraction(
        zmiany=[
            lesion(observation("Prawa pierś bez zmian.", typ="bez zmian")),
            lesion(observation("Doły pachowe bez odchyleń.")),
            lesion(real),
            lesion(real),
        ]
    )
    found = run("zmiany_pozorne", data, BOTH).zmiany
    assert [(z.id, z.obserwacje[0].typ) for z in found] == [(1, "guzek")]


def test_traits_need_a_word_in_the_quote():
    seen = observation(
        "owalny guzek o mikrolobularnych brzegach",
        ksztalt="owalny",
        brzeg="mikropłatowaty",
        echogenicznosc="hipoechogeniczna",
        odleglosc_od_brodawki={"wartosc": 4, "jednostka": "cm"},
    )
    found = run("cechy_z_cytatu", extraction(zmiany=[lesion(seen)]), "").zmiany[0].obserwacje[0]
    assert (found.ksztalt, found.brzeg) == ("owalny", "mikropłatowaty")
    assert found.echogenicznosc is None and found.odleglosc_od_brodawki is None


def test_unit_is_the_one_behind_the_number():
    size = {"wartosci": [3, 2.4], "jednostka": "mm", "kwalifikator": "dokładny"}
    data = extraction(zmiany=[lesion(observation("guzek 3 x 2,4 cm", wymiary=size))])
    assert run("jednostki", data, "").zmiany[0].obserwacje[0].wymiary.jednostka == "cm"


def test_clock_is_not_a_location():
    seen = observation("x", lokalizacje=["godz. 3", "kw górny, godzina 3", "za brodawką", ""])
    found = run("lokalizacja_bez_godziny", extraction(zmiany=[lesion(seen)]), "")
    assert found.zmiany[0].obserwacje[0].lokalizacje == ["kw górny", "za brodawką"]


def test_observations_are_surely_joined_only_when_the_report_says_so():
    joined = {"pewne": True, "powod": None}
    apart = lesion(observation("a"), observation("b", "usg"), polaczenie_obserwacji=joined)
    linked = lesion(
        observation("a"),
        observation("odpowiada zmianie z mmg", "usg"),
        polaczenie_obserwacji=joined,
    )
    single = lesion(observation("a"), polaczenie_obserwacji=joined)
    found = run("polaczenie", extraction(zmiany=[apart, linked, single]), "").zmiany
    assert [z.polaczenie_obserwacji and z.polaczenie_obserwacji.pewne for z in found] == [
        False,
        True,
        None,
    ]


def test_breast_with_a_lesion_has_a_focal_finding():
    data = extraction(piersi={"lewa": {"zmiany_ogniskowe": False}}, zmiany=[lesion()])
    found = run("ognisko_w_piersi", data, "").piersi
    assert (found.lewa.zmiany_ogniskowe, found.prawa.zmiany_ogniskowe) == (True, None)


def test_words_for_no_data_are_no_value():
    data = extraction(
        piersi={"lewa": {"budowa": "brak", "skora": {"stan": "bez zmian"}}},
        wniosek={"tekst": "Brak.", "zalecenie": "biopsja"},
    )
    found = run("puste_wartosci", data, "")
    assert (found.piersi.lewa.budowa, found.piersi.lewa.skora.stan) == (None, "bez zmian")
    assert (found.wniosek.tekst, found.wniosek.zalecenie) == (None, "biopsja")


def test_conclusion_has_the_highest_category():
    text = "R. Torbiel BIRADS 2. Guzek - BI-RADS 4A."
    assert run("birads_wniosku", extraction(), text).wniosek.birads == "4a"
    kept = extraction(wniosek={"birads": "3"})
    assert run("birads_wniosku", kept, "bez kategorii").wniosek.birads == "3"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("R. Guzek piersi lewej - BIRADS 4A - biopsja.", "Guzek piersi lewej"),
        ("Guzek odpowiada kategorii BI-RADS 4A i wymaga biopsji.", "Guzek"),
        ("Guzek piersi lewej", "Guzek piersi lewej"),
        ("BI-RADS 1", "BI-RADS 1"),
    ],
)
def test_conclusion_ends_before_its_category(text, expected):
    found = run("tekst_wniosku", extraction(wniosek={"tekst": text}), text)
    assert found.wniosek.tekst == expected
