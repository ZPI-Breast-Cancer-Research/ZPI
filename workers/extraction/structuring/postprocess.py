"""Named rules that correct an extraction with the text of the report. Each rule was asked for by
a tuning report, named in its docstring (``experiments/EXPERIMENTS.md`` has the scores). They run
in the order of ``RULES``, and when saved answers are scored, so trying one never needs the model.
"""

import re
from collections.abc import Callable

from ..matching import fold, quote_similarity
from ..schema import (
    Brzeg,
    Echogenicznosc,
    EkstrakcjaBadania,
    Jednorodnosc,
    Jednostka,
    KategoriaBiRads,
    Ksztalt,
    Modalnosc,
    Obserwacja,
    Strona,
    Wezel,
)
from .report_text import about_nodes, is_normal, read_report, side_of

Rule = Callable[[EkstrakcjaBadania, str], EkstrakcjaBadania]
RULES: dict[str, Rule] = {}

SAME_QUOTE = 0.85
CATEGORIES = [k.value for k in KategoriaBiRads]
_BIRADS = re.compile(
    r"bi[\s-]*rads\W{0,3}(?:kat\w*\W{0,2})?([0-6])\s*([abc])?(?![\w])", re.IGNORECASE
)
_CALCIFICATIONS = re.compile(r"(?<!mikro)(?<!mikro )zwapnien")
_NOTHING = re.compile(r"^(?:brak(?: informacji| danych)?|nie dotyczy|nie podano|null|)[.]?$")
_NO_LESION = re.compile(
    r"\b(?:bez|brak|nie (?:stwierdz|uwidoczn|wykaz|wida|znalez)\w*)\b.{0,40}\b(?:zmian|guz|ognisk)"
)
_LINK = re.compile(
    r"\bodpowiada\w*|tozsam|\bta sama\b|\btej samej\b|korespond"
    r"|(?:opisan|uwidocznion)\w* w (?:bad\w* )?(?:mam|mgr|mmg)"
)
_CLOCK = re.compile(r"\bgodz|\bod brodawki|\bodleglos")
_CONCLUSION_START = re.compile(r"^\s*(?:R\s?[.:]|Wnios\w+\s*:)\s*", re.IGNORECASE)
_CONCLUSION_END = re.compile(
    r"[\s,;.(–-]*(?:\bi\s+)?(?:\bodpowiada\s+)?(?:\bkategori\w*\s+)?\bbi[\s-]*rads\b.*$",
    re.IGNORECASE | re.DOTALL,
)
# Wider than checks.STEMS: these words remove a value, so a missing synonym costs a right one.
_WORDS = {
    Ksztalt.OKRAGLY: r"okrag",
    Ksztalt.OWALNY: r"owal",
    Ksztalt.NIEREGULARNY: r"nieregular",
    Brzeg.OBWIEDZIONY: r"obwiedz|(?:ostro|dobrze|gladko|wyraznie) o\w*granicz"
    r"|(?:wyrazn|(?<!nie)ostr|gladk)\w+ (?:gran|brz|zar|kont|obr)",
    Brzeg.NIEOSTRY: r"nieostr",
    Brzeg.ZATARTY: r"zatar",
    Brzeg.MIKROPLATOWATY: r"mikroplat|mikrolob|drobnoplat",
    Brzeg.KATOWY: r"katow|kancia",
    Brzeg.SPIKULARNY: r"spikul|promienist",
    Echogenicznosc.BEZECHOWA: r"bezech",
    Echogenicznosc.HIPOECHOGENICZNA: r"hipoech|hypoech|(?:obnizon|niska|niskiej)\w* echo",
    Echogenicznosc.IZOECHOGENICZNA: r"izoech|isoech|normoech",
    Echogenicznosc.HIPERECHOGENICZNA: r"hiperech|hyperech|(?:podwyzszon|wysok)\w* echo",
    Echogenicznosc.ZLOZONA: r"zlozon|torbielowatolit|lit\w*torbiel|mieszan\w* echo",
    Jednorodnosc.JEDNORODNA: r"\bjednorod",
    Jednorodnosc.NIEJEDNORODNA: r"niejednorod",
}
_MEASURE_WORDS = {"odleglosc_od_brodawki": r"brodaw", "glebokosc": r"\bgl\b|\bgl\.|gleb|pod skora"}


