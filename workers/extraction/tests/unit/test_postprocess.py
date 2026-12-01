import pytest

from workers.extraction.normalize import normalize_text
from workers.extraction.schema import Modalnosc, Piers, Skora, Strona, Wniosek
from workers.extraction.structuring.postprocess import (
    add_normal_nodes,
    null_unmentioned_flags,
    postprocess,
    snap_texts,
)
from workers.extraction.tests.factories import (
    REPORT,
    breasts,
    extraction,
    lesion,
    mmg_obs,
    node,
)

TEXT = normalize_text(REPORT)

MMG_AND_USG = "\n".join(
    [
        "Mammografia: piersi o budowie tłuszczowej.",
        "Doły pachowe bez cech patologii.",
        "W badaniu USG piersi bez zmian ogniskowych.",
        "Doły pachowe bez cech patologii.",
    ]
)


def nodes(data):
    return [(w.modalnosc, w.strona, w.okolica, w.patologiczne) for w in data.wezly]


# --- normal nodes --------------------------------------------------------------------------------


def test_a_correct_extraction_is_left_as_it_is():
    # Arrange
    data = extraction()

    # Act
    fixed = postprocess(data, TEXT)

    # Assert
    assert fixed == data


def test_a_normal_axilla_sentence_without_a_node_gets_one_per_modality():
    # Arrange
    data = extraction(zmiany=[], wezly=[])

    # Act
    fixed = add_normal_nodes(data, MMG_AND_USG)

    # Assert
    assert nodes(fixed) == [
        (Modalnosc.MAMMOGRAFIA, Strona.OBUSTRONNIE, "dół pachowy", False),
        (Modalnosc.USG, Strona.OBUSTRONNIE, "dół pachowy", False),
    ]
    assert [w.cytat for w in fixed.wezly] == ["Doły pachowe bez cech patologii."] * 2


def test_a_node_quoting_the_sentence_is_not_added_again():
    # Arrange
    data = extraction(
        zmiany=[],
        wezly=[node(modalnosc=Modalnosc.USG, strona=Strona.OBUSTRONNIE, cytat="Doły pachowe")],
    )

    # Act
    fixed = add_normal_nodes(data, MMG_AND_USG)

    # Assert: only the mammography node is new
    assert [w.modalnosc for w in fixed.wezly] == [Modalnosc.USG, Modalnosc.MAMMOGRAFIA]


def test_no_node_for_a_modality_the_report_does_not_have():
    # Arrange
    data = extraction(modalnosci=[Modalnosc.USG], zmiany=[], wezly=[])

    # Act
    fixed = add_normal_nodes(data, MMG_AND_USG)

    # Assert
    assert [w.modalnosc for w in fixed.wezly] == [Modalnosc.USG]


@pytest.mark.parametrize(
    "sentence",
    [
        pytest.param("W lewym dole pachowym patologiczny węzeł chłonny wlk 28mm.", id="pathologic"),
        pytest.param("Węzły chłonne w dole pachowym lewym o pogrubiałej korze.", id="no-finding"),
        pytest.param("Piersi bez cech patologii.", id="not-axilla"),
    ],
)
def test_no_node_for_a_sentence_that_is_not_a_normal_axilla(sentence):
    # Arrange
    data = extraction(modalnosci=[Modalnosc.MAMMOGRAFIA], zmiany=[], wezly=[])

    # Act
    fixed = add_normal_nodes(data, sentence)

    # Assert
    assert fixed.wezly == []


@pytest.mark.parametrize(
    ("sentence", "side"),
    [
        pytest.param("Dół pachowy prawy bez cech patologii.", Strona.PRAWA, id="right"),
        pytest.param("Lewy dół pachowy niepowiększony.", Strona.LEWA, id="left"),
        pytest.param("Doły pachowe bez cech patologii.", Strona.OBUSTRONNIE, id="both"),
    ],
)
def test_the_side_of_an_added_node_comes_from_the_sentence(sentence, side):
    # Arrange
    data = extraction(modalnosci=[Modalnosc.MAMMOGRAFIA], zmiany=[], wezly=[])

    # Act
    fixed = add_normal_nodes(data, sentence)

    # Assert
    assert [w.strona for w in fixed.wezly] == [side]


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        pytest.param(
            "Dół pachowy prawy, nad- i podobojczyce lewe bez cech patologii.",
            [(Strona.PRAWA, "dół pachowy"), (Strona.LEWA, "nad- i podobojczyce")],
            id="comma",
        ),
        pytest.param(
            "Prawy dół pachowy oraz lewa okolica podobojczykowa bez cech patologii.",
            [(Strona.PRAWA, "dół pachowy"), (Strona.LEWA, "okolica podobojczykowa")],
            id="oraz",
        ),
    ],
)
def test_a_sentence_of_several_regions_gives_a_node_per_region_with_its_own_side(
    sentence, expected
):
    # Arrange
    data = extraction(modalnosci=[Modalnosc.USG], zmiany=[], wezly=[])

    # Act
    fixed = add_normal_nodes(data, "W badaniu USG piersi bez zmian.\n" + sentence)

    # Assert
    assert [(w.strona, w.okolica) for w in fixed.wezly] == expected
    assert {w.cytat for w in fixed.wezly} == {sentence}


