"""Plan of a synthetic test set: what each report says, decided before any text exists.

A scenario is a list of facts to write down and the gold those facts make. The label comes first
and the text second (Bose et al. 2026, RXL-RADSet; Doremus et al. 2025), so the gold is not read
back from a finished text. Counts per BI-RADS category, style and kind of examination are fixed
quotas with rare cases oversampled; everything else is drawn from one seed within the rules of
``FINDINGS``, so the same seed gives the same plan.

    plan(100, seed=1)  ->  100 scenarios; authoring.py turns them into prompts and reports
"""

import random
from collections import Counter
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from ..schema import Brzeg, Echogenicznosc, Jednorodnosc, Ksztalt, Modalnosc, Strona

MMG, USG = Modalnosc.MAMMOGRAFIA, Modalnosc.USG
LEFT, RIGHT, BOTH = Strona.LEWA, Strona.PRAWA, Strona.OBUSTRONNIE
AXILLA = "dół pachowy"  # the gold convention, whatever the text calls it


class Style(StrEnum):
    HOSPITAL = "szpitalny"  # abbreviations, "W badaniu usg", "R." line
    NARRATIVE = "opisowy"  # full sentences, no abbreviations
    BRIEF = "zwięzły"  # the finding only, normal things left out
    NO_HEADER = "bez nagłówka"  # nothing says which examination it is
    RETYPED = "przepisany"  # as narrative, with typing errors added by code


# ---- quotas, per 100 reports ---------------------------------------------------------------------

# (MMG + USG, MMG, USG) in each style; 20 reports per style
EXAMS = ((MMG, USG), (MMG,), (USG,))
STYLE_EXAMS = {
    Style.HOSPITAL: (16, 2, 2),
    Style.NARRATIVE: (8, 3, 9),
    Style.BRIEF: (5, 4, 11),
    Style.NO_HEADER: (0, 5, 15),  # MMG + USG without a word about the second part is unreadable
    Style.RETYPED: (8, 3, 9),
}
CATEGORIES = {
    "0": 6,
    "1": 7,
    "2": 17,
    "3": 17,
    "4": 5,
    "4a": 12,
    "4b": 10,
    "4c": 8,
    "5": 12,
    "6": 6,
}

# ---- what a lesion of a category can look like (BI-RADS 5th edition) -----------------------------


@dataclass(frozen=True)
class Finding:
    """A kind of lesion; ``name`` tells the author what it is, the rest is drawn."""

    name: str
    categories: tuple[str, ...]
    size_mm: tuple[int, int]
    shapes: tuple[Ksztalt, ...] = ()
    margins: tuple[Brzeg, ...] = ()
    echo: tuple[Echogenicznosc, ...] = ()
    texture: tuple[Jednorodnosc, ...] = ()
    exams: tuple[Modalnosc, ...] = (MMG, USG)
    in_mmg: float = 1.0  # chance that mammography shows it too, when both were done
    microcalcifications: bool = False