def apply_rules(data: EkstrakcjaBadania, text: str, names: tuple[str, ...]) -> EkstrakcjaBadania:
    for name in names:
        data = RULES[name](data.model_copy(deep=True), text)
    return data


def rule(function: Rule) -> Rule:
    RULES[function.__name__] = function
    return function


@rule
def badania(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """The examinations follow from the headers, and the examination of a lesion or node from the
    part of the report with its quote (s003, s012: USG reports without a header read as both)."""
    report = read_report(text)
    if report.modalities:
        data.modalnosci = [m for m in Modalnosc if m in report.modalities]
    for item in [o for z in data.zmiany for o in z.obserwacje] + data.wezly:
        if len(report.modalities) == 1:
            item.modalnosc = next(iter(report.modalities))
        else:
            item.modalnosc = report.modality_of(item.cytat) or item.modalnosc
    return data


@rule
def puste_wartosci(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """Words for "no data" written into a text field are no value (s007, s105: "brak")."""

    def clean(value: str | None) -> str | None:
        return None if value is not None and _NOTHING.match(fold(value)) else value

    for breast in (data.piersi.lewa, data.piersi.prawa):
        breast.budowa, breast.skora.stan = clean(breast.budowa), clean(breast.skora.stan)
    data.wniosek.tekst = clean(data.wniosek.tekst)
    data.wniosek.zalecenie = clean(data.wniosek.zalecenie)
    for node in data.wezly:
        node.uwagi = clean(node.uwagi)
    for seen in (o for z in data.zmiany for o in z.obserwacje):
        seen.typ, seen.godzina = clean(seen.typ), clean(seen.godzina)
        seen.lokalizacje = [x for x in seen.lokalizacje if clean(x)]
    return data


@rule
def cechy_nieopisane(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """A feature that the report never names is null, not false (s001, s005, s016: zwapnienia)."""
    folded = fold(text)
    for breast in (data.piersi.lewa, data.piersi.prawa):
        if not _CALCIFICATIONS.search(folded):
            breast.zwapnienia = None
        if not re.search(r"mikro ?zwapnien", folded):
            breast.mikrozwapnienia = None
        if "obrz" not in folded:
            breast.obrzek = None
    return data


@rule
def zmiany_pozorne(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """No lesion comes from a sentence about nodes or without a finding, and none is listed twice
    (s001, s026, s104, s105)."""
    kept: list[Obserwacja] = []

    def real(seen: Obserwacja) -> bool:
        quote = fold(seen.cytat)
        kind = fold(seen.typ or "")
        size = seen.wymiary is not None and bool(seen.wymiary.wartosci)
        if not quote or (about_nodes(quote) and not re.search(r"guz|torbiel|zmian[aey]\b", quote)):
            return False
        if not size and (not kind or _NO_LESION.search(quote) or re.match(r"brak|bez", kind)):
            return False
        for other in kept:
            if other.modalnosc == seen.modalnosc and other.wymiary == seen.wymiary:
                if quote_similarity(quote, fold(other.cytat)) >= 0.95:
                    return False
        kept.append(seen)
        return True

    for lesion in data.zmiany:
        lesion.obserwacje = [o for o in lesion.obserwacje if real(o)]
    data.zmiany = [z for z in data.zmiany if z.obserwacje]
    for number, lesion in enumerate(data.zmiany, start=1):
        lesion.id = number
    return data


@rule
def polaczenie(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """Only two observations can be joined, and surely only when the report says so (s008, s902)."""
    for lesion in data.zmiany:
        joined = lesion.polaczenie_obserwacji
        if len(lesion.obserwacje) < 2:
            lesion.polaczenie_obserwacji = None
        elif joined is not None:
            quotes = " ".join(fold(o.cytat) for o in lesion.obserwacje)
            joined.pewne = bool(_LINK.search(quotes))
    return data


@rule
def ognisko_w_piersi(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """A breast with a lesion has zmiany_ogniskowe = true (s005, s015, s907)."""
    for lesion in data.zmiany:
        for side in ("lewa", "prawa"):
            if lesion.strona in (Strona.OBUSTRONNIE, side):
                getattr(data.piersi, side).zmiany_ogniskowe = True
    return data


@rule
def cechy_z_cytatu(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """Shape, margin, echo and distances must have a word in the quote of the observation
    (s016, s101, s105: values taken from another lesion or invented)."""
    for seen in (o for z in data.zmiany for o in z.obserwacje):
        quote = fold(seen.cytat)
        for name in ("ksztalt", "brzeg", "echogenicznosc", "jednorodnosc"):
            value = getattr(seen, name)
            if value is not None and not re.search(_WORDS[value], quote):
                setattr(seen, name, None)
        for name, words in _MEASURE_WORDS.items():
            if not re.search(words, quote):
                setattr(seen, name, None)
        if seen.modalnosc == Modalnosc.MAMMOGRAFIA:
            seen.echogenicznosc = seen.jednorodnosc = seen.glebokosc = None
    return data


@rule
def jednostki(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """The unit is the one behind the number in the quote (s004: "6 x 5,2 cm" read as mm)."""
    items = [(o.wymiary, o.cytat) for z in data.zmiany for o in z.obserwacje]
    for size, quote in items + [(w.wymiary, w.cytat) for w in data.wezly]:
        if size is None or not size.wartosci:
            continue
        last = f"{size.wartosci[-1]:g}".replace(".", "[.,]")
        units = set(re.findall(rf"(?<![\d.,]){last}\s*(mm|cm)\b", quote.lower()))
        if len(units) == 1:
            size.jednostka = Jednostka(units.pop())
    return data


@rule
def lokalizacja_bez_godziny(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """The clock position and the distance have their own fields (s004, s012, s905)."""
    for seen in (o for z in data.zmiany for o in z.obserwacje):
        places = [re.split(r",|\bna godz", x)[0].strip() for x in seen.lokalizacje]
        seen.lokalizacje = [x for x in places if x and not _CLOCK.search(fold(x))]
    return data


@rule
def wezly_z_cytatu(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """A node needs a sentence about axillary nodes that is in the report (s003, s007, s017)."""
    folded = read_report(text).folded
    data.wezly = [
        w
        for w in data.wezly
        if about_nodes(w.cytat) and quote_similarity(w.cytat, folded) >= SAME_QUOTE
    ]
    return data


@rule
def strona_wezla(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """The side comes from the sentence; both sides in one sentence are one node (s004, s012)."""
    kept: list[Wezel] = []
    for node in data.wezly:
        node.strona = side_of(node.cytat) or node.strona
        if not any(
            (o.modalnosc, o.strona) == (node.modalnosc, node.strona)
            and quote_similarity(node.cytat, fold(o.cytat)) >= SAME_QUOTE
            for o in kept
        ):
            kept.append(node)
    data.wezly = kept
    return data


@rule
def prawidlowe_wezly(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """Every sentence that calls the nodes normal gives a node (s001, s005, s026: left out)."""
    for modality, sentences in read_report(text).parts.items():
        for sentence in sentences:
            side = side_of(sentence)
            if not about_nodes(sentence) or not is_normal(sentence) or side is None:
                continue
            if not any(
                w.modalnosc == modality
                and max(
                    quote_similarity(sentence, fold(w.cytat)),
                    quote_similarity(w.cytat, fold(sentence)),
                )
                >= SAME_QUOTE
                for w in data.wezly
            ):
                data.wezly.append(
                    Wezel(
                        modalnosc=modality,
                        strona=side,
                        okolica="dół pachowy",
                        patologiczne=False,
                        cytat=sentence,
                    )
                )
    return data


@rule
def opis_wezla(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """The region is written one way, and a normal node has no number or remarks (s001, s008)."""
    for node in data.wezly:
        if "pach" in fold(node.cytat):
            node.okolica = "dół pachowy"
        if node.patologiczne is False:
            node.liczba = node.uwagi = None
    return data


@rule
def birads_wniosku(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """The highest category written in the report (s004, s007, s107: left out or the lower one)."""
    found = [d + letter.lower() for d, letter in _BIRADS.findall(text)]
    found = [f for f in found if f in CATEGORIES]
    if found:
        data.wniosek.birads = KategoriaBiRads(max(found, key=CATEGORIES.index))
    return data


@rule
def tekst_wniosku(data: EkstrakcjaBadania, text: str) -> EkstrakcjaBadania:
    """The text of the conclusion ends where its category begins; category and advice have their
    own fields (s003, s012, s020)."""
    if data.wniosek.tekst:
        cut = _CONCLUSION_START.sub("", data.wniosek.tekst)
        cut = _CONCLUSION_END.sub("", cut).strip()
        data.wniosek.tekst = cut or data.wniosek.tekst
    return data
