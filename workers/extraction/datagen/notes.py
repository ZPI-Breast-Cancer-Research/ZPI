"""The facts of a scenario as English notes, and a way of writing drawn for each report.

Authors given the facts in Polish pasted them: in the first trial (GPT, 81 reports) 61% of the facts
came back with four or more words in a row unchanged, and nearly every report shared a sentence
with another one. English notes leave nothing to paste, so the Polish wording is the author's own,
and ``voice`` keeps five reports of one chat from sounding alike.
"""

import random
import re

from .scenarios import Scenario, Style

# Every phrase ``scenarios.py`` can put in ``Fact.say``; a test fails when one is missing here.
ENGLISH = {
    # lesions
    "torbiel prosta": "simple cyst",
    "tłuszczak": "lipoma",
    "węzeł chłonny wewnątrzpiersiowy": "intramammary lymph node",
    "gruczolakowłókniak, stabilny od poprzedniego badania": "fibroadenoma, stable since the "
    "previous examination",
    "zmiana o wyglądzie gruczolakowłókniaka": "mass that looks like a fibroadenoma",
    "torbiel z gęstą treścią": "complicated cyst (thick content)",
    "grupa okrągłych, jednorodnych mikrozwapnień": "cluster of round uniform microcalcifications",
    "lita zmiana o niskim stopniu podejrzenia": "solid mass",
    "zmiana lito-torbielowata": "mixed solid and cystic mass",
    "podejrzana zmiana lita": "suspicious solid mass",
    "grupa drobnych mikrozwapnień o różnych kształtach": "cluster of fine pleomorphic "
    "microcalcifications",
    "bardzo podejrzana zmiana lita": "highly suspicious solid mass",
    "zmiana o typowym wyglądzie raka": "malignant-looking mass",
    "rak potwierdzony w biopsji, przed leczeniem": "biopsy-proven malignancy, before treatment",
    "asymetria ogniskowa wymagająca dodatkowych badań": "focal asymmetry, needs more imaging",
    # places
    "granica kwadrantów górnych": "junction of the upper quadrants",
    "granica kwadrantów dolnych": "junction of the lower quadrants",
    "granica kwadrantów wewnętrznych": "junction of the inner quadrants",
    "granica kwadrantów zewnętrznych": "junction of the outer quadrants",
    "kwadrant górno-wewnętrzny": "upper inner quadrant",
    "kwadrant górno-zewnętrzny": "upper outer quadrant",
    "kwadrant dolno-wewnętrzny": "lower inner quadrant",
    "kwadrant dolno-zewnętrzny": "lower outer quadrant",
    "położenie:": "location:",
    "godzina": "clock position",
    "cm od brodawki": "cm from the nipple",
    # size and features
    "wymiar około": "size about",
    "wymiar do": "size up to",
    "wymiar": "size",
    "głębokość": "depth",
    "kształt okrągły": "shape round",
    "kształt owalny": "shape oval",
    "kształt nieregularny": "shape irregular",
    "brzeg obwiedziony": "margin circumscribed",
    "brzeg nieostry": "margin indistinct",
    "brzeg mikropłatowaty": "margin microlobulated",
    "brzeg kątowy": "margin angular",
    "brzeg spikularny": "margin spiculated",
    "echogeniczność bezechowa": "anechoic",
    "echogeniczność hipoechogeniczna": "hypoechoic",
    "echogeniczność izoechogeniczna": "isoechoic",
    "echogeniczność hiperechogeniczna": "hyperechoic",
    "echogeniczność złożona": "echogenicity complex (mixed)",
    "struktura jednorodna": "texture homogeneous",
    "struktura niejednorodna": "texture heterogeneous",
    "nacieka skórę": "infiltrates the skin",
    "napisz wprost, że to ta sama zmiana co w mammografii": "say that it is the same lesion as in "
    "mammography",
    # breasts
    "budowa obu piersi: prawie wyłącznie tłuszczowa": "both breasts: almost entirely fatty",
    "budowa obu piersi: tłuszczowo-gruczołowa, z rozproszonym utkaniem gruczołowym": "both "
    "breasts: scattered fibroglandular tissue",
    "budowa obu piersi: mieszana, niejednorodnie gęsta": "both breasts: heterogeneously dense",
    "budowa obu piersi: z przewagą gęstego utkania gruczołowego": "both breasts: mostly dense "
    "glandular tissue",
    "obrzęk piersi lewej": "oedema of the left breast",
    "obrzęk piersi prawej": "oedema of the right breast",
    "skóra obu piersi bez zmian": "skin of both breasts normal",
    "brak zmian ogniskowych": "no focal lesions",
    "brak mikrozwapnień": "no microcalcifications",
    "pojedyncze łagodne zwapnienia (nie mikrozwapnienia)": "a few benign calcifications (not "
    "microcalcifications)",
    # nodes
    "pojedynczy patologiczny węzeł chłonny": "a single pathological lymph node",
    "liczne patologiczne węzły chłonne, największy": "multiple pathological lymph nodes, the "
    "largest",
    "cecha:": "feature:",
    "pogrubiała kora": "thickened cortex",
    "zatarta wnęka": "effaced hilum",
    "okrągły kształt": "round shape",
    "niejednorodna budowa": "heterogeneous structure",
    "węzły chłonne": "lymph nodes",
    "prawidłowe; własnymi słowami, bez formułki „bez cech patologii”": "normal",
    "prawidłowe": "normal",
    "w obu dołach pachowych": "in both axillae",
    "w dole pachowym lewym": "in the left axilla",
    "w dole pachowym prawym": "in the right axilla",
    # conclusion
    "obraz prawidłowy": "normal examination",
    "zalecenie:": "management:",
    "bez zalecenia": "do not mention management",
    "dalsza diagnostyka: badanie usg albo zdjęcia celowane": "more imaging: ultrasound or spot "
    "views",
    "kontrola po 6 miesiącach": "follow-up in 6 months",
    "biopsja gruboigłowa": "core needle biopsy",
    "biopsja": "biopsy",
    "leczenie według ustalonego planu": "treatment as already planned",
    # sides
    "pierś lewa": "left breast",
    "pierś prawa": "right breast",
    "w piersi lewej": "in the left breast",
    "w piersi prawej": "in the right breast",
    "w obu piersiach": "in both breasts",
    "i": "and",
}
_PHRASE = re.compile(
    "|".join(rf"(?<!\w){re.escape(p)}(?!\w)" for p in sorted(ENGLISH, key=len, reverse=True))
)
PARTS = {"mammografia": "mammography", "usg": "ultrasound", "wniosek": "conclusion"}