K, B, E, J = Ksztalt, Brzeg, Echogenicznosc, Jednorodnosc
FINDINGS = (
    Finding("torbiel prosta", ("2",), (3, 25), (K.OKRAGLY, K.OWALNY), (B.OBWIEDZIONY,),
            (E.BEZECHOWA,), (J.JEDNORODNA,), (USG,)),
    Finding("tłuszczak", ("2",), (8, 35), (K.OWALNY,), (B.OBWIEDZIONY,), (E.HIPERECHOGENICZNA,),
            (J.JEDNORODNA,), in_mmg=0.3),
    Finding("węzeł chłonny wewnątrzpiersiowy", ("2",), (4, 10), (K.OWALNY,), (B.OBWIEDZIONY,),
            in_mmg=0.6),
    Finding("gruczolakowłókniak, stabilny od poprzedniego badania", ("2",), (6, 25), (K.OWALNY,),
            (B.OBWIEDZIONY,), (E.HIPOECHOGENICZNA, E.IZOECHOGENICZNA), (J.JEDNORODNA,),
            in_mmg=0.5),
    Finding("zmiana o wyglądzie gruczolakowłókniaka", ("3",), (6, 25), (K.OWALNY, K.OKRAGLY),
            (B.OBWIEDZIONY,), (E.HIPOECHOGENICZNA, E.IZOECHOGENICZNA), (J.JEDNORODNA,),
            in_mmg=0.6),
    Finding("torbiel z gęstą treścią", ("3",), (5, 20), (K.OKRAGLY, K.OWALNY), (B.OBWIEDZIONY,),
            (E.HIPOECHOGENICZNA,), (), (USG,)),
    Finding("grupa okrągłych, jednorodnych mikrozwapnień", ("3",), (4, 12), exams=(MMG,),
            microcalcifications=True),
    Finding("lita zmiana o niskim stopniu podejrzenia", ("4a", "4"), (6, 22), (K.OWALNY,),
            (B.NIEOSTRY, B.MIKROPLATOWATY), (E.HIPOECHOGENICZNA, E.IZOECHOGENICZNA), (),
            in_mmg=0.5),
    Finding("zmiana lito-torbielowata", ("4a", "4b", "4"), (8, 30), (K.OWALNY, K.OKRAGLY),
            (B.NIEOSTRY, B.MIKROPLATOWATY), (E.ZLOZONA,), (), (USG,)),
    Finding("podejrzana zmiana lita", ("4b", "4"), (7, 30), (K.NIEREGULARNY,),
            (B.NIEOSTRY, B.MIKROPLATOWATY), (E.HIPOECHOGENICZNA,), (J.NIEJEDNORODNA,),
            in_mmg=0.7),
    Finding("grupa drobnych mikrozwapnień o różnych kształtach", ("4b", "4c"), (5, 30),
            exams=(MMG,), microcalcifications=True),
    Finding("bardzo podejrzana zmiana lita", ("4c",), (8, 35), (K.NIEREGULARNY,),
            (B.KATOWY, B.MIKROPLATOWATY, B.NIEOSTRY), (E.HIPOECHOGENICZNA,), (J.NIEJEDNORODNA,),
            in_mmg=0.8),
    Finding("zmiana o typowym wyglądzie raka", ("5",), (9, 60), (K.NIEREGULARNY,),
            (B.SPIKULARNY, B.KATOWY), (E.HIPOECHOGENICZNA,), (J.NIEJEDNORODNA,), in_mmg=0.9),
    Finding("rak potwierdzony w biopsji, przed leczeniem", ("6",), (9, 60), (K.NIEREGULARNY,),
            (B.SPIKULARNY, B.KATOWY, B.NIEOSTRY), (E.HIPOECHOGENICZNA,), (J.NIEJEDNORODNA,),
            in_mmg=0.9),
    Finding("asymetria ogniskowa wymagająca dodatkowych badań", ("0",), (10, 40), exams=(MMG,)),
)  # fmt: skip
# BI-RADS has "obscured" only in mammography and "angular" only in ultrasound
MMG_MARGINS = {B.KATOWY: B.NIEOSTRY}

ADVICE = {
    "0": "dalsza diagnostyka: badanie usg albo zdjęcia celowane",
    "3": "kontrola po 6 miesiącach",
    "4": "biopsja",
    "4a": "biopsja",
    "4b": "biopsja",
    "4c": "biopsja",
    "5": "biopsja gruboigłowa",
    "6": "leczenie według ustalonego planu",
}
TISSUE = (
    "prawie wyłącznie tłuszczowa",
    "tłuszczowo-gruczołowa, z rozproszonym utkaniem gruczołowym",
    "mieszana, niejednorodnie gęsta",
    "z przewagą gęstego utkania gruczołowego",
)
PATHOLOGIC_NODE = ("pogrubiała kora", "zatarta wnęka", "okrągły kształt", "niejednorodna budowa")