def test_a_region_the_model_gave_is_not_added_again():
    # Arrange: the model gave the axilla node of a two-region sentence, not the other one
    sentence = "Prawy dół pachowy oraz lewa okolica podobojczykowa bez cech patologii."
    data = extraction(
        modalnosci=[Modalnosc.USG],
        zmiany=[],
        wezly=[node(modalnosc=Modalnosc.USG, strona=Strona.PRAWA, cytat=sentence)],
    )

    # Act
    fixed = add_normal_nodes(data, "W badaniu USG piersi bez zmian.\n" + sentence)

    # Assert
    assert [(w.strona, w.okolica) for w in fixed.wezly] == [
        (Strona.PRAWA, "dół pachowy"),
        (Strona.LEWA, "okolica podobojczykowa"),
    ]


# --- verbatim text -------------------------------------------------------------------------------


def test_a_value_copied_with_changed_letters_is_replaced_by_the_text():
    # Arrange
    data = extraction(
        wniosek=Wniosek(tekst="Zmiana w pirsi prawj prawdopodobine łagodna", zalecenie=None)
    )

    # Act
    fixed = snap_texts(data, TEXT)

    # Assert
    assert fixed.wniosek.tekst == "Zmiana w piersi prawej prawdopodobnie łagodna"


def test_a_value_not_similar_to_any_text_stays():
    # Arrange
    data = extraction(wniosek=Wniosek(tekst="Torbiel prosta w piersi lewej", zalecenie=None))

    # Act
    fixed = snap_texts(data, TEXT)

    # Assert
    assert fixed.wniosek.tekst == "Torbiel prosta w piersi lewej"


def test_okolica_and_budowa_are_not_snapped():
    # Arrange: the gold writes them normalised, not as in the text
    data = extraction(
        piersi=breasts(lewa=Piers(budowa="tłuszczowo-gruczołowa", zmiany_ogniskowe=False)),
        wezly=[node(okolica="dół pachowy")],
    )

    # Act
    fixed = snap_texts(data, TEXT)

    # Assert
    assert fixed.piersi.lewa.budowa == "tłuszczowo-gruczołowa"
    assert fixed.wezly[0].okolica == "dół pachowy"


def test_snapping_does_not_change_the_input():
    # Arrange
    data = extraction(zmiany=[lesion(obserwacje=[mmg_obs(typ="zmiane")])])

    # Act
    snap_texts(data, TEXT)

    # Assert
    assert data.zmiany[0].obserwacje[0].typ == "zmiane"


# --- yes/no flags --------------------------------------------------------------------------------


def test_false_for_a_feature_the_report_does_not_mention_becomes_null():
    # Arrange: REPORT says nothing about oedema, calcifications or skin infiltration
    side = Piers(obrzek=False, zwapnienia=False, mikrozwapnienia=False, skora=Skora(naciek=False))
    data = extraction(piersi=breasts(lewa=side))

    # Act
    fixed = null_unmentioned_flags(data, TEXT)

    # Assert
    left = fixed.piersi.lewa
    assert (left.obrzek, left.zwapnienia, left.mikrozwapnienia, left.skora.naciek) == (
        None,
        None,
        None,
        None,
    )


def test_false_for_a_feature_the_report_denies_stays():
    # Arrange
    text = (
        "Piersi bez obrzęku. Bez mikrozwapnień. Zwapnień nie stwierdza się. Bez naciekania skóry."
    )
    side = Piers(obrzek=False, zwapnienia=False, mikrozwapnienia=False, skora=Skora(naciek=False))
    data = extraction(piersi=breasts(lewa=side))

    # Act
    fixed = null_unmentioned_flags(data, text)

    # Assert
    left = fixed.piersi.lewa
    assert (left.obrzek, left.zwapnienia, left.mikrozwapnienia, left.skora.naciek) == (
        False,
        False,
        False,
        False,
    )


def test_microcalcifications_alone_do_not_count_as_calcifications():
    # Arrange
    data = extraction(piersi=breasts(lewa=Piers(zwapnienia=False, mikrozwapnienia=False)))

    # Act
    fixed = null_unmentioned_flags(data, "W piersi lewej bez mikrozwapnień.")

    # Assert
    assert (fixed.piersi.lewa.zwapnienia, fixed.piersi.lewa.mikrozwapnienia) == (None, False)


def test_true_is_never_changed():
    # Arrange
    data = extraction(piersi=breasts(lewa=Piers(obrzek=True, zwapnienia=True)))

    # Act
    fixed = null_unmentioned_flags(data, "Opis bez słowa o tych cechach.")

    # Assert
    assert (fixed.piersi.lewa.obrzek, fixed.piersi.lewa.zwapnienia) == (True, True)


def test_skin_infiltration_of_an_observation_follows_the_same_rule():
    # Arrange
    data = extraction(zmiany=[lesion(obserwacje=[mmg_obs(naciek_skory=False)])])

    # Act
    fixed = null_unmentioned_flags(data, TEXT)

    # Assert
    assert fixed.zmiany[0].obserwacje[0].naciek_skory is None