def english(say: str) -> str:
    """``"torbiel prosta, pierś lewa; godzina 2"`` -> ``"simple cyst, left breast; clock ..."``"""
    return _PHRASE.sub(lambda m: ENGLISH[m[0]], say)


ORDERS = (
    "o zmianie: najpierw miejsce, potem co to jest, cechy i wymiar",
    "o zmianie: najpierw co to jest i wymiar, potem miejsce, cechy na końcu",
    "o zmianie: najpierw strona i cechy, potem nazwa, miejsce i wymiar na końcu",
    "o zmianie: w dwóch krótkich zdaniach, pierwsze o miejscu i wymiarze, drugie o wyglądzie",
)
MARGINS = ("obrysy", "zarysy", "granice", "brzegi", "kontury")
FINDS = (
    "„uwidoczniono”",
    "„stwierdza się”",
    "„widać” albo „widoczny”",
    "„obecny”",
    "„opisuje się”",
    "bez czasowników, same równoważniki zdań",
)
ABSENT = ("„nie stwierdza się”", "„nie uwidoczniono”", "„bez…”", "„nie znaleziono”", "„wolne od…”")
NORMAL_NODES = (
    "napisz, co konkretnie jest w nich prawidłowe",
    "zaprzecz powiększeniu albo podejrzanym cechom",
    "jednym krótkim równoważnikiem",
    "nazwij je „pachowe” albo „doły pachowe”, bez słów „węzły chłonne w obu dołach”",
)
CONCLUSIONS = ("Wniosek", "Wnioski", "Podsumowanie", "Ocena", "Rozpoznanie", "Konkluzja")


def voice(scenario: Scenario) -> str:
    """Drawn from the report itself, so the same plan always gives the same prompts."""
    rng = random.Random(scenario.model_dump_json())
    hints = [
        rng.choice(ORDERS),
        f"brzeg zmiany nazywaj „{rng.choice(MARGINS)}”",
        f"o tym, co jest: {rng.choice(FINDS)}",
        f"o tym, czego nie ma: {rng.choice(ABSENT)}",
        f"prawidłowe węzły: {rng.choice(NORMAL_NODES)}",
    ]
    if scenario.style in (Style.NARRATIVE, Style.RETYPED, Style.BRIEF):
        hints.append(f"nagłówek wniosku: „{rng.choice(CONCLUSIONS)}”")
    return "; ".join(hints)