# clock hour -> place, for the right breast seen from the front; the left one is its mirror image
PLACES = {
    12: "granica kwadrantów górnych",
    1: "kwadrant górno-wewnętrzny",
    2: "kwadrant górno-wewnętrzny",
    3: "granica kwadrantów wewnętrznych",
    4: "kwadrant dolno-wewnętrzny",
    5: "kwadrant dolno-wewnętrzny",
    6: "granica kwadrantów dolnych",
    7: "kwadrant dolno-zewnętrzny",
    8: "kwadrant dolno-zewnętrzny",
    9: "granica kwadrantów zewnętrznych",
    10: "kwadrant górno-zewnętrzny",
    11: "kwadrant górno-zewnętrzny",
}
# half of the lesions are in the upper outer quadrant, as in practice
HOUR_WEIGHTS = {10: 5, 11: 5, 12: 2, 1: 1.5, 2: 1.5, 9: 1.5, 8: 1.5, 7: 1.5}


def place(side: Strona, hour: int) -> str:
    """The quadrant of a clock hour: 10 is upper outer on the right, upper inner on the left."""
    return PLACES[hour if side == RIGHT or hour == 12 else 12 - hour]


# ---- result --------------------------------------------------------------------------------------


class Fact(BaseModel):
    """One thing the text has to say, and where its words go in the gold."""

    id: str
    part: str = Field(description="mammografia, usg or wniosek")
    say: str = Field(description="For the author, in Polish.")
    targets: list[str] = Field(default=[], description="Gold objects the quote or values belong to")
    copied: list[str] = Field(default=[], description="Gold fields filled with the author's words")
    quoted: bool = False


class Scenario(BaseModel):
    id: str
    style: Style
    category: str
    split: str = Field(description="dev: for changing rules and prompts; test: frozen")
    author: str = Field(description="Which LLM writes it: A or B")
    pilot: bool = False
    facts: list[Fact]
    gold: dict[str, Any] = Field(description="EkstrakcjaBadania without the words of the text")


# ---- one report ----------------------------------------------------------------------------------


class _Builder:
    def __init__(self, rng: random.Random, style: Style, exams: tuple, category: str):
        self.rng, self.style, self.exams, self.category = rng, style, exams, category
        self.facts: list[Fact] = []
        self.breasts = {side: _breast() for side in (LEFT, RIGHT)}
        self.lesions: list[dict] = []
        self.names: list[str] = []
        self.nodes: list[dict] = []
        self.seen_node: tuple[bool, int] | None = None  # multiple?, size in mammography
        self.used: set[tuple[Strona, int]] = set()

    def chance(self, p: float) -> bool:
        return self.rng.random() < p

    def build(self) -> tuple[list[Fact], dict]:
        main = self._lesion(self.category) if self.category != "1" else None
        if self.category not in ("0", "1"):
            for _ in range(self.rng.choices((0, 1, 2, 3), (5, 3, 1.5, 0.5))[0]):
                self._lesion(self.rng.choice(_milder(self.category)))
        for exam in self.exams:
            self._normal_findings(exam)
            self._lesion_facts(exam)
            self._nodes(exam, pathologic=self.category in ("5", "6") and main is not None)
        conclusion = self._conclusion()
        return self.facts, {
            "modalnosci": [str(exam) for exam in self.exams],
            "piersi": {str(side): breast for side, breast in self.breasts.items()},
            "zmiany": [{k: v for k, v in z.items() if not k.startswith("_")} for z in self.lesions],
            "wezly": self.nodes,
            "wniosek": conclusion,
        }

    def _add(self, id_: str, part: str, say: str, **kwargs) -> None:
        self.facts.append(Fact(id=id_, part=str(part), say=say, **kwargs))

    # -- lesions

    def _lesion(self, category: str) -> dict | None:
        kinds = [f for f in FINDINGS if category in f.categories and set(f.exams) & set(self.exams)]
        if not kinds:
            return None
        kind = self.rng.choice(kinds)
        side = self.rng.choice((LEFT, RIGHT))
        free = [h for h in HOUR_WEIGHTS if (side, h) not in self.used]
        hour = self.rng.choices(free, [HOUR_WEIGHTS[h] for h in free])[0]
        self.used.add((side, hour))
        hour = hour if side == RIGHT or hour == 12 else 12 - hour

        exams = [e for e in self.exams if e in kind.exams]
        if len(exams) == 2 and not self.chance(kind.in_mmg):
            exams = [USG]
        size = self.rng.randint(*kind.size_mm)
        look = {
            "ksztalt": self._maybe(kind.shapes, 0.8),
            "brzeg": self._maybe(kind.margins, 0.85),
        }
        lesion = {
            "id": len(self.lesions) + 1,
            "strona": str(side),
            "birads": category,
            "obserwacje": [],
            "polaczenie_obserwacji": None,
            "_kind": kind,
            "_exams": exams,
        }
        if len(exams) == 2:
            sure = self.chance(0.35)
            why = None if sure else "ta sama pierś i okolica, zbliżony wymiar"
            lesion["polaczenie_obserwacji"] = {"pewne": sure, "powod": why}
        for exam in exams:
            lesion["obserwacje"].append(self._observation(kind, exam, side, hour, size, look))
        self.lesions.append(lesion)
        self.names.append(kind.name)
        self.breasts[side]["zmiany_ogniskowe"] = True
        if kind.microcalcifications:
            self.breasts[side]["mikrozwapnienia"] = True
        return lesion

    def _maybe(self, values: tuple, p: float) -> str | None:
        return str(self.rng.choice(values)) if values and self.chance(p) else None

    def _observation(self, kind, exam, side, hour, size, look) -> dict:
        rng = self.rng
        size = max(3, round(size * (1 if exam == USG else rng.uniform(0.9, 1.2))))
        values = [size]
        if rng.random() < (0.7 if exam == USG else 0.3):
            values.append(max(2, round(size * rng.uniform(0.55, 0.9))))
            if exam == USG and rng.random() < 0.15:
                values.append(max(2, round(size * rng.uniform(0.5, 0.9))))
        unit = "cm" if rng.random() < 0.2 else "mm"
        observation = {
            "modalnosc": str(exam),
            "lokalizacje": [],
            "godzina": None,
            "odleglosc_od_brodawki": None,
            "typ": None,
            "wymiary": {
                "wartosci": [v / 10 for v in values] if unit == "cm" else values,
                "jednostka": unit,
                "kwalifikator": rng.choices(
                    ("dokładny", "około", "do"), (8, 2, 0.5 if len(values) == 1 else 0)
                )[0],
            },
            "glebokosc": None,
            **look,
            "echogenicznosc": None,
            "jednorodnosc": None,
            "naciek_skory": None,
            "cytat": "",
            "_place": place(side, hour),
        }
        if exam == MMG and look["brzeg"]:
            margin = Brzeg(look["brzeg"])
            observation["brzeg"] = str(MMG_MARGINS.get(margin, margin))
        if exam == USG:
            observation["godzina"] = str(hour)
            observation["echogenicznosc"] = self._maybe(kind.echo, 0.9)
            observation["jednorodnosc"] = self._maybe(kind.texture, 0.35)
            if rng.random() < 0.7:
                observation["odleglosc_od_brodawki"] = {
                    "wartosc": rng.randint(1, 9),
                    "jednostka": "cm",
                }
            if rng.random() < 0.5:
                observation["glebokosc"] = {"wartosc": rng.randint(4, 25), "jednostka": "mm"}
        if "5" in kind.categories and rng.random() < 0.2:
            observation["naciek_skory"] = True
            self.breasts[side]["skora"]["naciek"] = True
        return observation

    def _lesion_facts(self, exam: Modalnosc) -> None:
        for number, lesion in enumerate(self.lesions):
            for i, observation in enumerate(lesion["obserwacje"]):
                if observation["modalnosc"] != exam:
                    continue
                where = observation.pop("_place")
                named = exam == MMG or self.chance(0.4)
                copied = ["typ", "lokalizacje"] if named else ["typ"]
                linked = i == 1 and lesion["polaczenie_obserwacji"]["pewne"]
                self._add(
                    f"Z{number + 1}{'M' if exam == MMG else 'U'}",
                    exam,
                    _describe(lesion, observation, where if named else None, linked),
                    targets=[f"zmiany.{number}.obserwacje.{i}"],
                    copied=copied,
                    quoted=True,
                )

    # -- the rest of the report

    def _normal_findings(self, exam: Modalnosc) -> None:
        """What was looked at and is normal. A brief report leaves most of it out, and the gold
        then has null: a feature the text does not mention."""
        keep = 0.3 if self.style in (Style.BRIEF, Style.NO_HEADER) else 0.85
        first = exam == self.exams[0]
        if first and self.chance(keep):
            tissue = self.rng.choice(TISSUE)
            self._add("BUD", exam, f"budowa obu piersi: {tissue}",
                      targets=["piersi.lewa", "piersi.prawa"], copied=["budowa"])  # fmt: skip
        if exam == MMG:
            self._calcifications(keep)
            edema = self.category in ("5", "6") and self.chance(0.3)
            if edema:
                side = Strona(self.lesions[0]["strona"])
                self.breasts[side]["obrzek"] = True
                self._add("OBR", exam, f"obrzęk piersi {_of(side)}")
            elif self.chance(keep) and not any(b["skora"]["naciek"] for b in self.breasts.values()):
                self._add("SKO", exam, "skóra obu piersi bez zmian",
                          targets=["piersi.lewa.skora", "piersi.prawa.skora"],
                          copied=["stan"])  # fmt: skip
        clear = [s for s in (LEFT, RIGHT) if not self._seen(s, exam)]
        # with no lesion at all the report has to say so
        if clear and (not self.lesions or self.chance(max(keep, 0.5))):
            for side in clear:
                if self.breasts[side]["zmiany_ogniskowe"] is None:
                    self.breasts[side]["zmiany_ogniskowe"] = False
            self._add(
                f"BRAK{'M' if exam == MMG else 'U'}",
                exam,
                f"brak zmian ogniskowych w {_in(clear)}",
            )

    def _seen(self, side: Strona, exam: Modalnosc) -> bool:
        return any(
            z["strona"] == side and any(o["modalnosc"] == exam for o in z["obserwacje"])
            for z in self.lesions
        )

    def _calcifications(self, keep: float) -> None:
        if self.chance(0.3):
            sides = self.rng.choice(([LEFT], [RIGHT], [LEFT, RIGHT]))
            for side in sides:
                self.breasts[side]["zwapnienia"] = True
            what = "pojedyncze łagodne zwapnienia (nie mikrozwapnienia)"
            self._add("ZW", MMG, f"{what} w {_in(sides)}")
        clear = [s for s in (LEFT, RIGHT) if not self.breasts[s]["mikrozwapnienia"]]
        if clear and self.chance(keep):
            for side in clear:
                self.breasts[side]["mikrozwapnienia"] = False
            self._add("MZ", MMG, f"brak mikrozwapnień w {_in(clear)}")

    def _nodes(self, exam: Modalnosc, pathologic: bool) -> None:
        """Mammography may miss a pathological node; ultrasound always confirms one it showed."""
        mark = "M" if exam == MMG else "U"
        sides = [LEFT, RIGHT]
        if pathologic and (self.seen_node or self.chance(0.55)):
            side = Strona(self.lesions[0]["strona"])
            sides.remove(side)
            if self.seen_node:
                many, size = self.seen_node
                many, size = many or self.chance(0.2), size + self.rng.randint(-2, 2)
            else:
                many, size = self.chance(0.4), self.rng.randint(9, 28)
            if exam == MMG:
                self.seen_node = (many, size)
            trait = self.rng.choice(PATHOLOGIC_NODE) if exam == USG else None
            what = "pojedynczy patologiczny węzeł chłonny"
            if many:
                what = "liczne patologiczne węzły chłonne, największy"
            self._add(
                f"WP{mark}",
                exam,
                f"{what} w dole pachowym {_of(side, 'm')}, wymiar {size} mm"
                + (f"; cecha: {trait}" if trait else ""),
                targets=[f"wezly.{len(self.nodes)}"],
                copied=["uwagi"] if trait else [],
                quoted=True,
            )
            self.nodes.append(
                _node(exam, side, True, "mnogie" if many else "pojedynczy",
                      {"wartosci": [size], "jednostka": "mm", "kwalifikator": "dokładny"})
            )  # fmt: skip
        if not self.chance(0.5 if self.style in (Style.BRIEF, Style.NO_HEADER) else 0.9):
            return
        side = BOTH if len(sides) == 2 else sides[0]
        stock = self.style == Style.HOSPITAL or self.chance(0.2)
        wording = "" if stock else "; własnymi słowami, bez formułki „bez cech patologii”"
        where = "obu dołach pachowych" if side == BOTH else f"dole pachowym {_of(side, 'm')}"
        self._add(f"WN{mark}", exam, f"węzły chłonne w {where} prawidłowe{wording}",
                  targets=[f"wezly.{len(self.nodes)}"], quoted=True)  # fmt: skip
        self.nodes.append(_node(exam, side, False))

    def _conclusion(self) -> dict:
        """One line per BI-RADS category, the highest first; the gold keeps the highest."""
        result: dict[str, Any] = {"birads": None, "tekst": None, "zalecenie": None}
        silent = {Style.NO_HEADER: 0.5, Style.BRIEF: 0.25}.get(self.style, 0)
        if self.chance(silent):
            for lesion in self.lesions:
                lesion["birads"] = None
            return result
        groups: dict[str, list[dict]] = {}
        for lesion in self.lesions:
            groups.setdefault(lesion["birads"], []).append(lesion)
        order = sorted(groups, key=_severity, reverse=True) or ["1"]
        result["birads"] = order[0]
        for i, category in enumerate(order):
            members = groups.get(category, [])
            what = " i ".join(
                f"{z['_kind'].name} w piersi {_of(Strona(z['strona']))}" for z in members
            )
            advice = ADVICE.get(category)
            say = f"{what or 'obraz prawidłowy'}; BI-RADS {category.upper()}"
            copied = ["tekst"] if i == 0 else []
            if advice and (i == 0 or self.chance(0.5)):
                say += f"; zalecenie: {advice}"
                copied += ["zalecenie"] if i == 0 else []
            elif advice is None and i == 0:
                say += "; bez zalecenia"
            self._add(f"W{i + 1}", "wniosek", say, targets=["wniosek"] if i == 0 else [],
                      copied=copied)  # fmt: skip
        return result


def _breast() -> dict:
    return {
        "budowa": None,
        "obrzek": None,
        "zwapnienia": None,
        "mikrozwapnienia": None,
        "zmiany_ogniskowe": None,
        "skora": {"stan": None, "naciek": None},
    }


def _node(exam, side, pathologic, count=None, size=None) -> dict:
    return {
        "modalnosc": str(exam),
        "strona": str(side),
        "okolica": AXILLA,
        "liczba": count,
        "wymiary": size,
        "patologiczne": pathologic,
        "uwagi": None,
        "cytat": "",
    }


def _severity(category: str) -> float:
    """Order of the conclusion lines; 0 (needs more imaging) is never mixed with others."""
    return {"4a": 4.1, "4b": 4.2, "4c": 4.3}.get(category) or float(category)


def _milder(category: str) -> list[str]:
    return [c for c in ("2", "3", "4a") if _severity(c) <= _severity(category)]


def _of(side: Strona, gender: str = "f") -> str:
    if side == BOTH:
        return "obu"
    stem = "praw" if side == RIGHT else "lew"
    return stem + ("ej" if gender == "f" else "ym")


def _in(sides: list[Strona]) -> str:
    return "obu piersiach" if len(sides) == 2 else f"piersi {_of(sides[0])}"


def number(value: float) -> str:
    return f"{value:g}".replace(".", ",")


def _describe(lesion: dict, o: dict, where: str | None, linked: bool) -> str:
    size = o["wymiary"]
    exact = {"dokładny": "", "około": "około ", "do": "do "}[size["kwalifikator"]]
    parts = [
        f"{lesion['_kind'].name}, pierś {'prawa' if lesion['strona'] == RIGHT else 'lewa'}",
        where and f"położenie: {where}",
        o["godzina"] and f"godzina {o['godzina']}",
        o["odleglosc_od_brodawki"] and f"{o['odleglosc_od_brodawki']['wartosc']} cm od brodawki",
        f"wymiar {exact}{' x '.join(map(number, size['wartosci']))} {size['jednostka']}",
        o["glebokosc"] and f"głębokość {o['glebokosc']['wartosc']} mm",
        o["ksztalt"] and f"kształt {o['ksztalt']}",
        o["brzeg"] and f"brzeg {o['brzeg']}",
        o["echogenicznosc"] and f"echogeniczność {o['echogenicznosc']}",
        o["jednorodnosc"] and f"struktura {o['jednorodnosc']}",
        o["naciek_skory"] and "nacieka skórę",
        linked and "napisz wprost, że to ta sama zmiana co w mammografii",
    ]
    return "; ".join(part for part in parts if part)


# ---- the whole plan ------------------------------------------------------------------------------


def plan(count: int = 100, seed: int = 0, pilot: int = 10, dev: float = 0.4) -> list[Scenario]:
    """``count`` scenarios with the quotas scaled from 100; the pilot ones are in ``dev``."""
    rng = random.Random(seed)
    slots = _slots(count, rng)
    scenarios = []
    for i, (style, exams, category) in enumerate(slots, start=1):
        # each report has its own generator, so a change in one does not redraw the others
        facts, gold = _Builder(random.Random(f"{seed}-{i}"), style, exams, category).build()
        scenarios.append(
            Scenario(id=f"s{i:03d}", style=style, category=category, split="test", author="",
                     facts=facts, gold=gold)
        )  # fmt: skip
    chosen = _spread(scenarios, pilot)
    for scenario in chosen:
        scenario.pilot = True
    rest = [s for s in scenarios if not s.pilot]
    for scenario in chosen + _spread(rest, max(0, round(count * dev) - len(chosen))):
        scenario.split = "dev"
    # both authors write the same share of the pilot, of each split and of each style
    order = sorted(scenarios, key=lambda s: (s.split, not s.pilot, s.style, s.id))
    for i, scenario in enumerate(order):
        scenario.author = "AB"[i % 2]
    return scenarios


def _slots(count: int, rng: random.Random) -> list[tuple[Style, tuple, str]]:
    pairs = {(s, e): n for s, row in STYLE_EXAMS.items() for e, n in zip(EXAMS, row, strict=True)}
    exams = _scaled(pairs, count)
    rng.shuffle(exams)
    categories = _scaled(CATEGORIES, count)
    rng.shuffle(categories)
    slots = []
    # the hardest to place first: 0 only fits mammography alone, 1 needs a header to be readable
    for category in sorted(categories, key=lambda c: {"0": 0, "1": 1}.get(c, 2)):
        pick = next(
            (p for p in exams if (category != "0" or p[1] == (MMG,)) and _readable(p[0], category)
             and _possible(p[1], category)),
            None,
        )  # fmt: skip
        if pick is None:
            raise ValueError(f"No examination left for BI-RADS {category}; use a larger count")
        exams.remove(pick)
        slots.append((*pick, category))
    rng.shuffle(slots)
    return slots


def _readable(style: Style, category: str) -> bool:
    return not (style == Style.NO_HEADER and category == "1")


def _possible(exams: tuple, category: str) -> bool:
    return category == "1" or any(
        category in f.categories and set(f.exams) & set(exams) for f in FINDINGS
    )


def _scaled(quota: dict, count: int) -> list:
    """``count`` items in the proportions of ``quota`` (largest remainders)."""
    total = sum(quota.values())
    exact = {key: n * count / total for key, n in quota.items()}
    result = {key: int(x) for key, x in exact.items()}
    missing = count - sum(result.values())
    for key in sorted(exact, key=lambda k: result[k] - exact[k])[:missing]:
        result[key] += 1
    return [key for key, n in result.items() for _ in range(n)]


def _spread(scenarios: list[Scenario], count: int) -> list[Scenario]:
    """The subset that covers styles, categories and examinations most evenly."""
    chosen: list[Scenario] = []
    seen: Counter = Counter()
    left = list(scenarios)
    while left and len(chosen) < count:
        best = min(left, key=lambda s: (sum(seen[k] for k in _keys(s)), s.id))
        left.remove(best)
        chosen.append(best)
        seen.update(_keys(best))
    return chosen


def _keys(s: Scenario) -> tuple[str, ...]:
    return (f"style {s.style}", f"birads {s.category}", f"exams {s.gold['modalnosci']}")
